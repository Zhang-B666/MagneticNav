"""Planner-independent terrain, geofence and kinematic feasibility layer."""

from __future__ import annotations


def certify_action(path, ground, array_radius_m, minimum_clearance_m,
                   tracking_margin_m, maximum_agl_m):
    """Conservative dense swept-envelope check shared by the active planner.

    The caller supplies a densified path; the tracking margin remains necessary
    because finite samples are not a mathematical continuous-clearance proof.
    """
    import numpy as np
    path=np.asarray(path,float)
    samples=np.vstack([path+np.array([array_radius_m*np.cos(a),array_radius_m*np.sin(a),-array_radius_m])
                       for a in np.linspace(0,2*np.pi,9)[:-1]])
    clearance=float(np.min(samples[:,2]-ground(samples[:,[1,0]])))
    max_agl=float(np.max(path[:,2]-ground(path[:,[1,0]])))
    return dict(validated=bool(clearance>=minimum_clearance_m+tracking_margin_m and max_agl<=maximum_agl_m),
                minimum_envelope_clearance_m=clearance,maximum_agl_m=max_agl,
                tracking_margin_m=tracking_margin_m)

from dataclasses import dataclass, field
from math import atan2, degrees
from typing import Any

import numpy as np
from numpy.typing import NDArray
from scipy.interpolate import RegularGridInterpolator

from .models import TerrainModel, TrajectoryCommand


FloatArray = NDArray[np.float64]


def bilinear_ground_upper(ground,lower_xy,upper_xy):
    """Exact DEM-cell corner bound for a bilinear interpolator rectangle."""
    if not isinstance(ground,RegularGridInterpolator):
        raise ValueError('Cell certification requires the actual bilinear DEM')
    if ground.method!='linear':raise ValueError('Unsupported terrain interpolation for cell bounds')
    y,x=ground.grid;lo=np.asarray(lower_xy);hi=np.asarray(upper_xy)
    if lo[0]<x[0] or hi[0]>x[-1] or lo[1]<y[0] or hi[1]>y[-1]:raise ValueError('Terrain envelope outside DEM')
    ix0=max(0,np.searchsorted(x,lo[0],side='right')-1);ix1=min(len(x)-1,np.searchsorted(x,hi[0],side='left'))
    iy0=max(0,np.searchsorted(y,lo[1],side='right')-1);iy1=min(len(y)-1,np.searchsorted(y,hi[1],side='left'))
    return float(ground.values[iy0:iy1+1,ix0:ix1+1].max())


def certify_cells(path,ground,radius,minimum,tracking,max_agl):
    path=np.asarray(path,float);margin=radius+tracking;clear=[]
    for a,b in zip(path[:-1],path[1:]):
        top=bilinear_ground_upper(ground,np.minimum(a[:2],b[:2])-margin,np.maximum(a[:2],b[:2])+margin)
        clear.append(min(a[2],b[2])-radius-top)
    nominal_max=float(np.max(path[:,2]-ground(path[:,[1,0]])))
    low=float(min(clear))
    return dict(validated=low>=minimum+tracking and nominal_max<=max_agl,
        minimum_envelope_clearance_m=low,maximum_agl_m=nominal_max,
        tracking_margin_m=tracking,cell_upper_bound=True,
        scope='bilinear DEM segment swept rectangle, not real obstacle/DEM-error certification')


@dataclass(frozen=True)
class TerrainSafetyLimits:
    survey_altitude_agl_m: float = 30.0
    minimum_clearance_agl_m: float = 25.0
    maximum_clearance_agl_m: float = 80.0
    geofence_inset_m: float = 5.0
    max_horizontal_speed_mps: float = 3.0
    max_vertical_speed_mps: float = 2.0
    max_acceleration_mps2: float = 2.0
    max_climb_angle_deg: float = 35.0
    minimum_command_speed_mps: float = 0.2


@dataclass(frozen=True)
class SafetyEvent:
    event_type: str
    segment_index: int
    detail: str
    value: float | None = None


@dataclass(frozen=True)
class TerrainSafetyResult:
    accepted: bool
    raw_waypoints_enu_m: FloatArray
    safe_command: TrajectoryCommand
    events: tuple[SafetyEvent, ...] = ()
    modified_segment_count: int = 0
    raw_segment_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def modification_fraction(self) -> float:
        if self.raw_segment_count <= 0:
            return 0.0
        return float(self.modified_segment_count / self.raw_segment_count)


