"""True committed-segment concurrent execution for the long-range simulator.

Flight owns a real wall-clock interval.  While that interval is active, the
control loop releases causally available observations, updates immutable map
snapshots, and runs short suffix-planning blocks.  A terminal block is rebased
onto the publication-watermark snapshot before the independent hard gate.

The historical sequential implementation remains in ``long_range_simulation``
and is selected explicitly with ``execution_mode='sequential'``.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from pathlib import Path
from time import monotonic, monotonic_ns
from typing import Any, Mapping, Optional

import numpy as np

from .platform import MapProductExporter, ObservationBatch, PlanRequest


def _array_hash(value: np.ndarray) -> str:
    array = np.ascontiguousarray(np.asarray(value, dtype=np.float64))
    return hashlib.sha256(array.tobytes()).hexdigest()


def _virtual_time(
    start_virtual_s: float,
    start_monotonic_s: float,
    realtime_scale: float,
    end_virtual_s: float,
) -> float:
    elapsed_wall = max(monotonic() - start_monotonic_s, 0.0)
    value = start_virtual_s + elapsed_wall / max(realtime_scale, 1e-9)
    return min(value, end_virtual_s)


def run_concurrent(simulator, output_directory=None, verbose=False, observer=None):
    # Imported lazily to avoid a module cycle while LongRangeAIPPSimulator is
    # still being defined.
    from .long_range_simulation import LongRangeAIPPResult, LongRangeAIPPState

    cfg = simulator.config
    if cfg.concurrent_realtime_scale <= 0.0:
        raise ValueError("concurrent_realtime_scale must be positive")
    if cfg.concurrent_planning_block_s <= 0.0:
        raise ValueError("concurrent_planning_block_s must be positive")
    if cfg.decisions > cfg.local_horizon - 1:
        raise ValueError(
            "fixed 12-point mode supports at most local_horizon - 1 flight segments; "
            f"got decisions={cfg.decisions}, local_horizon={cfg.local_horizon}"
        )

    simulator._rmse_evaluator = simulator._prepare_rmse_evaluator()
    simulator.preprocessor.standardizer.set_frozen(
        simulator._rmse_evaluator.center_nt,
        simulator._rmse_evaluator.scale_nt,
    )
    path_q = simulator._initial_path()
    path_ids = simulator.initial_path_ids.copy()
    calibration = simulator._initial_calibration(path_q[0])
    processed, standardized = simulator.preprocessor.process(calibration)
    total_map = simulator.regional_map.update(processed, standardized)
    captured = len(calibration)
    delivered = len(calibration)
    mission_time = 0.0
    states = []
    total_plan = 0.0
    deadline_misses = 0
    control_deadline_violations = 0
    unsafe_publications = 0
    stale_results_applied = 0
    unsafe_candidates_rejected = 0
    improved_cycles = 0
    event_records: list[dict[str, Any]] = []
    event_lock = threading.Lock()
    map_lock = threading.RLock()

    def snapshot_map():
        with map_lock:
            return simulator.regional_map.snapshot()

    def emit(
        *,
        cycle: int,
        event: str,
        mission_time_s: float,
        segment_id: str,
        request_id: str,
        model_version: int,
        observation_cutoff_s: float | None = None,
        candidate_id: str | None = None,
        status: str = "ok",
        reason: str | None = None,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        record = {
            "run_id": f"concurrent_ours-{cfg.seed}",
            "task_id": str(cfg.seed),
            "method": "concurrent_ours",
            "cycle": int(cycle),
            "event": event,
            "monotonic_ns": monotonic_ns(),
            "mission_time_s": float(mission_time_s),
            "segment_id": segment_id,
            "request_id": request_id,
            "model_version": int(model_version),
            "observation_cutoff_s": (
                None if observation_cutoff_s is None else float(observation_cutoff_s)
            ),
            "candidate_id": candidate_id,
            "status": status,
            "reason": reason,
            "details": {} if details is None else dict(details),
        }
        with event_lock:
            event_records.append(record)

    initial_rmse_std = simulator.evaluate_rmse_std()
    if observer is not None:
        observer.on_initial(
            simulator,
            path_q.copy(),
            calibration.positions_enu_m.copy(),
            initial_rmse_std,
        )

    preflight_budget = max(cfg.process_preflight_timeout_s, 1.0)
    preflight_request = PlanRequest(
        request_id=0,
        current_path_q=path_q,
        fixed_count=1,
        mission=simulator._mission_context(preflight_budget),
        model_snapshot=snapshot_map(),
        incumbent_path_q=path_q,
    )
    if not simulator.hierarchical.prepare(preflight_request, cfg.process_preflight_timeout_s):
        raise RuntimeError("continuous planner worker preflight timed out")

    for decision in range(cfg.decisions):
        cycle = decision + 1
        seed_path_q = path_q.copy()
        seed_path_ids = path_ids.copy()
        # B and C are committed for the complete cycle.  Only C's successors
        # remain actionable.
        fixed_count = min(decision + 2, len(seed_path_q))
        segment_id = f"A{decision:02d}-A{decision + 1:02d}"
        request_root = f"{cfg.seed}:{cycle}"
        committed_hash = _array_hash(seed_path_q[decision : decision + 2])
        initial_snapshot = snapshot_map()
        emit(
            cycle=cycle,
            event="SEGMENT_COMMIT",
            mission_time_s=mission_time,
            segment_id=segment_id,
            request_id=request_root,
            model_version=initial_snapshot.version,
            observation_cutoff_s=initial_snapshot.observation_cutoff_time_s,
            candidate_id="incumbent",
            details={"committed_segment_hash": committed_hash},
        )

        positions, values, capture_times, duration = simulator._capture_segment(
            seed_path_q[decision], seed_path_q[decision + 1], mission_time
        )
        simulator.buffer.enqueue(positions, values, capture_times)
        flight_time_budget = float(duration)
        planning_budget = simulator._planning_budget(flight_time_budget)
        mission_end = mission_time + duration
        wall_start = monotonic()
        wall_end = wall_start + duration * cfg.concurrent_realtime_scale
        terminal_margin_virtual = min(
            duration,
            max(
                cfg.command_lead_time_s + cfg.concurrent_terminal_optimization_s,
                cfg.command_lead_time_s,
            ),
        )
        watermark_virtual = mission_end - terminal_margin_virtual
        watermark_wall = wall_start + (duration - terminal_margin_virtual) * cfg.concurrent_realtime_scale
        publication_wall = wall_end - cfg.command_lead_time_s * cfg.concurrent_realtime_scale
        flight_done = threading.Event()

        emit(
            cycle=cycle,
            event="FLIGHT_START",
            mission_time_s=mission_time,
            segment_id=segment_id,
            request_id=request_root,
            model_version=initial_snapshot.version,
            observation_cutoff_s=initial_snapshot.observation_cutoff_time_s,
            candidate_id="incumbent",
        )

        def finish_flight() -> None:
            flight_done.wait(timeout=max(wall_end - monotonic(), 0.0))
            # Once a fresh, safe candidate exists, keep refining the immutable
            # snapshot that produced it.  This preserves accumulated anytime
            # work while the mapper continues publishing into the other buffer.
            snapshot = (
                best_candidate["snapshot"]
                if best_candidate is not None
                else snapshot_map()
            )
            emit(
                cycle=cycle,
                event="FLIGHT_END",
                mission_time_s=mission_end,
                segment_id=segment_id,
                request_id=request_root,
                model_version=snapshot.version,
                observation_cutoff_s=snapshot.observation_cutoff_time_s,
                candidate_id="incumbent",
            )

        flight_thread = threading.Thread(
            target=finish_flight,
            name=f"sgptools-flight-{cycle}",
            daemon=True,
        )
        flight_thread.start()

        best_path = seed_path_q.copy()
        best_candidate = None
        cycle_map_elapsed = 0.0
        cycle_plan_elapsed = 0.0
        cycle_gradient_steps = 0
        cycle_gradient_accepted = 0
        cycle_gradient_budget = 0.0
        cycle_gradient_time = 0.0
        cycle_validation_time = 0.0
        cycle_ipc_time = 0.0
        delivered_world_parts: list[np.ndarray] = []
        block_index = 0

        def assimilate(cutoff_virtual: float) -> None:
            nonlocal delivered, total_map, cycle_map_elapsed
            X, y, capture, _ = simulator.buffer.release(cutoff_virtual)
            if not len(X):
                return
            batch = ObservationBatch(capture, X, y.reshape(-1))
            processed_batch, standardized_batch = simulator.preprocessor.process(batch)
            started = monotonic()
            with map_lock:
                elapsed = simulator.regional_map.update(processed_batch, standardized_batch)
                snapshot = simulator.regional_map.snapshot()
            finished = monotonic()
            cycle_map_elapsed += elapsed
            total_map += elapsed
            valid = processed_batch.valid_mask
            delivered += int(np.sum(valid))
            delivered_world_parts.append(processed_batch.positions_enu_m[valid].copy())
            emit(
                cycle=cycle,
                event="OBS_BATCH",
                mission_time_s=cutoff_virtual,
                segment_id=segment_id,
                request_id=request_root,
                model_version=snapshot.version,
                observation_cutoff_s=snapshot.observation_cutoff_time_s,
                details={
                    "count": int(np.sum(valid)),
                    "update_start_monotonic_ns": int(started * 1e9),
                    "update_end_monotonic_ns": int(finished * 1e9),
                },
            )
            emit(
                cycle=cycle,
                event="MAP_SNAPSHOT",
                mission_time_s=cutoff_virtual,
                segment_id=segment_id,
                request_id=request_root,
                model_version=snapshot.version,
                observation_cutoff_s=snapshot.observation_cutoff_time_s,
                details={"state_hash": _array_hash(snapshot.inducing_points["global"])},
            )

        def run_block(
            snapshot,
            block_deadline: float,
            terminal: bool = False,
            optimization_enabled: bool = True,
        ):
            nonlocal block_index, cycle_plan_elapsed, total_plan
            nonlocal cycle_gradient_steps, cycle_gradient_accepted
            nonlocal cycle_gradient_budget, cycle_gradient_time
            nonlocal cycle_validation_time, cycle_ipc_time
            block_index += 1
            request_number = cycle * 10000 + block_index
            candidate_id = f"{request_root}:block-{block_index}"
            remaining = max(block_deadline - monotonic(), 1e-4)
            request = PlanRequest(
                request_id=request_number,
                current_path_q=seed_path_q,
                fixed_count=fixed_count,
                mission=simulator._mission_context(remaining),
                model_snapshot=snapshot,
                incumbent_path_q=best_path,
                optimization_enabled=optimization_enabled,
            )
            now_virtual = _virtual_time(
                mission_time, wall_start, cfg.concurrent_realtime_scale, mission_end
            )
            emit(
                cycle=cycle,
                event="PLAN_BLOCK_START",
                mission_time_s=now_virtual,
                segment_id=segment_id,
                request_id=request_root,
                model_version=snapshot.version,
                observation_cutoff_s=snapshot.observation_cutoff_time_s,
                candidate_id=candidate_id,
                details={
                    "terminal": terminal,
                    "optimization_enabled": optimization_enabled,
                },
            )
            started = monotonic()
            report = simulator.hierarchical.replan(request)
            elapsed = monotonic() - started
            plan = report.local_result
            cycle_plan_elapsed += elapsed
            total_plan += elapsed
            cycle_gradient_steps += plan.gradient_steps
            cycle_gradient_accepted += plan.gradient_steps_accepted
            cycle_gradient_budget += plan.gradient_budget_s
            cycle_gradient_time += plan.gradient_time_s
            cycle_validation_time += plan.safety_validation_time_s
            cycle_ipc_time += plan.ipc_time_s
            emit(
                cycle=cycle,
                event="PLAN_BLOCK_END",
                mission_time_s=_virtual_time(
                    mission_time, wall_start, cfg.concurrent_realtime_scale, mission_end
                ),
                segment_id=segment_id,
                request_id=request_root,
                model_version=plan.model_version,
                observation_cutoff_s=snapshot.observation_cutoff_time_s,
                candidate_id=candidate_id,
                status="completed" if plan.deadline_met else "late",
                reason=plan.stop_reason,
                details={
                    "terminal": terminal,
                    "optimization_enabled": optimization_enabled,
                    "elapsed_s": elapsed,
                    "safe": plan.safety.safe,
                    "improved": plan.improved,
                },
            )
            return request, report, candidate_id

        watermark_ready = threading.Event()
        watermark_holder = []
        mapper_errors = []

        def map_until_watermark() -> None:
            try:
                while monotonic() < watermark_wall:
                    current_virtual = _virtual_time(
                        mission_time,
                        wall_start,
                        cfg.concurrent_realtime_scale,
                        mission_end,
                    )
                    assimilate(min(current_virtual, watermark_virtual))
                    remaining_wall = watermark_wall - monotonic()
                    if remaining_wall > 0.0:
                        time.sleep(min(cfg.concurrent_poll_interval_s, remaining_wall))
                assimilate(watermark_virtual)
                frozen = snapshot_map()
                watermark_holder.append(frozen)
                emit(
                    cycle=cycle,
                    event="MAP_SNAPSHOT",
                    mission_time_s=watermark_virtual,
                    segment_id=segment_id,
                    request_id=request_root,
                    model_version=frozen.version,
                    observation_cutoff_s=frozen.observation_cutoff_time_s,
                    details={
                        "state_hash": _array_hash(frozen.inducing_points["global"]),
                        "publication_watermark": True,
                    },
                )
            except BaseException as exc:  # propagated on the control thread
                mapper_errors.append(exc)
            finally:
                watermark_ready.set()

        mapper_thread = threading.Thread(
            target=map_until_watermark,
            name=f"sgptools-mapper-{cycle}",
            daemon=True,
        )
        mapper_thread.start()

        # Background anytime blocks use immutable snapshots while the mapper
        # thread continues to assimilate later batches into the other buffer.
        while monotonic() < watermark_wall:
            available = watermark_wall - monotonic()
            if available <= 1e-4:
                break
            snapshot = snapshot_map()
            # Do not occupy the single persistent planner with a candidate that
            # is already guaranteed to be stale at C.  Continue mapping until
            # the snapshot can satisfy the preregistered age bound, then spend
            # the remaining flight window on a useful anytime block.
            projected_age_at_c = mission_end - snapshot.observation_cutoff_time_s
            snapshot_fresh_enough = bool(
                snapshot.observation_cutoff_time_s > mission_time
                and projected_age_at_c <= cfg.concurrent_max_observation_age_s
            )
            if not snapshot_fresh_enough and block_index > 0:
                time.sleep(min(cfg.concurrent_poll_interval_s, available))
                continue
            had_publishable_candidate = best_candidate is not None
            block_window = (
                available
                if had_publishable_candidate
                else min(cfg.concurrent_planning_block_s, available)
            )
            # A block boundary is a scheduler boundary, not the command
            # deadline.  Finish early enough to receive the process result and
            # atomically retain it before the publication watermark.
            reserve_target = 0.25 if block_index == 0 else 0.60
            block_return_reserve_s = min(reserve_target, 0.20 * block_window)
            block_deadline = monotonic() + max(
                block_window - block_return_reserve_s,
                1e-4,
            )
            secure_fresh_candidate = bool(
                snapshot_fresh_enough
                and best_candidate is None
                and block_index > 0
            )
            request, report, _ = run_block(
                snapshot,
                block_deadline,
                optimization_enabled=not secure_fresh_candidate,
            )
            plan = report.local_result
            prefix_unchanged = np.array_equal(
                np.asarray(plan.path_q[:fixed_count]),
                np.asarray(seed_path_q[:fixed_count]),
            )
            valid_nonregressing = bool(
                plan.safety.safe
                and plan.deadline_met
                and plan.model_version == snapshot.version
                and prefix_unchanged
                and np.isfinite(plan.objective)
                and np.isfinite(plan.initial_objective)
                and plan.objective <= plan.initial_objective + 1e-9
            )
            if valid_nonregressing:
                best_path = np.asarray(plan.path_q).copy()
            if snapshot_fresh_enough and valid_nonregressing:
                best_candidate = {
                    "request": request,
                    "report": report,
                    "candidate_id": f"{request_root}:block-{block_index}",
                    "snapshot": snapshot,
                    "completed_monotonic_s": monotonic(),
                }
            # The refinement block receives the complete remaining window and
            # therefore is the final useful optimization epoch for this cycle.
            if had_publishable_candidate:
                break
            # Once a fresh safe candidate has been secured, immediately spend
            # the remaining flight window refining it.  A polling sleep here
            # unnecessarily consumed about one second per decision and could
            # leave less than one measured p99 gradient step before t_cut.
            if best_candidate is not None:
                continue
            if monotonic() < watermark_wall:
                time.sleep(min(cfg.concurrent_poll_interval_s, watermark_wall - monotonic()))

        # Freeze the publication snapshot at t_cut.  Data becoming ready after
        # this point remain queued for the next cycle (double buffering).
        watermark_available = watermark_ready.wait(
            timeout=max(publication_wall - monotonic(), 0.0)
        )
        if mapper_errors:
            raise RuntimeError("concurrent mapper failed") from mapper_errors[0]
        watermark_snapshot = (
            watermark_holder[0] if watermark_holder else snapshot_map()
        )

        # Preserve a completed anytime candidate instead of risking it on a
        # final busy worker call.  Terminal optimization is attempted only when
        # no publishable block exists; hard validation always remains separate.
        terminal_request = terminal_report = terminal_candidate_id = None
        if best_candidate is None:
            validation_reserve_s = max(cfg.command_lead_time_s, 0.05)
            terminal_deadline = publication_wall - validation_reserve_s
            terminal_request, terminal_report, terminal_candidate_id = run_block(
                watermark_snapshot,
                max(terminal_deadline, monotonic() + 1e-4),
                terminal=True,
                optimization_enabled=False,
            )
            terminal_plan = terminal_report.local_result
            terminal_prefix_unchanged = np.array_equal(
                np.asarray(terminal_plan.path_q[:fixed_count]),
                np.asarray(seed_path_q[:fixed_count]),
            )
            terminal_valid = bool(
                terminal_plan.safety.safe
                and terminal_plan.deadline_met
                and terminal_plan.model_version == watermark_snapshot.version
                and terminal_prefix_unchanged
                and np.isfinite(terminal_plan.objective)
                and np.isfinite(terminal_plan.initial_objective)
                and terminal_plan.objective <= terminal_plan.initial_objective + 1e-9
            )
            if terminal_valid:
                best_path = np.asarray(terminal_plan.path_q).copy()
                best_candidate = {
                    "request": terminal_request,
                    "report": terminal_report,
                    "candidate_id": terminal_candidate_id,
                    "snapshot": watermark_snapshot,
                    "completed_monotonic_s": monotonic(),
                }

        if best_candidate is None:
            assert terminal_request is not None and terminal_report is not None
            selected_request = terminal_request
            selected_report = terminal_report
            selected_candidate_id = terminal_candidate_id
            selected_snapshot = watermark_snapshot
            candidate_path = seed_path_q.copy()
        else:
            selected_request = best_candidate["request"]
            selected_report = best_candidate["report"]
            selected_candidate_id = best_candidate["candidate_id"]
            selected_snapshot = best_candidate["snapshot"]
            candidate_path = np.asarray(selected_report.local_result.path_q).copy()

        plan = selected_report.local_result
        prefix_unchanged = np.array_equal(
            np.asarray(candidate_path[:fixed_count]),
            np.asarray(seed_path_q[:fixed_count]),
        )
        control_validation_started = monotonic()
        control_safety = simulator.hierarchical.validate_candidate(
            candidate_path, selected_request
        )
        control_validation_elapsed = monotonic() - control_validation_started
        cycle_validation_time += control_validation_elapsed
        publish_monotonic = monotonic()
        on_time = bool(
            watermark_available
            and plan.deadline_met
            and publish_monotonic <= publication_wall
        )
        current_request = plan.request_id == selected_request.request_id * 10 + 1
        model_current = plan.model_version == selected_snapshot.version
        observation_age = mission_end - selected_snapshot.observation_cutoff_time_s
        fresh = bool(
            model_current
            and np.isfinite(observation_age)
            and observation_age <= cfg.concurrent_max_observation_age_s
            and selected_snapshot.observation_cutoff_time_s > mission_time
        )
        safe = bool(control_safety.safe and prefix_unchanged)
        # A terminal block is warm-started from the best safe background
        # incumbent.  ``plan.improved == False`` can therefore mean "retain the
        # already improved incumbent", not "candidate is worse".  Compare the
        # terminal result with its own input objective and reject only a true
        # regression.
        candidate_equals_incumbent = np.array_equal(
            np.asarray(candidate_path),
            np.asarray(selected_request.incumbent_path_q),
        )
        candidate_not_worse = bool(
            candidate_equals_incumbent
            or (
                np.isfinite(plan.objective)
                and np.isfinite(plan.initial_objective)
                and plan.objective <= plan.initial_objective + 1e-9
            )
        )
        accept = bool(
            safe and on_time and fresh and current_request and candidate_not_worse
        )
        emit(
            cycle=cycle,
            event="VALIDATE",
            mission_time_s=_virtual_time(
                mission_time, wall_start, cfg.concurrent_realtime_scale, mission_end
            ),
            segment_id=segment_id,
            request_id=request_root,
            model_version=plan.model_version,
            observation_cutoff_s=selected_snapshot.observation_cutoff_time_s,
            candidate_id=selected_candidate_id,
            status="safe" if safe else "rejected",
            reason=None if safe else ",".join(control_safety.violations),
            details={
                "safe": safe,
                "prefix_unchanged": prefix_unchanged,
                "control_validation_elapsed_s": control_validation_elapsed,
            },
        )
        failed_gates = [
            name
            for name, passed in (
                ("safe", safe),
                ("on_time", on_time),
                ("fresh", fresh),
                ("current_request", current_request),
                ("non_regressing", candidate_not_worse),
            )
            if not passed
        ]
        if accept:
            path_q = candidate_path.copy()
            improved_cycles += int(plan.improved)
        else:
            path_q = seed_path_q.copy()
            unsafe_candidates_rejected += int(not safe)
        publish_hash = _array_hash(path_q[decision : decision + 2])
        emit(
            cycle=cycle,
            event="PUBLISH" if accept else "FALLBACK",
            mission_time_s=_virtual_time(
                mission_time, wall_start, cfg.concurrent_realtime_scale, mission_end
            ),
            segment_id=segment_id,
            request_id=request_root,
            model_version=plan.model_version,
            observation_cutoff_s=selected_snapshot.observation_cutoff_time_s,
            candidate_id=selected_candidate_id if accept else "incumbent",
            status="accepted" if accept else "executed",
            reason=None if accept else ",".join(failed_gates),
            details={
                "safe": safe,
                "on_time": on_time,
                "fresh": fresh,
                "current_request": current_request,
                "improved": plan.improved,
                "candidate_not_worse": candidate_not_worse,
                "candidate_equals_incumbent": candidate_equals_incumbent,
                "committed_segment_hash": publish_hash,
                "observation_age_s": observation_age,
                "watermark_model_version": watermark_snapshot.version,
                "selected_model_version": selected_snapshot.version,
            },
        )
        # The committed segment must be byte-identical irrespective of which
        # suffix will be used after C.
        if publish_hash != committed_hash:
            raise RuntimeError("concurrent publication modified the committed segment")

        deadline_misses += int(not on_time)
        control_deadline_violations += int(not on_time)
        unsafe_publications += int(accept and not safe)
        stale_results_applied += int(accept and not fresh)

        # Wait for physical arrival at C.  The planning thread never controls
        # this clock, so a late result cannot delay or rewrite the segment.
        flight_thread.join(timeout=max(wall_end - monotonic(), 0.0) + 0.5)
        if flight_thread.is_alive():
            flight_done.set()
            flight_thread.join(timeout=0.5)
        mapper_thread.join(timeout=0.5)
        if mapper_thread.is_alive():
            raise RuntimeError("concurrent mapper did not stop at publication watermark")
        captured += len(positions)
        mission_time = mission_end
        # Measurements after t_cut deliberately remain queued and are consumed
        # by the next cycle's mapper thread.  This is the second half of the
        # publication double buffer.
        published_path = path_q.copy()
        fallback_reason = None if accept else ",".join(failed_gates)
        state = LongRangeAIPPState(
            decision=cycle,
            mission_time_s=mission_time,
            num_captured=captured,
            num_delivered=delivered,
            num_pending=simulator.buffer.pending_count,
            model_version=simulator.regional_map.version,
            resident_tiles=simulator.regional_map.resident_tile_count,
            fixed_count=fixed_count,
            gradient_steps=cycle_gradient_steps,
            gradient_steps_accepted=cycle_gradient_accepted,
            flight_time_budget_s=flight_time_budget,
            planning_budget_s=planning_budget,
            gradient_budget_s=cycle_gradient_budget,
            gradient_time_s=cycle_gradient_time,
            safety_validation_time_s=cycle_validation_time,
            ipc_time_s=cycle_ipc_time,
            map_update_elapsed_s=cycle_map_elapsed,
            global_plan_elapsed_s=0.0,
            local_plan_elapsed_s=cycle_plan_elapsed,
            plan_elapsed_s=cycle_plan_elapsed,
            deadline_met=on_time,
            control_deadline_met=on_time,
            plan_improved=bool(accept and plan.improved),
            stop_reason=plan.stop_reason if accept else f"publication_fallback:{fallback_reason}",
            min_clearance_m=control_safety.min_clearance_m,
            effective_min_clearance_m=control_safety.effective_min_clearance_m,
            max_climb_angle_deg=control_safety.max_climb_angle_deg,
            min_turn_radius_m=control_safety.min_turn_radius_m,
            path_length_m=control_safety.path_length_m,
            predicted_energy_j=control_safety.predicted_energy_j,
            global_refreshed=False,
            informative_seed_accepted=False,
            global_guidance_accepted=False,
            path_ids=seed_path_ids,
            seed_path_q=seed_path_q,
            new_tail_id=None,
            path_q=published_path,
        )
        states.append(state)
        if observer is not None:
            delivered_world = (
                np.vstack(delivered_world_parts)
                if delivered_world_parts
                else np.empty((0, 3), dtype=np.float64)
            )
            observer.on_decision(simulator, state, delivered_world, positions.copy())
        if verbose:
            print(
                f"decision={cycle:04d} mode=concurrent obs={delivered}/{captured} "
                f"fixed={fixed_count}/{cfg.local_horizon} blocks={block_index} "
                f"budget={planning_budget:.2f}s on_time={on_time} fresh={fresh} "
                f"safe={safe} publish={accept}"
            )

    # Final reconstruction waits for outstanding measurements, but this data
    # transfer is reported separately from flight/planning overlap.
    if simulator.buffer.pending_count:
        release_time = max(mission_time, simulator.buffer.final_ready_time_s)
        X, y, capture, _ = simulator.buffer.release(release_time)
        if len(X):
            batch = ObservationBatch(capture, X, y.reshape(-1))
            processed, standardized = simulator.preprocessor.process(batch)
            elapsed = simulator.regional_map.update(processed, standardized)
            total_map += elapsed
            delivered += int(np.sum(processed.valid_mask))
            if states:
                states[-1].num_delivered = delivered
                states[-1].num_pending = simulator.buffer.pending_count

    rmse_std = simulator.evaluate_rmse_std()
    products: Mapping[str, str] = {}
    if output_directory is not None:
        exporter = MapProductExporter(output_directory)
        from .long_range_simulation import _PhysicalPredictionView

        physical = _PhysicalPredictionView(simulator.regional_map, simulator.preprocessor)
        products = exporter.export_grid(
            physical,
            cfg.bounds_m,
            cfg.product_resolution,
            lambda xy: simulator.terrain.height_numpy(xy[:, 0], xy[:, 1])
            + cfg.reference_agl_m,
            stem=f"long_range_seed_{cfg.seed}",
        )
        timeline = exporter.export_timeline(
            (state.timeline_record() for state in states),
            stem=f"long_range_seed_{cfg.seed}_timeline",
        )
        events_path = Path(output_directory) / f"long_range_seed_{cfg.seed}_events.json"
        events_path.write_text(
            json.dumps(sorted(event_records, key=lambda row: row["monotonic_ns"]), indent=2),
            encoding="utf-8",
        )
        products = dict(products, timeline=timeline, events=str(events_path))

    simulator.regional_map.flush()
    result = LongRangeAIPPResult(
        config=cfg,
        states=states,
        initial_rmse_std=initial_rmse_std,
        final_rmse_std=rmse_std,
        total_map_update_s=total_map,
        total_planning_s=total_plan,
        deadline_misses=deadline_misses,
        control_deadline_violations=control_deadline_violations,
        unsafe_publications=unsafe_publications,
        stale_results_applied=stale_results_applied,
        unsafe_candidates_rejected=unsafe_candidates_rejected,
        improved_cycles=improved_cycles,
        product_paths=products,
        event_records=tuple(sorted(event_records, key=lambda row: row["monotonic_ns"])),
    )
    if observer is not None:
        observer.on_complete(simulator, result)
    return result
