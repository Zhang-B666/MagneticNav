from __future__ import annotations

import json
import os
import subprocess
import threading
from collections import deque
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .config import resolve_project_path
from .models import DroneState, MagneticSample, TerrainModel


RESPONSE_PREFIX = "GUIDE_MAP_RESPONSE:"
PROTOCOL_VERSION = 1


class SgpWorkerError(RuntimeError):
    pass


class SgpWorkerClient:
    """Persistent bridge from GUIDE MAP to the Python 3.10 SGP environment."""

    def __init__(self, config: dict[str, Any], terrain: TerrainModel):
        self.config = config
        self.terrain = terrain
        self.sgp_config = dict(config.get("sgp", {}))
        self.process: subprocess.Popen[str] | None = None
        self._next_request_id = 1
        self._events: dict[int, threading.Event] = {}
        self._responses: dict[int, dict[str, Any]] = {}
        self._condition_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._reader_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self.stderr_tail: deque[str] = deque(maxlen=80)
        self.stdout_tail: deque[str] = deque(maxlen=40)
        self.sent_sample_keys: set[tuple[Any, ...]] = set()
        self._last_selected_sample_time_s = -float("inf")
        self.latest_map: dict[str, Any] | None = None
        self.latest_plan: dict[str, Any] | None = None
        self.initialization_audit: dict[str, Any] | None = None
        self.ipp_events: list[dict[str, Any]] = []
        self.latest_status = "SGP尚未启动"
        self.initialized = False
        self.planning_active = False

    def _paths(self) -> tuple[Path, Path, Path]:
        repo = Path(self.sgp_config.get("repo_path", r"E:\SGP-too\sgp-tools"))
        python = Path(self.sgp_config.get("python_path", r"E:\SGP-too\.conda-env\python.exe"))
        worker = Path(
            self.sgp_config.get(
                "worker_path", repo / "integration" / "guide_map_worker.py"
            )
        )
        return tuple(resolve_project_path(self.config, value).resolve() for value in (repo, python, worker))

    def start(self) -> None:
        if self.process is not None and self.process.poll() is None:
            return
        repo, python, worker = self._paths()
        for path, label in ((repo, "SGP仓库"), (python, "SGP Python"), (worker, "SGP Worker")):
            if not path.exists():
                raise SgpWorkerError(f"{label}不存在：{path}")
        environment = os.environ.copy()
        environment.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
        environment.setdefault("PYTHONIOENCODING", "utf-8")
        environment.setdefault("PYTHONUTF8", "1")
        # Formal runs start several independent Webots/SGP workers.  Bound
        # each TensorFlow/BLAS process so six jobs do not each create a full
        # machine-sized thread pool and distort planning-time measurements.
        environment["OMP_NUM_THREADS"] = "2"
        environment["OPENBLAS_NUM_THREADS"] = "2"
        environment["MKL_NUM_THREADS"] = "2"
        environment["TF_NUM_INTRAOP_THREADS"] = "2"
        environment["TF_NUM_INTEROP_THREADS"] = "1"
        creation_flags = 0x08000000 if os.name == "nt" else 0
        self.process = subprocess.Popen(
            [str(python), "-u", "-c",
             "import sys,runpy;sys.path.insert(0,sys.argv[1]);runpy.run_path(sys.argv[2],run_name='__main__')",
             str(repo), str(worker)],
            cwd=str(repo),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            env=environment,
            creationflags=creation_flags,
        )
        self.latest_status = "正在加载SGP算法"
        self._reader_thread = threading.Thread(
            target=self._read_stdout, name="guide-map-sgp-stdout", daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=self._read_stderr, name="guide-map-sgp-stderr", daemon=True
        )
        self._reader_thread.start()
        self._stderr_thread.start()

    def _read_stdout(self) -> None:
        assert self.process is not None and self.process.stdout is not None
        for raw in self.process.stdout:
            line = raw.rstrip("\r\n")
            if not line.startswith(RESPONSE_PREFIX):
                if line:
                    self.stdout_tail.append(line)
                continue
            try:
                response = json.loads(line[len(RESPONSE_PREFIX) :])
                request_id = int(response["request_id"])
            except Exception:
                self.stdout_tail.append(line)
                continue
            with self._condition_lock:
                self._responses[request_id] = response
                event = self._events.get(request_id)
            if event is not None:
                event.set()
        self._wake_waiters_after_exit()

    def _read_stderr(self) -> None:
        assert self.process is not None and self.process.stderr is not None
        for raw in self.process.stderr:
            line = raw.rstrip("\r\n")
            if line:
                self.stderr_tail.append(line)

    def _wake_waiters_after_exit(self) -> None:
        exit_code = None if self.process is None else self.process.poll()
        with self._condition_lock:
            pending = list(self._events.items())
            for request_id, _ in pending:
                self._responses.setdefault(
                    request_id,
                    {
                        "request_id": request_id,
                        "ok": False,
                        "error": f"SGP Worker已退出，返回码：{exit_code}",
                    },
                )
        for _, event in pending:
            event.set()

    def request(
        self,
        command: str,
        payload: dict[str, Any] | None = None,
        timeout_s: float = 10.0,
    ) -> dict[str, Any]:
        self.start()
        assert self.process is not None and self.process.stdin is not None
        if self.process.poll() is not None:
            raise SgpWorkerError(f"SGP Worker未运行，返回码：{self.process.returncode}")
        with self._condition_lock:
            request_id = self._next_request_id
            self._next_request_id += 1
            event = threading.Event()
            self._events[request_id] = event
        message = {
            "request_id": request_id,
            "command": command,
            "payload": payload or {},
        }
        try:
            encoded = json.dumps(message, ensure_ascii=False, allow_nan=False)
            with self._write_lock:
                self.process.stdin.write(encoded + "\n")
                self.process.stdin.flush()
        except Exception as exc:
            with self._condition_lock:
                self._events.pop(request_id, None)
            raise SgpWorkerError(f"无法向SGP Worker发送命令：{exc}") from exc
        if not event.wait(max(float(timeout_s), 0.01)):
            with self._condition_lock:
                self._events.pop(request_id, None)
                self._responses.pop(request_id, None)
            tail = " | ".join(list(self.stderr_tail)[-3:])
            detail = f"；最近日志：{tail}" if tail else ""
            raise SgpWorkerError(f"SGP命令 {command} 等待超时{detail}")
        with self._condition_lock:
            self._events.pop(request_id, None)
            response = self._responses.pop(request_id)
        if not response.get("ok", False):
            error = str(response.get("error", "SGP Worker返回未知错误"))
            raise SgpWorkerError(error)
        result = dict(response.get("result") or {})
        if "map" in result:
            self.latest_map = dict(result["map"])
        if "plan" in result:
            self.latest_plan = dict(result["plan"])
        return result

    def _settings(self) -> dict[str, Any]:
        defaults = {
            "reference_agl_m": 30.0,
            "clearance_min_m": 15.0,
            "clearance_max_m": 80.0,
            "max_climb_angle_deg": 20.0,
            "max_vertical_speed_mps": 5.0,
            "min_turn_radius_m": 0.0,
            "max_segment_length_m": 180.0,
            "cruise_speed_mps": float(
                self.config.get("drone", {}).get(
                    "tracking_speed_mps",
                    self.config["planner"].get("speed_mps", 3.0),
                )
            ),
            "local_horizon": 12,
            "kernel_lengthscale_xy_m": 12.0,
            "kernel_lengthscale_z_m": 90.0,
            "inducing_per_tile": 48,
            "global_inducing": 96,
            "max_active_tiles": 9,
            "freeze_standardizer_after": 24,
            "initial_calibration_samples": 24,
            "outlier_mad_threshold": 1.0e6,
            "planning_budget_s": 3.0,
            "planning_budget_mode": "segment_flight_time",
            "command_lead_time_s": 0.10,
            "cycle_compute_cap_s": 12.0,
            "preflight_timeout_s": 60.0,
            "global_objective_resolution": 16,
            "segment_reference_points": 12,
            "shadow_update_every": 2,
            "input_sampling_hz": 2.0,
            "max_samples_per_update": 64,
            "seed": int(self.config.get("scenario", {}).get("seed", 0)),
        }
        defaults.update(self.sgp_config)
        for key in ("repo_path", "python_path", "worker_path", "init_timeout_s"):
            defaults.pop(key, None)
        return defaults

    def initialize(
        self,
        current_state: DroneState,
        map_x_m: np.ndarray,
        map_y_m: np.ndarray,
        map_altitude_m: float,
        map_surface_z_m: np.ndarray | None = None,
    ) -> dict[str, Any]:
        planner_cfg = self.config["planner"]
        xmin, xmax = (float(v) for v in planner_cfg["x_limits_m"])
        if "y_limits_m" in planner_cfg:
            ymin, ymax = (float(v) for v in planner_cfg["y_limits_m"])
        else:
            y_values = [float(v) for v in planner_cfg["y_lines_m"]]
            ymin, ymax = min(y_values), max(y_values)
        payload = {
            "protocol_version": PROTOCOL_VERSION,
            "terrain": {
                "bounds_xy_m": [
                    float(self.terrain.x_m[0]),
                    float(self.terrain.x_m[-1]),
                    float(self.terrain.y_m[0]),
                    float(self.terrain.y_m[-1]),
                ],
                "elevation_m": np.asarray(self.terrain.elevation_m, dtype=float).tolist(),
            },
            "mission_polygon_enu_m": [
                [xmin, ymin],
                [xmax, ymin],
                [xmax, ymax],
                [xmin, ymax],
            ],
            "start_position_world_m": np.asarray(
                current_state.position_world_m, dtype=float
            ).tolist(),
            "map_x_m": np.asarray(map_x_m, dtype=float).tolist(),
            "map_y_m": np.asarray(map_y_m, dtype=float).tolist(),
            "map_altitude_m": float(map_altitude_m),
            "map_surface_z_m": (
                None
                if map_surface_z_m is None
                else np.asarray(map_surface_z_m, dtype=float).tolist()
            ),
            "settings": self._settings(),
        }
        self.sent_sample_keys.clear()
        self._last_selected_sample_time_s = -float("inf")
        self.latest_map = None
        self.latest_plan = None
        self.initialization_audit = None
        self.ipp_events.clear()
        self.latest_status = "正在初始化SGP地图与路径优化器"
        result = self.request(
            "INIT",
            payload,
            timeout_s=float(self.sgp_config.get("init_timeout_s", 120.0)),
        )
        self.initialized = True
        self.initialization_audit = {
            "event": "IPP_INITIALIZED",
            "seed_method": str(result.get("seed_method", "unknown")),
            "seed_path_hash": str(result.get("seed_path_hash", "")),
            "model_version": int(result.get("model_version", 0)),
            "waypoint_count": len(result.get("path_q") or []),
            "planner_timing": dict(result.get("planner_timing") or {}),
            "runtime_python": result.get("runtime_python"),
            "sgp_source": result.get("sgp_source"),
        }
        self.ipp_events.append(dict(self.initialization_audit))
        self.latest_status = "SGP已就绪"
        return result

    @staticmethod
    def _sample_key(sample: MagneticSample) -> tuple[Any, ...]:
        position = np.asarray(sample.position_world_m, dtype=float)
        return (
            sample.sensor_id,
            round(float(sample.timestamp_s), 6),
            round(float(position[0]), 4),
            round(float(position[1]), 4),
            round(float(position[2]), 4),
        )

    def _new_observation_rows(
        self, samples: Sequence[MagneticSample]
    ) -> tuple[list[dict[str, Any]], list[tuple[Any, ...]], float | None]:
        candidates: list[tuple[dict[str, Any], float]] = []
        keys: list[tuple[Any, ...]] = []
        minimum_dt = 1.0 / max(
            float(self.sgp_config.get("input_sampling_hz", 2.0)), 1e-6
        )
        selected_time = float(self._last_selected_sample_time_s)
        groups: dict[float, list[MagneticSample]] = {}
        for sample in sorted(samples, key=lambda item: float(item.timestamp_s)):
            key = self._sample_key(sample)
            if key in self.sent_sample_keys:
                continue
            keys.append(key)
            groups.setdefault(round(float(sample.timestamp_s), 6), []).append(sample)

        # Two or more synchronous boom sensors are fused into one common-mode
        # TMI observation for the field map.  Their differential product is
        # exported separately as a gradient; feeding both near-duplicate points
        # independently would overstate the GP observation count.
        for timestamp_key, group in sorted(groups.items()):
            timestamp = float(timestamp_key)
            if timestamp < selected_time + minimum_dt - 1e-9:
                continue
            valid_group = [sample for sample in group if sample.valid]
            source_group = valid_group or group
            position = np.mean(
                [np.asarray(sample.position_world_m, dtype=float) for sample in source_group],
                axis=0,
            )
            values = []
            for sample in source_group:
                if str(self.config["mapping"].get("component", "tmi")) == "tmi_total":
                    value = float(sample.tmi_total_nt)
                    if not np.isfinite(value):
                        value = float(np.linalg.norm(sample.b_total_sensor_nt))
                else:
                    value = float(sample.tmi_anomaly_nt)
                values.append(value)
            value = float(np.nanmean(values)) if values else float("nan")
            finite = bool(np.all(np.isfinite(position)) and np.isfinite(value))
            candidates.append(
                ({
                    "timestamp_s": timestamp,
                    "position_world_m": np.nan_to_num(
                        position, nan=0.0, posinf=0.0, neginf=0.0
                    ).tolist(),
                    "magnetic_nt": value if np.isfinite(value) else 0.0,
                    "valid": bool(valid_group and finite),
                    "fused_sensor_count": len(valid_group),
                }, timestamp)
            )
            selected_time = timestamp
        limit = max(int(self.sgp_config.get("max_samples_per_update", 64)), 1)
        if len(candidates) > limit:
            indices = np.linspace(0, len(candidates) - 1, limit, dtype=int)
            candidates = [candidates[int(index)] for index in indices]
        rows = [row for row, _ in candidates]
        final_selected_time = candidates[-1][1] if candidates else None
        return rows, keys, final_selected_time

    def _commit_keys(
        self, keys: Sequence[tuple[Any, ...]], selected_time: float | None
    ) -> None:
        self.sent_sample_keys.update(keys)
        if selected_time is not None:
            self._last_selected_sample_time_s = max(
                self._last_selected_sample_time_s, float(selected_time)
            )

    def update(self, samples: Sequence[MagneticSample]) -> dict[str, Any]:
        if not self.initialized:
            return {}
        rows, keys, selected_time = self._new_observation_rows(samples)
        result = self.request(
            "UPDATE" if rows else "MAP",
            {"observations": rows},
            timeout_s=float(self.sgp_config.get("map_timeout_s", 15.0)),
        )
        self._commit_keys(keys, selected_time)
        if rows:
            self.latest_status = (
                f"SGP建图版本 {result.get('model_version', 0)} · "
                f"已接收 {result.get('accepted', 0)} 个新样本"
            )
        return result

    def replan(
        self,
        samples: Sequence[MagneticSample],
        path_q: np.ndarray,
        fixed_count: int,
        current_state: DroneState,
    ) -> dict[str, Any]:
        if not self.initialized:
            raise SgpWorkerError("SGP Worker尚未初始化")
        rows, keys, selected_time = self._new_observation_rows(samples)
        planning_budget = self._planning_budget(path_q, fixed_count)
        self.latest_status = f"正在重规划第 {fixed_count} 个航段"
        self.planning_active = True
        try:
            result = self.request(
                "REPLAN",
                {
                    "observations": rows,
                    "path_q": np.asarray(path_q, dtype=float).tolist(),
                    "fixed_count": int(fixed_count),
                    "current_position_world_m": np.asarray(
                        current_state.position_world_m, dtype=float
                    ).tolist(),
                    "simulation_time_s": float(current_state.timestamp_s),
                    "planning_budget_s": planning_budget,
                },
                timeout_s=planning_budget
                + float(self.sgp_config.get("map_timeout_s", 15.0))
                + float(self.sgp_config.get("replan_grace_s", 8.0)),
            )
        finally:
            self.planning_active = False
        self._commit_keys(keys, selected_time)
        plan = result.get("plan") or {}
        audit = dict(result.get("audit") or {})
        if audit:
            audit["event"] = "IPP_PLAN_CYCLE"
            audit["simulation_time_s"] = float(current_state.timestamp_s)
            self.ipp_events.append(audit)
        self.latest_status = (
            f"SGP地图v{result.get('model_version', 0)} · "
            f"梯度步 {plan.get('gradient_steps', 0)} · "
            f"{'发布新航段' if plan.get('published', False) else '保留安全后缀'} · "
            f"{plan.get('stop_reason', '无状态')}"
        )
        return result

    def _planning_budget(self, path_q: np.ndarray, fixed_count: int) -> float:
        mode = str(
            self.sgp_config.get("planning_budget_mode", "segment_flight_time")
        )
        if mode == "fixed":
            return max(float(self.sgp_config.get("planning_budget_s", 3.0)), 0.05)
        if mode != "segment_flight_time":
            raise SgpWorkerError(f"未知SGP规划预算模式：{mode}")

        route = np.asarray(path_q, dtype=float).reshape(-1, 3)
        segment_index = int(fixed_count) - 1
        if segment_index < 0 or segment_index + 1 >= len(route):
            return 0.05
        q_start, q_end = route[segment_index : segment_index + 2]
        fractions = np.linspace(0.0, 1.0, 120)
        xy = q_start[None, :2] + fractions[:, None] * (q_end - q_start)[None, :2]
        agl = q_start[2] + fractions * (q_end[2] - q_start[2])
        z = np.asarray(
            [self.terrain.height_at(float(x), float(y)) for x, y in xy],
            dtype=float,
        ) + agl
        world = np.column_stack((xy, z))
        delta = np.diff(world, axis=0)
        cruise = max(
            float(
                self.sgp_config.get(
                    "cruise_speed_mps",
                    self.config.get("drone", {}).get("tracking_speed_mps", 3.0),
                )
            ),
            1e-3,
        )
        vertical = max(float(self.sgp_config.get("max_vertical_speed_mps", 5.0)), 1e-3)
        duration = float(
            np.maximum(
                np.linalg.norm(delta[:, :2], axis=1) / cruise,
                np.abs(delta[:, 2]) / vertical,
            ).sum()
        )
        budget = max(
            duration - float(self.sgp_config.get("command_lead_time_s", 0.10)),
            0.05,
        )
        cap = self.sgp_config.get("cycle_compute_cap_s", 12.0)
        if cap is not None:
            budget = min(budget, max(float(cap), 0.05))
        return budget

    def close(self) -> None:
        process = self.process
        if process is None:
            return
        if process.poll() is None:
            try:
                self.request("SHUTDOWN", timeout_s=3.0)
            except Exception:
                pass
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3.0)
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except Exception:
                    pass
        self.process = None
        self.initialized = False
        self.planning_active = False
        self.latest_status = "SGP已关闭"
