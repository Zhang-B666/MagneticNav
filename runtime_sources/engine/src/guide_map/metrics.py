from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.interpolate import RegularGridInterpolator


@dataclass(frozen=True)
class MapErrorMetrics:
    """Comparable error statistics for an estimated magnetic grid."""

    rmse_nt: float
    truth_min_nt: float
    truth_max_nt: float
    truth_range_nt: float
    normalized_rmse_01: float
    clipped_estimate_count: int
    valid_count: int
    reference_count: int
    coverage_fraction: float

    @property
    def available(self) -> bool:
        return bool(
            self.valid_count > 0
            and np.isfinite(self.rmse_nt)
            and np.isfinite(self.normalized_rmse_01)
        )


def interpolate_reference_grid(
    reference_x_m: np.ndarray,
    reference_y_m: np.ndarray,
    reference_values: np.ndarray,
    target_x_m: np.ndarray,
    target_y_m: np.ndarray,
) -> np.ndarray:
    """Interpolate a regular reference grid onto a target grid in ENU XY."""

    reference_x = np.asarray(reference_x_m, dtype=float)
    reference_y = np.asarray(reference_y_m, dtype=float)
    values = np.asarray(reference_values, dtype=float)
    target_x = np.asarray(target_x_m, dtype=float)
    target_y = np.asarray(target_y_m, dtype=float)
    if values.shape != (reference_y.size, reference_x.size):
        raise ValueError("reference grid shape does not match its coordinate axes")
    if (
        np.array_equal(reference_x, target_x)
        and np.array_equal(reference_y, target_y)
    ):
        return values.copy()
    interpolator = RegularGridInterpolator(
        (reference_y, reference_x),
        values,
        method="linear",
        bounds_error=False,
        fill_value=np.nan,
    )
    xx, yy = np.meshgrid(target_x, target_y)
    points_yx = np.column_stack([yy.ravel(), xx.ravel()])
    return interpolator(points_yx).reshape(yy.shape)


def standardized_map_rmse(
    reference_x_m: np.ndarray,
    reference_y_m: np.ndarray,
    reference_values_nt: np.ndarray,
    estimate_x_m: np.ndarray,
    estimate_y_m: np.ndarray,
    estimate_values_nt: np.ndarray,
    estimate_valid_mask: np.ndarray | None = None,
) -> MapErrorMetrics:
    """Return physical RMSE and a Ground-Truth-scaled RMSE in ``[0, 1]``.

    Both grids use the *same* min/max transform defined only by the finite
    Ground Truth grid.  The estimated normalized values are clipped to
    ``[0, 1]`` before the error is calculated, which guarantees the requested
    normalized RMSE range.  The physical nT RMSE and clipping count remain
    available for audit so saturation outside the Ground Truth range is not
    hidden.  Error cells must be finite and marked valid by the map provider;
    coverage is reported separately so a tiny valid patch cannot look
    deceptively accurate.
    """

    reference_on_estimate = interpolate_reference_grid(
        reference_x_m,
        reference_y_m,
        reference_values_nt,
        estimate_x_m,
        estimate_y_m,
    )
    estimate = np.asarray(estimate_values_nt, dtype=float)
    if estimate.shape != reference_on_estimate.shape:
        raise ValueError("estimate grid shape does not match its coordinate axes")
    reference_finite = np.isfinite(reference_on_estimate)
    reference_count = int(np.count_nonzero(reference_finite))
    if estimate_valid_mask is None:
        valid = reference_finite & np.isfinite(estimate)
    else:
        mask = np.asarray(estimate_valid_mask, dtype=bool)
        if mask.shape != estimate.shape:
            raise ValueError("estimate valid mask shape does not match estimate grid")
        valid = reference_finite & mask & np.isfinite(estimate)
    valid_count = int(np.count_nonzero(valid))
    coverage = float(valid_count / reference_count) if reference_count else 0.0

    truth_min = (
        float(np.min(reference_on_estimate[reference_finite]))
        if reference_count
        else float("nan")
    )
    truth_max = (
        float(np.max(reference_on_estimate[reference_finite]))
        if reference_count
        else float("nan")
    )
    truth_range = truth_max - truth_min
    if not valid_count:
        return MapErrorMetrics(
            rmse_nt=float("nan"),
            truth_min_nt=truth_min,
            truth_max_nt=truth_max,
            truth_range_nt=truth_range,
            normalized_rmse_01=float("nan"),
            clipped_estimate_count=0,
            valid_count=0,
            reference_count=reference_count,
            coverage_fraction=coverage,
        )

    error = estimate[valid] - reference_on_estimate[valid]
    rmse = float(np.sqrt(np.mean(np.square(error))))
    if truth_range > np.finfo(float).eps:
        truth_01 = (reference_on_estimate[valid] - truth_min) / truth_range
        estimate_unclipped_01 = (estimate[valid] - truth_min) / truth_range
        clipped_count = int(
            np.count_nonzero(
                (estimate_unclipped_01 < 0.0) | (estimate_unclipped_01 > 1.0)
            )
        )
        estimate_01 = np.clip(estimate_unclipped_01, 0.0, 1.0)
        normalized_rmse = float(
            np.sqrt(np.mean(np.square(estimate_01 - truth_01)))
        )
        normalized_rmse = float(np.clip(normalized_rmse, 0.0, 1.0))
    else:
        clipped_count = 0
        normalized_rmse = float("nan")
    return MapErrorMetrics(
        rmse_nt=rmse,
        truth_min_nt=truth_min,
        truth_max_nt=truth_max,
        truth_range_nt=truth_range,
        normalized_rmse_01=normalized_rmse,
        clipped_estimate_count=clipped_count,
        valid_count=valid_count,
        reference_count=reference_count,
        coverage_fraction=coverage,
    )
