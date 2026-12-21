"""Differentiable static terrain maps used by the terrain AIPP tutorial."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence, Tuple

import numpy as np
import tensorflow as tf
from gpflow.config import default_float


@dataclass(frozen=True)
class GaussianTerrainMap:
    """A smooth 2.5-D DEM made from randomly placed Gaussian landforms.

    The terrain is deterministic for a given seed and differentiable with
    respect to x and y, allowing it to be used inside the SGP optimizer.
    Coordinates and elevations use the same simulation-length unit.
    """

    bounds: Tuple[float, float, float, float]
    centers: np.ndarray
    amplitudes: np.ndarray
    widths: np.ndarray
    base_height: float
    scale: float = 1.0
    offset: float = 0.0
    seed: int = 0

    @classmethod
    def random(
        cls,
        bounds: Sequence[float],
        seed: int,
        num_hills: int = 7,
        min_height: float = 0.0,
        max_height: float = 4.0,
    ) -> "GaussianTerrainMap":
        """Generate a reproducible mountain/valley terrain over ``bounds``."""
        xmin, xmax, ymin, ymax = map(float, bounds)
        rng = np.random.default_rng(seed)
        span_x = xmax - xmin
        span_y = ymax - ymin

        centers = np.column_stack((
            rng.uniform(xmin + 0.08 * span_x, xmax - 0.08 * span_x, num_hills),
            rng.uniform(ymin + 0.08 * span_y, ymax - 0.08 * span_y, num_hills),
        ))
        amplitudes = rng.uniform(0.45, 1.0, num_hills)
        # Add occasional shallow valleys while keeping the terrain non-negative.
        if num_hills >= 5:
            valley_ids = rng.choice(num_hills, size=max(1, num_hills // 4), replace=False)
            amplitudes[valley_ids] *= -0.35
        widths = np.column_stack((
            rng.uniform(0.10 * span_x, 0.28 * span_x, num_hills),
            rng.uniform(0.10 * span_y, 0.28 * span_y, num_hills),
        ))

        provisional = cls(
            bounds=(xmin, xmax, ymin, ymax),
            centers=centers.astype(np.float64),
            amplitudes=amplitudes.astype(np.float64),
            widths=widths.astype(np.float64),
            base_height=0.0,
            seed=seed,
        )
        gx, gy = np.meshgrid(
            np.linspace(xmin, xmax, 160),
            np.linspace(ymin, ymax, 160),
            indexing="ij",
        )
        raw = provisional.height_numpy(gx, gy)
        raw_min = float(raw.min())
        raw_range = max(float(raw.max() - raw_min), 1e-9)
        scale = (max_height - min_height) / raw_range
        offset = min_height - raw_min * scale
        return cls(
            bounds=(xmin, xmax, ymin, ymax),
            centers=centers.astype(np.float64),
            amplitudes=amplitudes.astype(np.float64),
            widths=widths.astype(np.float64),
            base_height=0.0,
            scale=float(scale),
            offset=float(offset),
            seed=seed,
        )

    def _raw_tf(self, x: tf.Tensor, y: tf.Tensor) -> tf.Tensor:
        dtype = default_float()
        x = tf.cast(x, dtype)
        y = tf.cast(y, dtype)
        centers = tf.constant(self.centers, dtype=dtype)
        widths = tf.constant(self.widths, dtype=dtype)
        amplitudes = tf.constant(self.amplitudes, dtype=dtype)
        dx = (tf.expand_dims(x, -1) - centers[:, 0]) / widths[:, 0]
        dy = (tf.expand_dims(y, -1) - centers[:, 1]) / widths[:, 1]
        hills = tf.exp(-0.5 * (tf.square(dx) + tf.square(dy))) * amplitudes
        return tf.cast(self.base_height, dtype) + tf.reduce_sum(hills, axis=-1)

    def height_tf(self, x: tf.Tensor, y: tf.Tensor) -> tf.Tensor:
        """Return differentiable terrain elevation at TensorFlow coordinates."""
        dtype = default_float()
        return (tf.cast(self.offset, dtype)
                + tf.cast(self.scale, dtype) * self._raw_tf(x, y))

    def height_numpy(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Return terrain elevation for NumPy arrays."""
        x_arr = np.asarray(x, dtype=np.float64)
        y_arr = np.asarray(y, dtype=np.float64)
        dx = (x_arr[..., None] - self.centers[:, 0]) / self.widths[:, 0]
        dy = (y_arr[..., None] - self.centers[:, 1]) / self.widths[:, 1]
        raw = self.base_height + np.sum(
            np.exp(-0.5 * (dx * dx + dy * dy)) * self.amplitudes,
            axis=-1,
        )
        return self.offset + self.scale * raw

    def grid(self, resolution: int = 100):
        """Return x, y and elevation grids for plotting."""
        xmin, xmax, ymin, ymax = self.bounds
        x = np.linspace(xmin, xmax, resolution)
        y = np.linspace(ymin, ymax, resolution)
        xx, yy = np.meshgrid(x, y, indexing="ij")
        return xx, yy, self.height_numpy(xx, yy)


