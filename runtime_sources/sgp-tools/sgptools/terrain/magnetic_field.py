"""Synthetic aeromagnetic forward model for terrain-following UAV surveys.

The model represents compact subsurface bodies by magnetic dipoles and reports
the projection of their vector anomaly onto the regional geomagnetic field.
Coordinates used by SGP-Tools are converted to metres before evaluating the
inverse-cube dipole field, so changing flight altitude has a physical effect.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence, Tuple

import numpy as np

from .terrain_map import GaussianTerrainMap


@dataclass(frozen=True)
class MagneticDipoleSource:
    """A compact magnetic source in a local Cartesian metre coordinate frame."""

    position_m: np.ndarray
    moment_nt_m3: np.ndarray


@dataclass
class MagneticAnomalyField:
    """Three-dimensional total-field magnetic anomaly in nanoTesla."""

    sources: Sequence[MagneticDipoleSource]
    earth_field_unit: np.ndarray
    bounds: Tuple[float, float, float, float]
    meters_per_unit: float
    regional_offset_nt: float = 0.0
    regional_gradient_nt_per_m: Tuple[float, float] = (0.0, 0.0)
    seed: int = 0

    @classmethod
    def random(
        cls,
        bounds: Tuple[float, float, float, float],
        terrain: GaussianTerrainMap,
        seed: int,
        meters_per_unit: float = 30.0,
        num_sources: int = 9,
        inclination_deg: float = 58.0,
        declination_deg: float = 6.0,
    ) -> "MagneticAnomalyField":
        """Generate reproducible buried dipoles without using future observations."""
        rng = np.random.default_rng(seed)
        xmin, xmax, ymin, ymax = bounds
        inclination = np.deg2rad(inclination_deg)
        declination = np.deg2rad(declination_deg)
        earth = np.array([
            np.cos(inclination) * np.cos(declination),
            np.cos(inclination) * np.sin(declination),
            np.sin(inclination),
        ])
        sources = []
        for _ in range(num_sources):
            x = rng.uniform(xmin + 0.08 * (xmax - xmin), xmax - 0.08 * (xmax - xmin))
            y = rng.uniform(ymin + 0.08 * (ymax - ymin), ymax - 0.08 * (ymax - ymin))
            ground_m = float(terrain.height_numpy(x, y)) * meters_per_unit
            depth_m = rng.uniform(35.0, 125.0)

            # Most induced magnetization follows the regional field; a smaller
            # remanent component makes the maps non-trivial and non-symmetric.
            remanent = rng.normal(size=3)
            remanent /= max(np.linalg.norm(remanent), 1e-12)
            direction = 0.78 * earth + 0.22 * remanent
            direction /= max(np.linalg.norm(direction), 1e-12)
            polarity = rng.choice([-1.0, 1.0], p=[0.25, 0.75])
            strength = polarity * rng.uniform(2.5e7, 1.25e8)
            sources.append(MagneticDipoleSource(
                position_m=np.array([x * meters_per_unit, y * meters_per_unit,
                                     ground_m - depth_m], dtype=np.float64),
                moment_nt_m3=direction * strength,
            ))
        return cls(
            sources=sources,
            earth_field_unit=earth,
            bounds=bounds,
            meters_per_unit=float(meters_per_unit),
            regional_offset_nt=float(rng.normal(0.0, 6.0)),
            regional_gradient_nt_per_m=(
                float(rng.normal(0.0, 0.055)),
                float(rng.normal(0.0, 0.055)),
            ),
            seed=int(seed),
        )

    def evaluate_world(self, xyz_units: np.ndarray) -> np.ndarray:
        """Evaluate total-field anomaly at absolute ``(x, y, z)`` positions."""
        points = np.asarray(xyz_units, dtype=np.float64).reshape(-1, 3)
        points_m = points * self.meters_per_unit
        vector_field = np.zeros_like(points_m)
        for source in self.sources:
            displacement = points_m - source.position_m[None, :]
            radius2 = np.sum(displacement * displacement, axis=1)
            radius2 = np.maximum(radius2, 1.0)
            radius = np.sqrt(radius2)
            dot = displacement @ source.moment_nt_m3
            vector_field += (
                3.0 * displacement * dot[:, None] / radius[:, None] ** 5
                - source.moment_nt_m3[None, :] / radius[:, None] ** 3
            )
        x_center = 0.5 * (self.bounds[0] + self.bounds[1]) * self.meters_per_unit
        y_center = 0.5 * (self.bounds[2] + self.bounds[3]) * self.meters_per_unit
        regional = (
            self.regional_offset_nt
            + self.regional_gradient_nt_per_m[0] * (points_m[:, 0] - x_center)
            + self.regional_gradient_nt_per_m[1] * (points_m[:, 1] - y_center)
        )
        anomaly = vector_field @ self.earth_field_unit + regional
        return anomaly.reshape(-1, 1)

    def sample_world(
        self,
        xyz_units: np.ndarray,
        noise_std_nt: float,
        rng: np.random.Generator,
    ) -> np.ndarray:
        values = self.evaluate_world(xyz_units)
        if noise_std_nt > 0.0:
            values = values + rng.normal(0.0, noise_std_nt, size=values.shape)
        return values

    def reference_surface(
        self,
        terrain: GaussianTerrainMap,
        grid_size: int,
        reference_agl: float,
    ) -> tuple[np.ndarray, np.ndarray, tuple[np.ndarray, np.ndarray]]:
        """Return XYZ query points and true anomaly on a draped reference surface."""
        x = np.linspace(self.bounds[0], self.bounds[1], grid_size)
        y = np.linspace(self.bounds[2], self.bounds[3], grid_size)
        xx, yy = np.meshgrid(x, y, indexing="ij")
        zz = terrain.height_numpy(xx, yy) + float(reference_agl)
        xyz = np.column_stack((xx.ravel(), yy.ravel(), zz.ravel()))
        return xyz, self.evaluate_world(xyz), (xx, yy)

