from __future__ import annotations

import csv
import json
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from time import sleep
from typing import Any

import numpy as np

from .drone import DroneEnvironment, create_drone_environment
from .geology import load_geology_definition
from .magnetics import build_field_volume, ore_bodies_from_config
from .mapping import EstimatedMapProvider, create_estimated_map_provider
from .metrics import standardized_map_rmse
from .models import DroneState, MagneticSample, SimulationSnapshot
from .planning import PlannerContext, PlannerInput, create_planner
from .sensor import VirtualMagnetometerArray, paired_tmi_gradients
from .sgp_bridge import SgpWorkerClient
from .terrain import load_terrain


class SimulationEngine:
    def __init__(
        self,
        config: dict[str, Any],
        magnetic_backend: str | None = None,
        drone_backend: str | None = None,
    ):
        self.config = config
        self.magnetic_backend_override = magnetic_backend
        self.drone_backend_override = drone_backend
        self.state = "EMPTY"
        self.terrain = None
        self.geology_definition = None
        self.ore_bodies = []
        self.field_volume = None
        self.magnetometer = None
        self.drone: DroneEnvironment | None = None
        self.planner = None
        self.sgp_runtime: SgpWorkerClient | None = None
        self.estimated_map: EstimatedMapProvider | None = None
        self.drone_state: DroneState | None = None
        self.trajectory_history: list[np.ndarray] = []
        self.samples: list[MagneticSample] = []
        self.max_steps = int(config["drone"].get("max_steps", 4200))
        self.step_count = 0
        self._truth_cache_key: tuple[int, str, float] | None = None
        self._truth_cache: np.ndarray | None = None
        self._estimated_frame_cache = None
        self._planner_sample_cursor = 0

    def prepare(self, force_rebuild_field: bool = False) -> None:
        # Rebuilding the magnetic scene from the GUI must not construct a
        # second Webots Robot/Supervisor object inside the same controller
        # process.  Keep the live flight adapter and only restart the
        # algorithm/model stack when the backend supports scene reconfigure.
        reusable_drone = (
            self.drone
            if force_rebuild_field and hasattr(self.drone, "reconfigure_scene")
            else None
        )
        if reusable_drone is None:
            self.close()
            self.drone = None
        else:
            self._close_algorithm_stack()
        self.state = "TERRAIN_READY"
        self.terrain = load_terrain(self.config)
        if bool(self.config.pop("_fit_domain_to_loaded_terrain", False)):
            self._fit_domain_to_terrain()
        self._ensure_safe_flight_altitude()
        self._resolve_ore_placements()
        self.geology_definition = load_geology_definition(self.config)
        self.ore_bodies = ore_bodies_from_config(self.config)
        self.state = "FIELD_BUILDING"
        self.field_volume = build_field_volume(
            self.config,
            self.terrain,
            backend_override=self.magnetic_backend_override,
            force_rebuild=force_rebuild_field,
        )
        self.magnetometer = VirtualMagnetometerArray(self.field_volume, self.config)
        uses_sgp = (
            str(self.config["planner"].get("provider", "")) == "sgp_aipp"
            or str(self.config["mapping"].get("provider", "")) == "sgp"
        )
        self.sgp_runtime = SgpWorkerClient(self.config, self.terrain) if uses_sgp else None
        self.estimated_map = create_estimated_map_provider(self.config, self.sgp_runtime)
        self.planner = create_planner(self.config, self.sgp_runtime, self.terrain)
        if reusable_drone is not None:
            self.drone = reusable_drone
            self.drone.reconfigure_scene(self.config, self.terrain)
        else:
            self.drone = create_drone_environment(
                self.config, self.terrain, self.drone_backend_override
            )
        self.reset()

    def _close_algorithm_stack(self) -> None:
        """Stop planner/GP workers while leaving a live Webots robot intact."""
        if self.planner is not None and hasattr(self.planner, "close"):
            self.planner.close()
        self.planner = None
        if self.sgp_runtime is not None:
            self.sgp_runtime.close()
        self.sgp_runtime = None
        self.estimated_map = None

    def _fit_domain_to_terrain(self) -> None:
        """Fit a newly imported GeoTIFF to a safe, bounded experiment domain."""
        x0, x1, y0, y1, _, _ = self.terrain.bounds
        span_x = max(float(x1 - x0), 2.0)
        span_y = max(float(y1 - y0), 2.0)
        margin_x = min(max(0.025 * span_x, 1.0), 0.2 * span_x)
        margin_y = min(max(0.025 * span_y, 1.0), 0.2 * span_y)
        safe_x = [x0 + margin_x, x1 - margin_x]
        safe_y = [y0 + margin_y, y1 - margin_y]

        initial = self.config["drone"]["initial_position_enu_m"]
        initial[0] = float(np.clip(float(initial[0]), *safe_x))
        initial[1] = float(np.clip(float(initial[1]), *safe_y))
        self.config["planner"]["x_limits_m"] = [float(value) for value in safe_x]
        self.config["planner"]["y_limits_m"] = [float(value) for value in safe_y]

        # Bound receiver-grid size so a large GeoTIFF cannot accidentally
        # allocate an enormous 3-D SimPEG problem.
        x_step_old = float(self.config["field_volume"]["x_range_m"][2])
        y_step_old = float(self.config["field_volume"]["y_range_m"][2])
        x_step = max(x_step_old, span_x / 40.0)
        y_step = max(y_step_old, span_y / 40.0)
        self.config["field_volume"]["x_range_m"] = [float(x0), float(x1), x_step]
        self.config["field_volume"]["y_range_m"] = [float(y0), float(y1), y_step]

    def _ensure_safe_flight_altitude(self) -> None:
        """Keep the demo trajectory and receiver volume above the loaded DEM."""
        terrain_following_flight = (
            str(self.config["planner"].get("provider", "")) == "sgp_aipp"
            or str(self.config["drone"].get("backend", "")) == "webots"
        )
        if terrain_following_flight:
            sgp_cfg = self.config.get("sgp", {})
            reference_agl = float(sgp_cfg.get("reference_agl_m", 30.0))
            clearance_min = float(sgp_cfg.get("clearance_min_m", 15.0))
            clearance_max = float(sgp_cfg.get("clearance_max_m", 80.0))
            initial = self.config["drone"]["initial_position_enu_m"]
            ground = self.terrain.height_at(float(initial[0]), float(initial[1]))
            if not np.isfinite(ground):
                raise ValueError("无人机初始位置超出DEM范围")
            initial_altitude = ground + reference_agl
            self.config["drone"]["initial_position_enu_m"][2] = initial_altitude
            # The configuration may express the launch Z as AGL.  From this
            # point onward the engine stores an absolute local-ENU altitude so
            # the drone backend must not add the terrain height a second time.
            self.config["drone"]["initial_altitude_mode"] = "absolute"
            self.config["planner"]["altitude_m"] = initial_altitude
            terrain_min = float(np.nanmin(self.terrain.elevation_m))
            terrain_max = float(np.nanmax(self.terrain.elevation_m))
            _, _, z_step = (
                float(value) for value in self.config["field_volume"]["z_range_m"]
            )
            z_min = terrain_min + clearance_min - 2.0
            z_max = terrain_max + clearance_max + 2.0
            self.config["field_volume"]["z_range_m"] = [z_min, z_max, z_step]
            return
        terrain_top = float(np.nanmax(self.terrain.elevation_m))
        requested = float(self.config["planner"]["altitude_m"])
        safe_altitude = max(requested, terrain_top + 10.0)
        self.config["planner"]["altitude_m"] = safe_altitude
        self.config["drone"]["initial_position_enu_m"][2] = safe_altitude
        z_min, z_max, z_step = (float(value) for value in self.config["field_volume"]["z_range_m"])
        z_min = max(z_min, terrain_top + 2.0)
        z_max = max(z_max, safe_altitude + 24.0)
        if z_min > safe_altitude:
            z_min = terrain_top + 2.0
        self.config["field_volume"]["z_range_m"] = [z_min, z_max, z_step]

    def reset(self) -> None:
        if self.drone is None or self.field_volume is None:
            raise RuntimeError("prepare() must be called before reset()")
        self.drone_state = self.drone.reset()
        self.trajectory_history = [self.drone_state.position_world_m.copy()]
        self.samples = []
        self.step_count = 0
        self._planner_sample_cursor = 0
        self._truth_cache_key = None
        self._truth_cache = None
        self._estimated_frame_cache = None
        self.magnetometer.reset()
        self.estimated_map.reset()
        bounds = (
            float(self.field_volume.x_m[0]),
            float(self.field_volume.x_m[-1]),
            float(self.field_volume.y_m[0]),
            float(self.field_volume.y_m[-1]),
            float(self.field_volume.z_m[0]),
            float(self.field_volume.z_m[-1]),
        )
        context = PlannerContext(flight_bounds_m=bounds)
        self.planner.reset(context)
        # Acquire the first real magnetometer observation before SGP's first
        # planning cycle.  This keeps the planner causal while ensuring the
        # first committed flight segment is produced by the IPP flow.
        self._sample_if_due()
        command = self.planner.request_trajectory(
            PlannerInput(
                current_state=self.drone_state,
                new_samples=tuple(self.samples),
                history_view=tuple(self.samples),
                remaining_budget_s=self.max_steps * self.drone.control_timestep_s,
            )
        )
        self._planner_sample_cursor = len(self.samples)
        self.drone.set_trajectory(command)
        self.state = "READY"

    @property
    def simulation_time_s(self) -> float:
        return 0.0 if self.drone_state is None else float(self.drone_state.timestamp_s)

    @property
    def map_altitude_m(self) -> float:
        visualization = self.config["visualization"]
        mode = str(visualization.get("map_altitude_mode", "fixed"))
        if mode == "highest_terrain_clearance":
            clearance_m = float(
                visualization.get(
                    "map_clearance_m",
                    self.config.get("sgp", {}).get("reference_agl_m", 30.0),
                )
            )
            round_m = max(float(visualization.get("map_altitude_round_m", 0.5)), 0.01)
            altitude = float(np.nanmax(self.terrain.elevation_m)) + clearance_m
            altitude = round(altitude / round_m) * round_m
            return float(
                np.clip(altitude, self.field_volume.z_m[0], self.field_volume.z_m[-1])
            )
        fixed_altitude = self.config["visualization"].get("map_altitude_m")
        if fixed_altitude is not None:
            return float(
                np.clip(
                    float(fixed_altitude),
                    self.field_volume.z_m[0],
                    self.field_volume.z_m[-1],
                )
            )
        if self.drone_state is None:
            return float(self.config["planner"]["altitude_m"])
        altitude = float(self.drone_state.position_world_m[2])
        return float(np.clip(altitude, self.field_volume.z_m[0], self.field_volume.z_m[-1]))

    @property
    def map_surface_label(self) -> str:
        visualization = self.config["visualization"]
        mode = str(visualization.get("map_altitude_mode", "fixed"))
        if mode == "highest_terrain_clearance":
            clearance_m = float(
                visualization.get(
                    "map_clearance_m",
                    self.config.get("sgp", {}).get("reference_agl_m", 30.0),
                )
            )
            return f"统一基准面 {self.map_altitude_m:.1f} m（最高地形+{clearance_m:.1f} m）"
        return f"固定基准面 {self.map_altitude_m:.1f} m"

    def start(self) -> None:
        if self.state in {"READY", "PAUSED"}:
            self.state = "RUNNING"

    def pause(self) -> None:
        if self.state == "RUNNING":
            self.state = "PAUSED"

    def toggle_running(self) -> None:
        self.pause() if self.state == "RUNNING" else self.start()

    def _sample_if_due(self) -> tuple[MagneticSample, ...]:
        if not self.magnetometer.due(self.drone_state.timestamp_s):
            return ()
        samples = self.magnetometer.sample_due(self.drone_state)
        self.samples.extend(samples)
        self.estimated_map.update(samples)
        return samples

    def _advance_once(self) -> None:
        if self.state != "RUNNING":
            return
        if (
            bool(getattr(self.planner, "manages_mission_segments", False))
            and bool(getattr(self.planner, "planning_pending", False))
            and self.drone.is_complete()
        ):
            self._request_next_managed_segment()
            return
        self.drone_state = self.drone.step()
        self.trajectory_history.append(self.drone_state.position_world_m.copy())
        self.step_count += 1
        self._sample_if_due()
        if bool(getattr(self.drone, "flight_failed", False)):
            self.state = "FAILED"
            return
        if self.step_count >= self.max_steps:
            # Reaching a configured safety limit is not mission completion.
            # Keep the distinction explicit so an incomplete IPP run cannot be
            # reported as a successful closed-loop verification.
            self.state = "TIME_LIMIT"
            return
        if not self.drone.is_complete():
            return
        if not bool(getattr(self.planner, "manages_mission_segments", False)):
            self.state = "COMPLETED"
            return
        self._request_next_managed_segment()

    def _request_next_managed_segment(self) -> None:
        new_samples = tuple(self.samples[self._planner_sample_cursor :])
        command = self.planner.request_trajectory(
            PlannerInput(
                current_state=self.drone_state,
                new_samples=new_samples,
                history_view=tuple(self.samples),
                remaining_budget_s=max(
                    (self.max_steps - self.step_count) * self.drone.control_timestep_s,
                    0.0,
                ),
            )
        )
        self._planner_sample_cursor = len(self.samples)
        if bool(getattr(self.planner, "mission_complete", False)):
            self.state = "COMPLETED"
            return
        if not len(command.waypoints_m):
            if bool(getattr(self.planner, "planning_pending", False)):
                return
            self.state = "COMPLETED"
            return
        self.drone.set_trajectory(command)

    def step(self) -> SimulationSnapshot:
        self._advance_once()
        return self.snapshot()

    def advance(self) -> None:
        """Advance one control tick without constructing a visualization snapshot."""
        self._advance_once()

    def run(self, steps: int | None = None) -> SimulationSnapshot:
        self.start()
        limit = int(steps if steps is not None else self.max_steps)
        target_step_count = min(self.step_count + limit, self.max_steps)
        while self.step_count < target_step_count:
            before = self.step_count
            self._advance_once()
            if self.state in {"COMPLETED", "FAILED", "TIME_LIMIT"}:
                break
            if self.step_count == before and bool(
                getattr(self.planner, "planning_pending", False)
            ):
                # The SGP optimizer uses a real wall-clock deadline. A tiny
                # yield keeps accelerated headless runs from consuming their
                # entire simulated mission while the worker is still planning.
                sleep(0.01)
        return self.snapshot()

    def snapshot(
        self,
        refresh_estimated: bool = True,
        refresh_truth: bool = True,
    ) -> SimulationSnapshot:
        if self.drone_state is None:
            raise RuntimeError("Simulation has not been prepared")
        altitude = self.map_altitude_m
        component = str(self.config["visualization"].get("truth_component", "tmi"))
        slice_step_m = max(
            float(self.config["visualization"].get("truth_slice_step_m", 1.0)),
            0.1,
        )
        slice_altitude = round(altitude / slice_step_m) * slice_step_m
        truth_key = (id(self.field_volume), component, slice_altitude)
        if refresh_truth or self._truth_cache is None or self._truth_cache_key != truth_key:
            self._truth_cache = self.field_volume.horizontal_slice(slice_altitude, component)
            self._truth_cache_key = truth_key
        if refresh_estimated or self._estimated_frame_cache is None:
            self._estimated_frame_cache = self.estimated_map.snapshot(altitude, self.simulation_time_s)
        return SimulationSnapshot(
            state=self.state,
            simulation_time_s=self.simulation_time_s,
            drone_state=self.drone_state,
            trajectory_m=np.asarray(self.trajectory_history, dtype=float),
            samples=tuple(self.samples),
            truth_map_nt=self._truth_cache,
            estimated_map=self._estimated_frame_cache,
            map_altitude_m=altitude,
            current_waypoint_index=int(
                getattr(self.planner, "completed_segments", self.drone.current_waypoint_index)
            ),
            total_waypoints=int(
                max(
                    getattr(self.planner, "total_waypoints", self.drone.total_waypoints),
                    1,
                )
            ),
        )

    def _resolve_ore_placements(self) -> None:
        """Resolve UI burial depth to an absolute ENU z below the local terrain."""
        for item in self.config.get("ore_bodies", []):
            center = list(item.get("center_enu_m", [0.0, 0.0, 0.0]))
            x_m, y_m = float(center[0]), float(center[1])
            ground_m = self.terrain.height_at(x_m, y_m)
            if not np.isfinite(ground_m):
                raise ValueError(f"矿体位置 ({x_m:.1f}, {y_m:.1f}) 超出DEM范围")
            depth_m = float(item.get("depth_below_ground_m", abs(float(center[2]))))
            item["depth_below_ground_m"] = max(depth_m, 0.5)
            item["center_enu_m"] = [x_m, y_m, ground_m - item["depth_below_ground_m"]]

    def ore_depth_below_ground(self, body_index: int = 0) -> float:
        if body_index >= len(self.ore_bodies):
            return 0.0
        body = self.ore_bodies[body_index]
        ground_m = self.terrain.height_at(float(body.center_enu_m[0]), float(body.center_enu_m[1]))
        return float(ground_m - body.center_enu_m[2])

    def configure_primary_ore(
        self,
        shape: str | None,
        x_m: float,
        y_m: float,
        depth_m: float,
        dimensions_m: list[float],
        susceptibility_si: float,
    ) -> None:
        if shape is None:
            self.config["ore_bodies"] = []
            self.prepare(force_rebuild_field=True)
            return
        if shape not in {"ellipsoid", "sphere", "prism", "cylinder"}:
            raise ValueError(f"Unsupported ore body shape: {shape}")
        dimensions = [max(float(value), 1.0) for value in dimensions_m]
        if shape == "sphere":
            dimensions = [dimensions[0], dimensions[0], dimensions[0]]
        old = self.config.get("ore_bodies", [{}])[0] if self.config.get("ore_bodies") else {}
        ore = {
            "id": str(old.get("id", "ore_01")),
            "shape": shape,
            "center_enu_m": [float(x_m), float(y_m), 0.0],
            "depth_below_ground_m": max(float(depth_m), 0.5),
            "dimensions_m": dimensions,
            "euler_deg": list(old.get("euler_deg", [0.0, 20.0, 32.0])),
            "susceptibility_si": max(float(susceptibility_si), 0.0),
            "remanent_magnetization_enu_am": list(
                old.get("remanent_magnetization_enu_am", [0.0, 0.0, 0.0])
            ),
            "color": str(old.get("color", "#ff6b35")),
        }
        self.config["ore_bodies"] = [ore]
        self.prepare(force_rebuild_field=True)

    def move_primary_ore(self, x_m: float, y_m: float, depth_m: float) -> None:
        if not self.ore_bodies:
            raise RuntimeError("No ore body is configured")
        body = self.ore_bodies[0]
        self.configure_primary_ore(
            body.shape,
            x_m,
            y_m,
            depth_m,
            body.dimensions_m.tolist(),
            body.susceptibility_si,
        )

    def load_geotiff(self, path: Path) -> None:
        self.load_terrain_file(path)

    def load_terrain_file(self, path: Path) -> None:
        """Import the supplied native DEM NPZ or a georeferenced GeoTIFF."""
        path = Path(path).resolve()
        if path.suffix.lower() not in {".npz", ".tif", ".tiff"}:
            raise ValueError("请选择地形NPZ或GeoTIFF文件")
        self.config["terrain"].update({"provider": "npz" if path.suffix.lower() == ".npz" else "geotiff", "path": str(path)})
        for key in ("display_name", "provenance", "source_url", "license"):
            self.config["terrain"].pop(key, None)
        self.config["_fit_domain_to_loaded_terrain"] = True
        self.prepare(force_rebuild_field=True)

    def load_geology_file(self, path: Path) -> None:
        """Load a layered host-rock definition and rebuild the magnetic truth field."""
        geology_config = {
            **self.config.get("geology", {}),
            "enabled": True,
            "provider": "layered_file",
            "source": str(path.resolve()),
        }
        # An interactively imported file owns its own base depth. Keeping the
        # previous scenario's value here would make an otherwise valid custom
        # layer stack fail validation against the old 120 m default.
        geology_config.pop("base_depth_m", None)
        geology_config.pop("base_mode", None)
        self.config["geology"] = geology_config
        self.prepare(force_rebuild_field=True)

    def export_run(self, output_root: Path | None = None) -> Path:
        if output_root is None:
            output_root = Path(self.config["_project_root"]) / "outputs"
        run_id = datetime.now().strftime("run_%Y%m%d_%H%M%S")
        run_dir = output_root / run_id
        run_dir.mkdir(parents=True, exist_ok=False)

        with (run_dir / "trajectory.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(["index", "x_m", "y_m", "z_m"])
            for index, point in enumerate(self.trajectory_history):
                writer.writerow([index, *[float(value) for value in point]])

        with (run_dir / "magnetic_samples.csv").open("w", newline="", encoding="utf-8-sig") as stream:
            writer = csv.writer(stream)
            writer.writerow(
                [
                    "timestamp_s", "sensor_id", "x_m", "y_m", "z_m", "bx_anom_nt", "by_anom_nt",
                    "bz_anom_nt", "tmi_anom_nt", "tmi_total_nt", "bx_sensor_nt", "by_sensor_nt",
                    "bz_sensor_nt", "valid", "quality_flags",
                ]
            )
            for sample in self.samples:
                writer.writerow(
                    [
                        sample.timestamp_s,
                        sample.sensor_id,
                        *sample.position_world_m.tolist(),
                        *sample.b_anomaly_world_nt.tolist(),
                        sample.tmi_anomaly_nt,
                        sample.tmi_total_nt,
                        *sample.b_total_sensor_nt.tolist(),
                        sample.valid,
                        "|".join(sample.quality_flags),
                    ]
                )

        gradient_records = paired_tmi_gradients(self.samples)
        with (run_dir / "magnetic_gradients.csv").open(
            "w", newline="", encoding="utf-8-sig"
        ) as stream:
            fieldnames = [
                "timestamp_s", "sensor_a", "sensor_b", "baseline_m",
                "baseline_e_m", "baseline_n_m", "baseline_u_m",
                "tmi_a_nt", "tmi_b_nt", "directional_gradient_nt_per_m",
            ]
            writer = csv.DictWriter(stream, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(gradient_records)

        snapshot = self.snapshot()
        np.savez_compressed(
            run_dir / "estimated_map.npz",
            x_m=snapshot.estimated_map.x_m,
            y_m=snapshot.estimated_map.y_m,
            mean_nt=snapshot.estimated_map.mean_nt,
            valid_mask=snapshot.estimated_map.valid_mask,
        )
        clean_config = {key: value for key, value in self.config.items() if not key.startswith("_")}
        (run_dir / "scenario_snapshot.json").write_text(
            json.dumps(clean_config, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        manifest = {
            "run_id": run_id,
            "state": self.state,
            "steps": self.step_count,
            "samples": len(self.samples),
            "magnetometers": int(self.magnetometer.sensor_count),
            "gradient_records": len(gradient_records),
            "terrain": self.terrain.source_name,
            "terrain_is_real": self.terrain.is_real,
            "magnetic_backend": self.field_volume.backend,
            "geology": self.field_volume.metadata.get("geology", {}),
            "drone_backend": type(self.drone).__name__,
            "planner": type(self.planner).__name__,
            "mapping": type(self.estimated_map).__name__,
            "algorithm_status": self.algorithm_status,
            "algorithm_error": str(getattr(self.planner, "last_error", "")),
            "flight_failure": str(getattr(self.drone, "failure_reason", "")),
        }
        metrics = standardized_map_rmse(
            self.field_volume.x_m,
            self.field_volume.y_m,
            snapshot.truth_map_nt,
            snapshot.estimated_map.x_m,
            snapshot.estimated_map.y_m,
            snapshot.estimated_map.mean_nt,
            snapshot.estimated_map.valid_mask,
        )
        manifest["magnetic_map_evaluation"] = {
            "product": "residual_total_magnetic_anomaly",
            "unit": "nT",
            "surface": self.map_surface_label,
            "altitude_m": snapshot.map_altitude_m,
            "rmse_nt": metrics.rmse_nt,
            "ground_truth_min_nt": metrics.truth_min_nt,
            "ground_truth_max_nt": metrics.truth_max_nt,
            "ground_truth_range_nt": metrics.truth_range_nt,
            "normalized_rmse_01": metrics.normalized_rmse_01,
            "clipped_estimate_cells": metrics.clipped_estimate_count,
            "coverage_fraction": metrics.coverage_fraction,
            "normalization": (
                "Ground-Truth min-max scaling for both maps; estimate clipped "
                "to [0,1]; RMSE computed in normalized space"
            ),
        }
        if self.sgp_runtime is not None and self.sgp_runtime.latest_plan is not None:
            manifest["latest_sgp_plan"] = self.sgp_runtime.latest_plan
        if self.sgp_runtime is not None:
            ipp_events = list(self.sgp_runtime.ipp_events)
            (run_dir / "sgp_ipp_events.json").write_text(
                json.dumps(ipp_events, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            plan_events = [
                event for event in ipp_events if event.get("event") == "IPP_PLAN_CYCLE"
            ]
            manifest["sgp_ipp_verification"] = {
                "seed_method": (
                    None
                    if self.sgp_runtime.initialization_audit is None
                    else self.sgp_runtime.initialization_audit.get("seed_method")
                ),
                "plan_cycles": len(plan_events),
                "published_candidates": sum(
                    bool(event.get("published", False)) for event in plan_events
                ),
                "fallback_cycles": sum(
                    not bool(event.get("published", False)) for event in plan_events
                ),
                "model_versions": sorted(
                    {int(event.get("model_version", 0)) for event in plan_events}
                ),
                "max_suffix_move_m": max(
                    (float(event.get("max_suffix_move_m", 0.0)) for event in plan_events),
                    default=0.0,
                ),
                "event_log": "sgp_ipp_events.json",
            }
        (run_dir / "run_manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return run_dir

    def close(self) -> None:
        if self.drone is not None:
            self.drone.close()
            self.drone = None
        self._close_algorithm_stack()

    @property
    def algorithm_status(self) -> str:
        if self.sgp_runtime is not None:
            return str(getattr(self.planner, "status_text", self.sgp_runtime.latest_status))
        return "固定往复式航线 / 占位建图"