class TerrainSafetyAdapter:
    """Convert raw planner XY waypoints into one common terrain-following command.

    The adapter never changes the horizontal survey target to seek information.
    It only densifies a segment, assigns the common AGL altitude, lowers the
    global command speed when required, or rejects an infeasible command.
    """

    def __init__(self, terrain: TerrainModel, limits: TerrainSafetyLimits):
        self.terrain = terrain
        self.limits = limits
        self.sample_spacing_m = min(1.0, self._terrain_resolution_m() / 2.0)

    def _terrain_resolution_m(self) -> float:
        resolutions: list[float] = []
        for axis in (self.terrain.x_m, self.terrain.y_m):
            difference = np.diff(np.asarray(axis, dtype=float))
            positive = difference[np.isfinite(difference) & (difference > 0.0)]
            if positive.size:
                resolutions.append(float(np.min(positive)))
        return min(resolutions) if resolutions else 2.0

    def _safe_bounds(self) -> tuple[float, float, float, float]:
        x_min, x_max, y_min, y_max, _, _ = self.terrain.bounds
        inset = self.limits.geofence_inset_m
        bounds = (x_min + inset, x_max - inset, y_min + inset, y_max - inset)
        if bounds[0] >= bounds[1] or bounds[2] >= bounds[3]:
            raise ValueError("geofence inset removes the entire terrain domain")
        return bounds

    def _inside(self, points_xy: FloatArray) -> NDArray[np.bool_]:
        x_min, x_max, y_min, y_max = self._safe_bounds()
        return (
            (points_xy[:, 0] >= x_min)
            & (points_xy[:, 0] <= x_max)
            & (points_xy[:, 1] >= y_min)
            & (points_xy[:, 1] <= y_max)
        )

    def _densify(self, points_xy: FloatArray) -> tuple[FloatArray, NDArray[np.int64]]:
        dense: list[np.ndarray] = []
        owners: list[int] = []
        for segment_index, (start, end) in enumerate(zip(points_xy[:-1], points_xy[1:])):
            length = float(np.linalg.norm(end - start))
            count = max(1, int(np.ceil(length / self.sample_spacing_m)))
            samples = np.linspace(start, end, count + 1, endpoint=True)
            if dense:
                samples = samples[1:]
            dense.extend(samples)
            owners.extend([segment_index] * len(samples))
        if not dense and len(points_xy):
            dense.append(points_xy[0])
            owners.append(0)
        return np.asarray(dense, dtype=float), np.asarray(owners, dtype=np.int64)

    def apply(self, raw_waypoints_enu_m: FloatArray, requested_speed_mps: float) -> TerrainSafetyResult:
        raw = np.asarray(raw_waypoints_enu_m, dtype=float)
        if raw.size == 0:
            raw = np.empty((0, 3), dtype=float)
        if raw.ndim != 2 or raw.shape[1] != 3:
            raise ValueError("raw waypoints must have shape [N, 3]")
        raw_segments = max(0, len(raw) - 1)
        empty_command = TrajectoryCommand(np.empty((0, 3), dtype=float), speed_mps=0.0)
        if not len(raw):
            return TerrainSafetyResult(True, raw, empty_command, raw_segment_count=0)
        if not np.all(np.isfinite(raw)):
            event = SafetyEvent("invalid_waypoint", -1, "raw command contains non-finite values")
            return TerrainSafetyResult(False, raw, empty_command, (event,), raw_segment_count=raw_segments)

        dense_xy, owners = self._densify(raw[:, :2])
        inside = self._inside(dense_xy)
        if not np.all(inside):
            first = int(np.flatnonzero(~inside)[0])
            segment = int(owners[first]) if len(owners) else -1
            event = SafetyEvent("geofence_rejection", segment, "segment leaves the common inset geofence")
            return TerrainSafetyResult(False, raw, empty_command, (event,), raw_segment_count=raw_segments)

        terrain_z = np.asarray(
            [self.terrain.height_at(float(x), float(y)) for x, y in dense_xy],
            dtype=float,
        )
        required_z = terrain_z + self.limits.survey_altitude_agl_m
        command_z = required_z.copy()
        horizontal_step = np.linalg.norm(np.diff(dense_xy, axis=0), axis=1)
        max_slope = float(np.tan(np.radians(self.limits.max_climb_angle_deg)))
        # Construct the minimal slope-limited upper envelope of the target AGL
        # surface.  The UAV starts climbing before a ridge and descends after
        # it without changing the planner's horizontal path.
        for index in range(1, len(command_z)):
            command_z[index] = max(
                command_z[index],
                command_z[index - 1] - max_slope * horizontal_step[index - 1],
            )
        for index in range(len(command_z) - 2, -1, -1):
            command_z[index] = max(
                command_z[index],
                command_z[index + 1] - max_slope * horizontal_step[index],
            )
        safe_points = np.column_stack((dense_xy, command_z))
        clearance = command_z - terrain_z
        if np.any(clearance < self.limits.minimum_clearance_agl_m):
            first = int(np.flatnonzero(clearance < self.limits.minimum_clearance_agl_m)[0])
            segment = int(owners[first]) if len(owners) else -1
            event = SafetyEvent(
                "clearance_rejection",
                segment,
                "preflight terrain clearance is below the hard minimum",
                float(clearance[first]),
            )
            return TerrainSafetyResult(False, raw, empty_command, (event,), raw_segment_count=raw_segments)

        if np.any(clearance > self.limits.maximum_clearance_agl_m):
            first = int(np.flatnonzero(clearance > self.limits.maximum_clearance_agl_m)[0])
            segment = int(owners[first]) if len(owners) else -1
            event = SafetyEvent(
                "maximum_clearance_rejection",
                segment,
                "slope-limited terrain following exceeds the frozen maximum clearance",
                float(clearance[first]),
            )
            return TerrainSafetyResult(False, raw, empty_command, (event,), raw_segment_count=raw_segments)

        horizontal = np.linalg.norm(np.diff(safe_points[:, :2], axis=0), axis=1)
        vertical = np.abs(np.diff(safe_points[:, 2], axis=0))
        slopes = np.divide(vertical, horizontal, out=np.zeros_like(vertical), where=horizontal > 1e-9)
        if np.any(slopes > max_slope + 1e-8):
            first = int(np.flatnonzero(slopes > max_slope)[0])
            segment = int(owners[min(first + 1, len(owners) - 1)]) if len(owners) else -1
            event = SafetyEvent(
                "climb_angle_rejection",
                segment,
                "terrain-following segment exceeds the frozen climb-angle limit",
                degrees(atan2(float(vertical[first]), float(horizontal[first]))),
            )
            return TerrainSafetyResult(False, raw, empty_command, (event,), raw_segment_count=raw_segments)

        requested = min(float(requested_speed_mps), self.limits.max_horizontal_speed_mps)
        speed_caps = np.divide(
            self.limits.max_vertical_speed_mps,
            slopes,
            out=np.full_like(slopes, np.inf),
            where=slopes > 1e-12,
        )
        safe_speed = min(requested, float(np.min(speed_caps)) if speed_caps.size else requested)
        events: list[SafetyEvent] = []
        modified_segments: set[int] = set()
        raised = np.flatnonzero(command_z > required_z + 1e-6)
        if raised.size:
            modified_segments.update(
                int(owners[min(index, len(owners) - 1)]) for index in raised
            )
            events.append(
                SafetyEvent(
                    "altitude_smoothed",
                    min(modified_segments),
                    "command altitude raised to satisfy the common climb-angle limit",
                    float(np.max(command_z - required_z)),
                )
            )
        if safe_speed < requested - 1e-9:
            affected = np.flatnonzero(speed_caps < requested - 1e-9)
            modified_segments.update(int(owners[min(index + 1, len(owners) - 1)]) for index in affected)
            events.append(
                SafetyEvent(
                    "speed_limited",
                    min(modified_segments) if modified_segments else -1,
                    "horizontal speed lowered to satisfy vertical-speed limit",
                    safe_speed,
                )
            )
        if safe_speed < self.limits.minimum_command_speed_mps:
            events.append(
                SafetyEvent(
                    "kinematic_rejection",
                    min(modified_segments) if modified_segments else -1,
                    "required command speed is below the frozen executable minimum",
                    safe_speed,
                )
            )
            return TerrainSafetyResult(False, raw, empty_command, tuple(events), raw_segment_count=raw_segments)

        return TerrainSafetyResult(
            accepted=True,
            raw_waypoints_enu_m=raw,
            safe_command=TrajectoryCommand(safe_points, speed_mps=safe_speed),
            events=tuple(events),
            modified_segment_count=len(modified_segments),
            raw_segment_count=raw_segments,
            metadata={
                "sample_spacing_m": self.sample_spacing_m,
                "minimum_clearance_agl_m": float(np.min(clearance)),
                "maximum_vertical_slope": float(np.max(slopes)) if slopes.size else 0.0,
            },
        )