@dataclass(frozen=True)
class RasterTerrainMap:
    """Differentiable bilinear 2.5-D DEM in a local ENU frame.

    GeoTIFF row zero is interpreted as north.  The class intentionally uses a
    local metric frame; geographic rasters must be projected before loading.
    """

    bounds: Tuple[float, float, float, float]
    elevations_m: np.ndarray
    nodata_value: Optional[float] = None

    def __post_init__(self) -> None:
        values = np.asarray(self.elevations_m, dtype=np.float64)
        if values.ndim != 2 or min(values.shape) < 2:
            raise ValueError("DEM elevations must be a two-dimensional grid of at least 2x2")
        if not np.all(np.isfinite(values)):
            raise ValueError("DEM contains missing/non-finite cells; fill or mask them before planning")
        xmin, xmax, ymin, ymax = map(float, self.bounds)
        if not xmin < xmax or not ymin < ymax:
            raise ValueError("invalid DEM bounds")
        values = values.copy()
        values.setflags(write=False)
        object.__setattr__(self, "bounds", (xmin, xmax, ymin, ymax))
        object.__setattr__(self, "elevations_m", values)

    @classmethod
    def from_geotiff(
        cls,
        path: str | Path,
        bounds: Optional[Sequence[float]] = None,
        band: int = 0,
        nodata_value: Optional[float] = None,
    ) -> "RasterTerrainMap":
        import tifffile

        with tifffile.TiffFile(path) as tif:
            page = tif.pages[0]
            raster = np.asarray(page.asarray())
            if raster.ndim == 3:
                raster = raster[int(band)]
            if bounds is None:
                scale_tag = page.tags.get(33550)
                tie_tag = page.tags.get(33922)
                if scale_tag is None or tie_tag is None:
                    raise ValueError("GeoTIFF lacks local model scale/tiepoint tags; pass explicit bounds")
                dx, dy = map(float, scale_tag.value[:2])
                i0, j0, _, x0, y0, _ = map(float, tie_tag.value[:6])
                xmin = x0 - i0 * dx
                ymax = y0 + j0 * dy
                xmax = xmin + dx * (raster.shape[1] - 1)
                ymin = ymax - dy * (raster.shape[0] - 1)
                bounds = (xmin, xmax, ymin, ymax)
        values = np.asarray(raster, dtype=np.float64)
        if nodata_value is not None and np.any(values == nodata_value):
            values = values.copy()
            values[values == nodata_value] = np.nan
        return cls(tuple(map(float, bounds)), values, nodata_value)

    def _fractional_indices_numpy(self, x: np.ndarray, y: np.ndarray):
        xmin, xmax, ymin, ymax = self.bounds
        rows, columns = self.elevations_m.shape
        u = (np.asarray(x, dtype=np.float64) - xmin) * (columns - 1) / (xmax - xmin)
        v = (ymax - np.asarray(y, dtype=np.float64)) * (rows - 1) / (ymax - ymin)
        return np.clip(u, 0.0, columns - 1.0), np.clip(v, 0.0, rows - 1.0)

    def height_numpy(self, x: np.ndarray, y: np.ndarray) -> np.ndarray:
        u, v = self._fractional_indices_numpy(x, y)
        x0 = np.floor(u).astype(int)
        y0 = np.floor(v).astype(int)
        x1 = np.minimum(x0 + 1, self.elevations_m.shape[1] - 1)
        y1 = np.minimum(y0 + 1, self.elevations_m.shape[0] - 1)
        wx, wy = u - x0, v - y0
        top = self.elevations_m[y0, x0] * (1.0 - wx) + self.elevations_m[y0, x1] * wx
        bottom = self.elevations_m[y1, x0] * (1.0 - wx) + self.elevations_m[y1, x1] * wx
        return top * (1.0 - wy) + bottom * wy

    def height_tf(self, x: tf.Tensor, y: tf.Tensor) -> tf.Tensor:
        dtype = default_float()
        x = tf.cast(x, dtype)
        y = tf.cast(y, dtype)
        xmin, xmax, ymin, ymax = self.bounds
        rows, columns = self.elevations_m.shape
        u = tf.clip_by_value((x - xmin) * (columns - 1) / (xmax - xmin), 0.0, columns - 1.0)
        v = tf.clip_by_value((ymax - y) * (rows - 1) / (ymax - ymin), 0.0, rows - 1.0)
        x0 = tf.cast(tf.floor(u), tf.int32)
        y0 = tf.cast(tf.floor(v), tf.int32)
        x1 = tf.minimum(x0 + 1, columns - 1)
        y1 = tf.minimum(y0 + 1, rows - 1)
        values = tf.constant(self.elevations_m, dtype=dtype)

        def gather(row, column):
            return tf.gather_nd(values, tf.stack((row, column), axis=-1))

        wx = u - tf.cast(x0, dtype)
        wy = v - tf.cast(y0, dtype)
        top = gather(y0, x0) * (1.0 - wx) + gather(y0, x1) * wx
        bottom = gather(y1, x0) * (1.0 - wx) + gather(y1, x1) * wx
        return top * (1.0 - wy) + bottom * wy

    def grid(self, resolution: Optional[int] = None):
        rows, columns = self.elevations_m.shape
        count_x = columns if resolution is None else int(resolution)
        count_y = rows if resolution is None else int(resolution)
        xmin, xmax, ymin, ymax = self.bounds
        x = np.linspace(xmin, xmax, count_x)
        y = np.linspace(ymin, ymax, count_y)
        xx, yy = np.meshgrid(x, y, indexing="ij")
        return xx, yy, self.height_numpy(xx, yy)
