"""Fast fixed-budget probabilistic mapping for online aeromagnetic surveys.

The production implementation is a Gaussian variational posterior in a
whitened inducing-feature space.  For a Gaussian likelihood its natural
parameters admit an exact sequential sufficient-statistic update, so every
delivered batch changes both posterior mean and covariance without running a
large gradient loop.  Kernel and inducing-basis adaptation belongs to the
validated shadow-model path.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import perf_counter
from typing import Dict, Literal, Mapping

import numpy as np


KernelName = Literal["rbf", "matern32", "matern52", "multiscale"]
CenterRule = Literal["farthest", "uniform"]


@dataclass(frozen=True)
class SparseMapperSpec:
    """Algorithm choices varied by the controlled experiment runner."""

    kernel: KernelName = "multiscale"
    center_rule: CenterRule = "farthest"
    linear_mean: bool = True
    lengthscale_xy: float = 0.62
    lengthscale_z: float = 0.90
    kernel_variance: float = 1.0


def _scaled_distance2(X: np.ndarray, Z: np.ndarray, lengthscales: np.ndarray) -> np.ndarray:
    delta = X[:, None, :] - Z[None, :, :]
    return np.sum((delta / lengthscales[None, None, :]) ** 2, axis=2)


def _kernel_matrix(
    X: np.ndarray,
    Z: np.ndarray,
    spec: SparseMapperSpec,
) -> np.ndarray:
    lengthscales = np.array(
        [spec.lengthscale_xy, spec.lengthscale_xy, spec.lengthscale_z],
        dtype=np.float64,
    )
    r2 = _scaled_distance2(X, Z, lengthscales)
    if spec.kernel == "rbf":
        return spec.kernel_variance * np.exp(-0.5 * r2)
    if spec.kernel == "matern32":
        radius = np.sqrt(np.maximum(r2, 0.0))
        root3 = np.sqrt(3.0) * radius
        return spec.kernel_variance * (1.0 + root3) * np.exp(-root3)
    if spec.kernel == "matern52":
        radius = np.sqrt(np.maximum(r2, 0.0))
        root5 = np.sqrt(5.0) * radius
        return spec.kernel_variance * (1.0 + root5 + 5.0 * r2 / 3.0) * np.exp(-root5)
    if spec.kernel == "multiscale":
        # Two map-relative scales: the base scale resolves local anomalies and
        # the 4x scale propagates regional structure.  Weights sum to one so
        # ``kernel_variance`` remains the marginal prior variance.
        return spec.kernel_variance * (
            0.60 * np.exp(-0.5 * r2)
            + 0.40 * np.exp(-0.5 * r2 / (4.0 ** 2))
        )
    raise ValueError(f"Unsupported sparse mapper kernel: {spec.kernel}")


def _select_centers(X: np.ndarray, count: int, rule: CenterRule) -> np.ndarray:
    X = np.asarray(X, dtype=np.float64)
    count = min(max(int(count), 1), len(X))
    if rule == "uniform":
        indices = np.linspace(0, len(X) - 1, count, dtype=int)
        return X[indices].copy()

    # Deterministic maximin selection is a cheap proxy for pivoted Cholesky on
    # low-dimensional spatial inputs and prevents nearly coincident centers.
    center = np.mean(X, axis=0)
    first = int(np.argmin(np.sum((X - center) ** 2, axis=1)))
    chosen = [first]
    nearest2 = np.sum((X - X[first]) ** 2, axis=1)
    for _ in range(1, count):
        idx = int(np.argmax(nearest2))
        chosen.append(idx)
        nearest2 = np.minimum(nearest2, np.sum((X - X[idx]) ** 2, axis=1))
    return X[np.asarray(chosen)].copy()


class OnlineVariationalSparseGP:
    """Causal sparse GP with fixed memory and closed-form q(u) updates."""

    def __init__(
        self,
        domain: np.ndarray,
        num_inducing: int,
        noise_variance: float,
        spec: SparseMapperSpec,
    ):
        self.spec = spec
        self.noise_variance = float(max(noise_variance, 1e-8))
        self.centers = _select_centers(domain, num_inducing, spec.center_rule)
        Kzz = _kernel_matrix(self.centers, self.centers, spec)
        jitter = 1e-7
        for _ in range(7):
            try:
                self._Lzz = np.linalg.cholesky(
                    Kzz + jitter * np.eye(len(self.centers), dtype=np.float64)
                )
                break
            except np.linalg.LinAlgError:
                jitter *= 10.0
        else:
            raise np.linalg.LinAlgError("Unable to stabilize sparse GP centers")

        self._feature_count = len(self.centers) + (4 if spec.linear_mean else 0)
        self._precision = np.eye(self._feature_count, dtype=np.float64)
        self._natural_mean = np.zeros((self._feature_count, 1), dtype=np.float64)
        self._weights = np.zeros((self._feature_count, 1), dtype=np.float64)
        self._chol_precision = np.eye(self._feature_count, dtype=np.float64)
        self.num_updates = 0
        self.num_observations = 0
        self.total_update_time = 0.0

    @property
    def feature_count(self) -> int:
        return self._feature_count

    def features(self, X: np.ndarray) -> np.ndarray:
        X = np.asarray(X, dtype=np.float64).reshape(-1, 3)
        Kxz = _kernel_matrix(X, self.centers, self.spec)
        nystrom = np.linalg.solve(self._Lzz, Kxz.T).T
        if not self.spec.linear_mean:
            return nystrom
        # A weakly regularized affine regional component is represented as an
        # additive linear kernel.  The scale keeps its prior from swamping the
        # anomaly features before data arrive.
        linear = np.column_stack((np.ones(len(X)), X)) * 0.35
        return np.column_stack((nystrom, linear))

    def update(self, X: np.ndarray, y: np.ndarray) -> float:
        """Assimilate one delivered batch and return measured wall-clock time."""
        start = perf_counter()
        Phi = self.features(X)
        target = np.asarray(y, dtype=np.float64).reshape(-1, 1)
        inv_noise = 1.0 / self.noise_variance
        self._precision += inv_noise * (Phi.T @ Phi)
        self._natural_mean += inv_noise * (Phi.T @ target)
        jitter = 1e-10
        for _ in range(6):
            try:
                self._chol_precision = np.linalg.cholesky(
                    self._precision
                    + jitter * np.eye(self._feature_count, dtype=np.float64)
                )
                break
            except np.linalg.LinAlgError:
                jitter *= 10.0
        self._weights = np.linalg.solve(
            self._chol_precision.T,
            np.linalg.solve(self._chol_precision, self._natural_mean),
        )
        self.num_updates += 1
        self.num_observations += len(Phi)
        elapsed = perf_counter() - start
        self.total_update_time += elapsed
        return elapsed

    def predict(self, X: np.ndarray, with_variance: bool = True):
        Phi = self.features(X)
        mean = Phi @ self._weights
        if not with_variance:
            return mean
        solved = np.linalg.solve(self._chol_precision, Phi.T)
        posterior_feature_var = np.sum(solved * solved, axis=0)
        # Nystrom residual restores uncertainty away from inducing centers.
        sparse_prior_diag = np.sum(Phi[:, : len(self.centers)] ** 2, axis=1)
        residual = np.maximum(self.spec.kernel_variance - sparse_prior_diag, 1e-8)
        variance = residual + posterior_feature_var
        return mean, variance.reshape(-1, 1)

    def covariance_features(self, X: np.ndarray) -> np.ndarray:
        """Return posterior-whitened features used by the IPP utility."""
        Phi = self.features(X)
        return np.linalg.solve(self._chol_precision, Phi.T).T

    def information_gain(self, X: np.ndarray) -> float:
        """Conditional mutual information of prospective observations.

        This is the NumPy counterpart of the differentiable information term
        used by ``AnytimeContinuousSGP``.  It depends only on the causal
        posterior covariance, not on future measurements or simulator truth.
        The feature-count normalization makes scores comparable when the
        active inducing-point budget changes.
        """
        X = np.asarray(X, dtype=np.float64).reshape(-1, 3)
        if len(X) == 0:
            return 0.0
        Phi = self.features(X)
        whitened = np.linalg.solve(self._chol_precision, Phi.T).T
        nystrom = Phi[:, : len(self.centers)]
        residual = _kernel_matrix(X, X, self.spec) - nystrom @ nystrom.T
        covariance = residual + whitened @ whitened.T
        covariance = 0.5 * (covariance + covariance.T)
        gram = np.eye(len(X), dtype=np.float64) + covariance / max(
            self.noise_variance, 1e-8
        )
        sign, logdet = np.linalg.slogdet(gram + 1e-8 * np.eye(len(X)))
        if sign <= 0 or not np.isfinite(logdet):
            return -math.inf
        return float(0.5 * logdet / len(X))

    @property
    def posterior_condition_number(self) -> float:
        """Condition number used to reject unstable shadow models."""
        return float(np.linalg.cond(self._precision))

    def state_dict(self) -> Dict[str, object]:
        """Return a serialization-safe copy of the complete online state."""
        return {
            "spec": {
                "kernel": self.spec.kernel,
                "center_rule": self.spec.center_rule,
                "linear_mean": self.spec.linear_mean,
                "lengthscale_xy": self.spec.lengthscale_xy,
                "lengthscale_z": self.spec.lengthscale_z,
                "kernel_variance": self.spec.kernel_variance,
            },
            "noise_variance": self.noise_variance,
            "centers": self.centers.copy(),
            "Lzz": self._Lzz.copy(),
            "precision": self._precision.copy(),
            "natural_mean": self._natural_mean.copy(),
            "weights": self._weights.copy(),
            "chol_precision": self._chol_precision.copy(),
            "num_updates": self.num_updates,
            "num_observations": self.num_observations,
            "total_update_time": self.total_update_time,
        }

    @classmethod
    def from_state_dict(cls, state: Mapping[str, object]) -> "OnlineVariationalSparseGP":
        """Restore a mapper without replaying its observation history."""
        spec = SparseMapperSpec(**dict(state["spec"]))
        centers = np.asarray(state["centers"], dtype=np.float64)
        mapper = cls(
            centers,
            num_inducing=len(centers),
            noise_variance=float(state["noise_variance"]),
            spec=spec,
        )
        mapper.centers = centers.copy()
        mapper._Lzz = np.asarray(state["Lzz"], dtype=np.float64).copy()
        mapper._precision = np.asarray(state["precision"], dtype=np.float64).copy()
        mapper._natural_mean = np.asarray(state["natural_mean"], dtype=np.float64).copy()
        mapper._weights = np.asarray(state["weights"], dtype=np.float64).copy()
        mapper._chol_precision = np.asarray(state["chol_precision"], dtype=np.float64).copy()
        mapper._feature_count = mapper._precision.shape[0]
        mapper.num_updates = int(state.get("num_updates", 0))
        mapper.num_observations = int(state.get("num_observations", 0))
        mapper.total_update_time = float(state.get("total_update_time", 0.0))
        return mapper

    def clone(self) -> "OnlineVariationalSparseGP":
        return self.from_state_dict(self.state_dict())

    def negative_log_predictive_density(self, X: np.ndarray, y: np.ndarray) -> float:
        mean, variance = self.predict(X, with_variance=True)
        target = np.asarray(y, dtype=np.float64).reshape(-1, 1)
        predictive = np.maximum(variance + self.noise_variance, 1e-10)
        return float(np.mean(0.5 * (np.log(2.0 * np.pi * predictive) + (target - mean) ** 2 / predictive)))

    def predictive_calibration_error(self, X: np.ndarray, y: np.ndarray) -> float:
        """Absolute second-moment calibration error on held-out observations."""
        mean, variance = self.predict(X, with_variance=True)
        target = np.asarray(y, dtype=np.float64).reshape(-1, 1)
        predictive = np.maximum(variance + self.noise_variance, 1e-10)
        standardized_residual2 = (target - mean) ** 2 / predictive
        return float(abs(np.mean(standardized_residual2) - 1.0))


# Compatibility name used by the frozen P08 benchmark and older notebooks.
# New production code imports ``OnlineVariationalSparseGP`` explicitly.
OnlineNystromGP = OnlineVariationalSparseGP


class OnlineExactGP:
    """Small-budget exact GP used as the reconstruction reference.

    The mission budget is only 300 observations, so retaining them for the map
    is both faster and more accurate than repeatedly constructing a generic
    GPflow model.  Prediction is blocked to cap peak memory.
    """

    def __init__(self, noise_variance: float, spec: SparseMapperSpec):
        self.spec = spec
        self.noise_variance = float(max(noise_variance, 1e-8))
        self.X = np.empty((0, 3), dtype=np.float64)
        self.y = np.empty((0, 1), dtype=np.float64)
        self._chol = None
        self._alpha = None
        self.num_updates = 0
        self.total_update_time = 0.0

    def _factor_from_scratch(self) -> None:
        """Build a numerically stable factor when no incremental factor exists."""
        covariance = self._kernel(self.X, self.X)
        jitter = 1e-8
        for _ in range(7):
            try:
                self._chol = np.linalg.cholesky(
                    covariance
                    + (self.noise_variance + jitter) * np.eye(len(self.X))
                )
                return
            except np.linalg.LinAlgError:
                jitter *= 10.0
        raise np.linalg.LinAlgError("Unable to stabilize exact GP covariance")

    def _kernel(self, X: np.ndarray, Z: np.ndarray) -> np.ndarray:
        covariance = _kernel_matrix(X, Z, self.spec)
        if self.spec.linear_mean:
            left = np.column_stack((np.ones(len(X)), X)) * 0.35
            right = np.column_stack((np.ones(len(Z)), Z)) * 0.35
            covariance = covariance + left @ right.T
        return covariance

    def update(self, X: np.ndarray, y: np.ndarray) -> float:
        start = perf_counter()
        X_new = np.asarray(X, dtype=np.float64).reshape(-1, 3)
        y_new = np.asarray(y, dtype=np.float64).reshape(-1, 1)
        if len(X_new) == 0:
            return 0.0

        old_X = self.X
        old_chol = self._chol
        self.X = np.vstack((old_X, X_new))
        self.y = np.vstack((self.y, y_new))

        if old_chol is None or len(old_X) == 0:
            self._factor_from_scratch()
        else:
            # Block Cholesky append reuses the previous factor, reducing each
            # delivered batch from a full cubic rebuild to O(n^2 b + b^3).
            cross = self._kernel(old_X, X_new)
            solved = np.linalg.solve(old_chol, cross)
            new_block = self._kernel(X_new, X_new)
            jitter = 1e-8
            appended = False
            for _ in range(7):
                schur = (
                    new_block
                    + (self.noise_variance + jitter) * np.eye(len(X_new))
                    - solved.T @ solved
                )
                try:
                    chol_schur = np.linalg.cholesky(schur)
                    n_old = len(old_X)
                    n_new = len(X_new)
                    combined = np.zeros((n_old + n_new, n_old + n_new))
                    combined[:n_old, :n_old] = old_chol
                    combined[n_old:, :n_old] = solved.T
                    combined[n_old:, n_old:] = chol_schur
                    self._chol = combined
                    appended = True
                    break
                except np.linalg.LinAlgError:
                    jitter *= 10.0
            if not appended:
                # Preserve correctness under rare severe cancellation.
                self._factor_from_scratch()
        self._alpha = np.linalg.solve(
            self._chol.T, np.linalg.solve(self._chol, self.y)
        )
        self.num_updates += 1
        elapsed = perf_counter() - start
        self.total_update_time += elapsed
        return elapsed

    def predict(self, X: np.ndarray, with_variance: bool = True, block_size: int = 1200):
        X = np.asarray(X, dtype=np.float64).reshape(-1, 3)
        if len(self.X) == 0:
            mean = np.zeros((len(X), 1), dtype=np.float64)
            variance = np.ones((len(X), 1), dtype=np.float64)
            return (mean, variance) if with_variance else mean
        means = []
        variances = []
        for start in range(0, len(X), max(int(block_size), 1)):
            block = X[start : start + block_size]
            cross = self._kernel(block, self.X)
            means.append(cross @ self._alpha)
            if with_variance:
                solved = np.linalg.solve(self._chol, cross.T)
                if self.spec.linear_mean:
                    linear = np.column_stack((np.ones(len(block)), block)) * 0.35
                    diagonal = np.ones(len(block)) + np.sum(linear * linear, axis=1)
                else:
                    diagonal = np.ones(len(block))
                variances.append(
                    np.maximum(diagonal - np.sum(solved * solved, axis=0), 1e-10)[:, None]
                )
        mean = np.vstack(means)
        if not with_variance:
            return mean
        return mean, np.vstack(variances)
