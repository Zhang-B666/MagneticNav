"""Shared SGP-Tools initialization for externally executed IPP missions."""

from __future__ import annotations

import math

import numpy as np

from sgptools.utils.misc import get_inducing_pts
from sgptools.utils.tsp import run_tsp


def build_kmeans_tsp_route(
    bounds_m: tuple[float, float, float, float],
    start_xy_m: np.ndarray,
    total_count: int,
    reference_agl_m: float,
    seed: int,
    margin_ratio: float = 0.08,
    tsp_time_limit_s: int = 2,
) -> np.ndarray:
    """Build the original SGP-Tools global seed: k-means anchors plus TSP.

    The external vehicle position is the first fixed waypoint.  All remaining
    waypoints are selected without magnetic truth or measurements; only the
    mission geometry enters the seed.  This is the same initialization used by
    ``LongRangeAIPPSimulator`` and avoids injecting an application-specific
    lawnmower route into the ContinuousSGP optimizer.
    """

    xmin, xmax, ymin, ymax = (float(value) for value in bounds_m)
    total_count = int(total_count)
    if total_count < 2:
        raise ValueError("total_count must contain at least two waypoints")
    start_xy = np.asarray(start_xy_m, dtype=np.float64).reshape(-1)
    if start_xy.shape != (2,) or not np.all(np.isfinite(start_xy)):
        raise ValueError("start_xy_m must contain two finite coordinates")
    if not (xmin <= start_xy[0] <= xmax and ymin <= start_xy[1] <= ymax):
        raise ValueError("start_xy_m must lie inside the mission bounds")

    margin_x = float(margin_ratio) * (xmax - xmin)
    margin_y = float(margin_ratio) * (ymax - ymin)
    anchor_count = total_count - 1
    grid_side = max(8, int(math.ceil(math.sqrt(anchor_count * 12))))
    x = np.linspace(xmin + margin_x, xmax - margin_x, grid_side)
    y = np.linspace(ymin + margin_y, ymax - margin_y, grid_side)
    xx, yy = np.meshgrid(x, y, indexing="ij")
    objective_xy = np.column_stack((xx.ravel(), yy.ravel()))
    anchors_xy = get_inducing_pts(objective_xy, anchor_count, seed=int(seed) + 101)

    paths, _ = run_tsp(
        anchors_xy,
        num_vehicles=1,
        start_nodes=start_xy.reshape(1, 2),
        time_limit=max(int(tsp_time_limit_s), 1),
    )
    if paths is None or not len(paths) or len(paths[0]) != total_count:
        # Deterministic nearest-neighbour fallback retains the globally spread
        # k-means anchors if OR-Tools cannot return within its time limit.
        remaining = list(range(len(anchors_xy)))
        ordered = [start_xy]
        while remaining:
            cursor = ordered[-1]
            index = min(
                remaining,
                key=lambda item: float(np.linalg.norm(anchors_xy[item] - cursor)),
            )
            ordered.append(anchors_xy[index])
            remaining.remove(index)
        route_xy = np.asarray(ordered, dtype=np.float64)
    else:
        route_xy = np.asarray(paths[0], dtype=np.float64)

    route_q = np.column_stack(
        (route_xy, np.full(len(route_xy), float(reference_agl_m)))
    )
    return route_q.astype(np.float64)
