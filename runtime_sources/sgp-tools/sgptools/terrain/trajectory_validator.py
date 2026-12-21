"""Strict post-optimization validation for terrain-aware paths."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, List, Optional

import numpy as np
from shapely.geometry import LineString

from .terrain_transform import TerrainAwareIPPTransform


@dataclass
class TrajectoryValidation:
    safe: bool
    min_clearance: float
    max_clearance: float
    max_climb_angle_deg: float
    path_length_3d: float
    within_bounds: bool
    self_intersects: bool
    min_waypoint_separation: float
    min_nonadjacent_waypoint_separation: float
    coverage_area: float
    violations: List[str]
    warnings: List[str]

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def validate_terrain_path(
    q_path: np.ndarray,
    transform: TerrainAwareIPPTransform,
    samples_per_segment: int = 120,
    distance_budget: Optional[float] = None,
    tolerance: float = 1e-6,
) -> TrajectoryValidation:
    q = np.asarray(q_path, dtype=np.float64).reshape(-1, 3)
    q_dense, world = transform.flight_path(q, samples_per_segment=samples_per_segment)
    clearance = world[:, 2] - transform.terrain.height_numpy(world[:, 0], world[:, 1])
    vectors = world[1:] - world[:-1]
    horizontal = np.linalg.norm(vectors[:, :2], axis=1)
    angles = np.degrees(np.arctan2(np.abs(vectors[:, 2]), horizontal + 1e-12))
    length = float(np.linalg.norm(vectors, axis=1).sum())
    xmin, xmax, ymin, ymax = transform.terrain.bounds
    within_bounds = bool(
        np.all(q[:, 0] >= xmin - tolerance)
        and np.all(q[:, 0] <= xmax + tolerance)
        and np.all(q[:, 1] >= ymin - tolerance)
        and np.all(q[:, 1] <= ymax + tolerance)
    )
    xy_line = LineString(q[:, :2])
    self_intersects = not xy_line.is_simple
    separations = np.linalg.norm(q[1:, :2] - q[:-1, :2], axis=1)
    min_separation = float(separations.min()) if len(separations) else float("inf")
    pairwise = np.linalg.norm(q[:, None, :2] - q[None, :, :2], axis=2)
    nonadjacent_mask = np.triu(np.ones(pairwise.shape, dtype=bool), k=2)
    nonadjacent = pairwise[nonadjacent_mask]
    min_nonadjacent = float(nonadjacent.min()) if len(nonadjacent) else float("inf")
    coverage_area = float(np.ptp(q[:, 0]) * np.ptp(q[:, 1]))
    violations: List[str] = []
    warnings: List[str] = []
    if float(clearance.min()) < transform.clearance_min - tolerance:
        violations.append("minimum_clearance")
    if float(clearance.max()) > transform.clearance_max + tolerance:
        warnings.append("maximum_clearance")
    max_angle = float(angles.max()) if len(angles) else 0.0
    if max_angle > np.degrees(transform.max_climb_angle) + tolerance:
        violations.append("climb_angle")
    if not within_bounds:
        violations.append("map_bounds")
    if self_intersects:
        violations.append("self_intersection")
    if min_separation < transform.min_waypoint_separation - tolerance:
        violations.append("waypoint_separation")
    if min_nonadjacent < transform.min_waypoint_separation - tolerance:
        violations.append("waypoint_duplicate")
    minimum_coverage = transform.minimum_coverage_area
    if minimum_coverage is not None and coverage_area < minimum_coverage - tolerance:
        violations.append("coverage_collapse")
    budget = transform.distance_budget if distance_budget is None else distance_budget
    if budget is not None and length > budget + tolerance:
        violations.append("distance_budget")
    return TrajectoryValidation(
        safe=len(violations) == 0,
        min_clearance=float(clearance.min()),
        max_clearance=float(clearance.max()),
        max_climb_angle_deg=max_angle,
        path_length_3d=length,
        within_bounds=within_bounds,
        self_intersects=self_intersects,
        min_waypoint_separation=min_separation,
        min_nonadjacent_waypoint_separation=min_nonadjacent,
        coverage_area=coverage_area,
        violations=violations,
        warnings=warnings,
    )
