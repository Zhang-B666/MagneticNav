"""Readable, separate-figure visual platform for long-range AIPP."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

import matplotlib.pyplot as plt
from matplotlib import cm, colors
import numpy as np

from .long_range_simulation import (
    LongRangeAIPPResult,
    LongRangeAIPPSimulator,
    LongRangeAIPPState,
)


@dataclass(frozen=True)
class LongRangeVisualizationSpec:
    grid_resolution: int = 45
    display_mode: str = "window"  # window, notebook, or none
    step_mode: bool = True
    auto_advance_s: float = 0.5
    save_step_groups: bool = True
    write_outputs: bool = True
    figure_dpi: int = 130


class LongRangeAIPPVisualizer:
    """Show two initialization figures and one clear pair per waypoint."""

    def __init__(
        self,
        output_directory: str | Path,
        spec: LongRangeVisualizationSpec = LongRangeVisualizationSpec(),
    ) -> None:
        if spec.display_mode not in {"window", "notebook", "none"}:
            raise ValueError("display_mode must be 'window', 'notebook', or 'none'")
        if spec.grid_resolution < 12:
            raise ValueError("grid_resolution must be at least 12")
        self.output_directory = Path(output_directory)
        if spec.write_outputs:
            self.output_directory.mkdir(parents=True, exist_ok=True)
        self.step_directory = self.output_directory / "step_groups"
        if spec.write_outputs and spec.save_step_groups:
            self.step_directory.mkdir(parents=True, exist_ok=True)
        self.spec = spec
        self.query_world: Optional[np.ndarray] = None
        self.truth_nt: Optional[np.ndarray] = None
        self.xx: Optional[np.ndarray] = None
        self.yy: Optional[np.ndarray] = None
        self.terrain_height_m: Optional[np.ndarray] = None
        self.current_path_q: Optional[np.ndarray] = None
        self.seed_path_q: Optional[np.ndarray] = None
        self.current_path_ids = np.empty(0, dtype=np.int64)
        self.current_fixed_count = 1
        self.executed_world = np.empty((0, 3), dtype=np.float64)
        self.decisions: List[int] = []
        self.rmse_std: List[float] = []
        self.map_time_s: List[float] = []
        self.plan_time_s: List[float] = []
        self.gradient_steps: List[int] = []

    @staticmethod
    def _append_points(existing: np.ndarray, new: np.ndarray) -> np.ndarray:
        points = np.asarray(new, dtype=np.float64).reshape(-1, 3)
        if not len(points):
            return existing
        if len(existing) and np.allclose(existing[-1], points[0]):
            points = points[1:]
        return np.vstack((existing, points)) if len(points) else existing

    def _prepare_grid(self, simulator: LongRangeAIPPSimulator) -> None:
        query, truth, (xx, yy) = simulator.field.reference_surface(
            simulator.terrain,
            self.spec.grid_resolution,
            simulator.config.reference_agl_m,
        )
        self.query_world = query
        self.truth_nt = truth.reshape(xx.shape)
        self.xx, self.yy = xx, yy
        self.terrain_height_m = simulator.terrain.height_numpy(xx, yy)

    def _prediction(self, simulator: LongRangeAIPPSimulator):
        assert self.query_world is not None and self.truth_nt is not None
        mean_std = simulator.regional_map.predict(
            self.query_world,
            with_variance=False,
            mutate_cache=False,
        )
        scale = float(np.asarray(simulator.preprocessor.standardizer.scale).reshape(-1)[0])
        center = float(np.asarray(simulator.preprocessor.standardizer.center).reshape(-1)[0])
        mean_nt = np.asarray(mean_std).reshape(self.truth_nt.shape) * scale + center
        return mean_nt, simulator.evaluate_rmse_std()

    def on_initial(
        self,
        simulator: LongRangeAIPPSimulator,
        initial_path_q: np.ndarray,
        calibration_world: np.ndarray,
        initial_rmse_std: float,
    ) -> None:
        del calibration_world
        self._prepare_grid(simulator)
        self.current_path_q = np.asarray(initial_path_q, dtype=np.float64).copy()
        self.seed_path_q = self.current_path_q.copy()
        self.current_path_ids = simulator.initial_path_ids.copy()
        self.current_fixed_count = 1
        self.executed_world = simulator.transform.to_world(self.current_path_q[:1])
        self.decisions = [0]
        self.rmse_std = [initial_rmse_std]
        self.map_time_s = [0.0]
        self.plan_time_s = [0.0]
        self.gradient_steps = [0]

        terrain_figure = self._terrain_figure(
            simulator,
            title="Initialization 1/2: true 3D terrain and initial path",
        )
        self._save(terrain_figure, self.output_directory / "00_initial_terrain.png")
        self._present(terrain_figure)

        magnetic_figure = self._magnetic_figure(
            simulator,
            self.truth_nt,
            title=(
                "Initialization 2/2: magnetic information ground truth\n"
                f"Full-map RMSEstd = {initial_rmse_std:.6f}"
            ),
            value_label="Magnetic anomaly (nT)",
        )
        self._save(magnetic_figure, self.output_directory / "00_initial_magnetic.png")
        self._present(magnetic_figure)

    def on_decision(
        self,
        simulator: LongRangeAIPPSimulator,
        state: LongRangeAIPPState,
        delivered_world: np.ndarray,
        captured_world: np.ndarray,
    ) -> None:
        del delivered_world
        self.current_path_q = np.asarray(state.path_q, dtype=np.float64).copy()
        self.seed_path_q = np.asarray(state.seed_path_q, dtype=np.float64).copy()
        self.current_path_ids = np.asarray(state.path_ids, dtype=np.int64).copy()
        self.current_fixed_count = state.fixed_count
        self.executed_world = self._append_points(self.executed_world, captured_world)
        mean_nt, rmse_std = self._prediction(simulator)
        self.decisions.append(state.decision)
        self.rmse_std.append(rmse_std)
        self.map_time_s.append(state.map_update_elapsed_s)
        self.plan_time_s.append(state.plan_elapsed_s)
        self.gradient_steps.append(state.gradient_steps)

        figure = self._waypoint_group_figure(simulator, state, mean_nt, rmse_std)
        if self.spec.write_outputs and self.spec.save_step_groups:
            self._save(
                figure,
                self.step_directory / f"waypoint_{state.decision:02d}.png",
            )
        self._present(figure)

    def on_complete(
        self,
        simulator: LongRangeAIPPSimulator,
        result: LongRangeAIPPResult,
    ) -> None:
        del simulator
        if self.rmse_std:
            self.rmse_std[-1] = result.final_rmse_std
        figure = self._summary_figure(result)
        self._save(figure, self.output_directory / "final_summary.png")
        self._present(figure)
        self._export_visual_metrics()

    def _waypoint_group_figure(
        self,
        simulator: LongRangeAIPPSimulator,
        state: LongRangeAIPPState,
        mean_nt: np.ndarray,
        rmse_std: float,
    ):
        assert self.xx is not None and self.yy is not None
        assert self.terrain_height_m is not None
        figure = plt.figure(figsize=(15.5, 7.3), constrained_layout=True)
        magnetic_ax = figure.add_subplot(1, 2, 1)
        terrain_ax = figure.add_subplot(1, 2, 2, projection="3d")

        image = self._draw_magnetic_map(
            magnetic_ax,
            mean_nt,
            "Updated magnetic information map",
        )
        self._draw_route_2d(simulator, magnetic_ax, number_waypoints=True)
        figure.colorbar(
            image, ax=magnetic_ax, shrink=0.83,
            label="Predicted magnetic anomaly (nT)",
        )
        self._draw_terrain_surface(
            simulator, terrain_ax, number_waypoints=True, show_zlabel=False,
        )
        terrain_ax.set_title("True 3D terrain and updated path")

        displacement = np.linalg.norm(
            state.path_q[:, :2] - state.seed_path_q[:, :2], axis=1
        )
        figure.suptitle(
            f"Waypoint {state.decision}/{simulator.config.decisions} | "
            f"full-map RMSEstd={rmse_std:.6f} | "
            f"flight/planning={state.flight_time_budget_s:.2f}/{state.planning_budget_s:.2f}s | "
            f"fixed={state.fixed_count}/{simulator.config.local_horizon} | gradients={state.gradient_steps}/"
            f"{state.gradient_steps_accepted} | move max/mean="
            f"{np.max(displacement):.2f}/{np.mean(displacement):.2f}m | {state.stop_reason}"
        )
        return figure

    def _terrain_figure(self, simulator: LongRangeAIPPSimulator, title: str):
        figure = plt.figure(figsize=(10.5, 8.0), constrained_layout=True)
        ax = figure.add_subplot(1, 1, 1, projection="3d")
        terrain_bar = self._draw_terrain_surface(
            simulator, ax, number_waypoints=True, show_zlabel=True,
        )
        ax.set_title(title, pad=18)
        figure.colorbar(
            terrain_bar, ax=ax, shrink=0.67, pad=0.08,
            label="Terrain elevation (m)",
        )
        return figure

    def _magnetic_figure(
        self,
        simulator: LongRangeAIPPSimulator,
        values: np.ndarray,
        title: str,
        value_label: str,
    ):
        figure, ax = plt.subplots(figsize=(10.5, 8.0), constrained_layout=True)
        image = self._draw_magnetic_map(ax, values, title)
        self._draw_route_2d(simulator, ax, number_waypoints=True)
        figure.colorbar(image, ax=ax, shrink=0.84, label=value_label)
        return figure

    def _draw_magnetic_map(self, ax, values: np.ndarray, title: str):
        assert self.xx is not None and self.yy is not None
        image = ax.imshow(
            values.T,
            origin="lower",
            extent=[self.xx.min(), self.xx.max(), self.yy.min(), self.yy.max()],
            cmap="jet",
            interpolation="bilinear",
            aspect="equal",
        )
        ax.set_title(title, pad=12)
        ax.set_xlabel("East (m)")
        ax.set_ylabel("North (m)")
        ax.grid(alpha=0.2)
        return image

    def _draw_route_2d(
        self,
        simulator: LongRangeAIPPSimulator,
        ax,
        number_waypoints: bool,
    ) -> None:
        if len(self.executed_world):
            ax.plot(
                self.executed_world[:, 0], self.executed_world[:, 1],
                color="crimson", linewidth=3.2, label="Flown path", zorder=8,
            )
            ax.scatter(
                self.executed_world[-1, 0], self.executed_world[-1, 1],
                color="gold", edgecolors="black", s=95, marker="*",
                label="Current position", zorder=11,
            )
        if self.current_path_q is None:
            return
        planned = simulator.transform.to_world(self.current_path_q)
        fixed_count = int(np.clip(self.current_fixed_count, 1, len(planned)))
        future_start = max(fixed_count - 1, 0)
        seed = None
        if self.seed_path_q is not None:
            seed = simulator.transform.to_world(self.seed_path_q)
            ax.plot(
                seed[future_start:, 0], seed[future_start:, 1], "o--",
                color="gray", alpha=0.8, linewidth=1.8, markersize=5,
                label="Unvisited route before optimization",
                zorder=7,
            )
        ax.plot(
            planned[future_start:, 0], planned[future_start:, 1], "o--", color="limegreen",
            markeredgecolor="black", markeredgewidth=0.7,
            linewidth=3.0, markersize=7, label="Optimized unvisited route", zorder=10,
        )
        ax.scatter(
            planned[:fixed_count, 0], planned[:fixed_count, 1],
            color="black", s=36, label="Fixed visited waypoints", zorder=12,
        )
        if seed is not None:
            for before, after in zip(seed[fixed_count:], planned[fixed_count:]):
                delta = after[:2] - before[:2]
                if np.linalg.norm(delta) > 1e-8:
                    ax.annotate(
                        "", xy=after[:2], xytext=before[:2],
                        arrowprops=dict(arrowstyle="->", color="darkorange", lw=1.2),
                        zorder=11,
                    )
        if number_waypoints:
            for waypoint_id, point in zip(self.current_path_ids, planned):
                ax.annotate(
                    f"A{int(waypoint_id):02d}", (point[0], point[1]), xytext=(5, 6),
                    textcoords="offset points", fontsize=8, fontweight="bold",
                    color="black", zorder=12,
                )
        ax.legend(loc="best", fontsize=9)

    def _draw_terrain_surface(
        self,
        simulator: LongRangeAIPPSimulator,
        ax,
        number_waypoints: bool,
        show_zlabel: bool,
    ):
        assert self.xx is not None and self.yy is not None
        assert self.terrain_height_m is not None
        norm = colors.Normalize(
            float(np.min(self.terrain_height_m)),
            float(np.max(self.terrain_height_m)),
        )
        ax.plot_surface(
            self.xx, self.yy, self.terrain_height_m,
            facecolors=cm.terrain(norm(self.terrain_height_m)),
            shade=False, alpha=0.9, linewidth=0,
        )
        if len(self.executed_world):
            ax.plot(
                self.executed_world[:, 0], self.executed_world[:, 1],
                self.executed_world[:, 2] + 3.0,
                color="crimson", linewidth=3.6, label="Flown path", zorder=20,
            )
            current = self.executed_world[-1]
            ax.scatter(
                [current[0]], [current[1]], [current[2] + 5.0],
                color="gold", edgecolors="black", s=90, marker="*",
                label="Current position", zorder=25,
            )
        if self.current_path_q is not None:
            planned = simulator.transform.to_world(self.current_path_q)
            fixed_count = int(np.clip(self.current_fixed_count, 1, len(planned)))
            future_start = max(fixed_count - 1, 0)
            seed = None
            if self.seed_path_q is not None:
                seed = simulator.transform.to_world(self.seed_path_q)
                ax.plot(
                    seed[future_start:, 0], seed[future_start:, 1], seed[future_start:, 2] + 2.0,
                    "o--", color="gray", alpha=0.8, linewidth=1.7,
                    markersize=4, label="Unvisited route before optimization", zorder=19,
                )
            ax.plot(
                planned[future_start:, 0], planned[future_start:, 1],
                planned[future_start:, 2] + 3.0,
                "o--", color="limegreen", markeredgecolor="black",
                markeredgewidth=0.6, linewidth=3.0, markersize=6,
                label="Optimized unvisited route", zorder=22,
            )
            ax.scatter(
                planned[:fixed_count, 0], planned[:fixed_count, 1],
                planned[:fixed_count, 2] + 5.0,
                color="black", s=30, label="Fixed visited waypoints", zorder=23,
            )
            if seed is not None:
                for before, after in zip(seed[fixed_count:], planned[fixed_count:]):
                    delta = after - before
                    if np.linalg.norm(delta) > 1e-8:
                        ax.quiver(
                            before[0], before[1], before[2] + 4.0,
                            delta[0], delta[1], delta[2],
                            color="darkorange", arrow_length_ratio=0.22,
                            linewidth=1.0, zorder=24,
                        )
            if number_waypoints:
                for waypoint_id, point in zip(self.current_path_ids, planned):
                    ax.text(
                        point[0], point[1], point[2] + 12.0, f"A{int(waypoint_id):02d}",
                        fontsize=8, fontweight="bold", color="black", zorder=30,
                    )
        ax.set_xlabel("East (m)", labelpad=8)
        ax.set_ylabel("North (m)", labelpad=8)
        ax.set_zlabel("World altitude (m)" if show_zlabel else "", labelpad=8)
        ax.view_init(elev=36, azim=-120)
        ax.set_box_aspect((1.0, 1.0, 0.5))
        ax.legend(loc="upper left", fontsize=9)
        return cm.ScalarMappable(norm=norm, cmap="terrain")

    @staticmethod
    def _summary_figure(result: LongRangeAIPPResult):
        figure, axes = plt.subplots(1, 2, figsize=(10.8, 4.2), constrained_layout=True)
        metrics = (
            ("Initial full-map RMSEstd", result.initial_rmse_std, ""),
            ("Final full-map RMSEstd", result.final_rmse_std, ""),
        )
        for ax, (label, value, unit) in zip(np.asarray(axes).ravel(), metrics):
            ax.axis("off")
            ax.text(0.5, 0.62, label, ha="center", va="center", fontsize=15)
            ax.text(
                0.5, 0.37, f"{value:.6f} {unit}".rstrip(),
                ha="center", va="center", fontsize=24, fontweight="bold",
            )
        figure.suptitle("Final simulation output")
        return figure

    def _save(self, figure, path: Path) -> None:
        if not self.spec.write_outputs:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(path, dpi=self.spec.figure_dpi, bbox_inches="tight")

    def _present(self, figure) -> None:
        try:
            figure.canvas.manager.set_window_title(
                "CURRENT PLATFORM | TWO-PANEL WAYPOINT GROUPS | RMSEstd"
            )
        except AttributeError:
            pass
        if self.spec.display_mode == "none":
            figure.canvas.draw()
            plt.close(figure)
            return
        if self.spec.display_mode == "notebook":
            from IPython.display import display

            display(figure)
            plt.close(figure)
            return
        if self.spec.step_mode:
            plt.show(block=True)
        else:
            plt.show(block=False)
            plt.pause(max(self.spec.auto_advance_s, 0.01))
        plt.close(figure)

    def _export_visual_metrics(self) -> None:
        if not self.spec.write_outputs:
            return
        path = self.output_directory / "visual_metrics.csv"
        with path.open("w", newline="", encoding="utf-8") as stream:
            writer = csv.writer(stream)
            writer.writerow((
                "waypoint", "full_map_rmse_std",
            ))
            for decision, rmse in zip(
                self.decisions, self.rmse_std,
            ):
                writer.writerow((decision, rmse))

    def wait_for_close(self) -> None:
        """Compatibility hook; each separate figure is handled immediately."""

    def close(self) -> None:
        plt.close("all")
