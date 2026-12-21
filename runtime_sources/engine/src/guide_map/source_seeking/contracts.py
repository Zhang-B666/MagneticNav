"""Online contracts: ENU metres, nT and nT²; never simulator truth (R02/R04)."""
from dataclasses import dataclass, field
import numpy as np


@dataclass(frozen=True)
class JointStateLayout:
    terrain_count: int = 0
    physical_background_count: int = 0

    def __post_init__(self):
        if not 0 <= self.terrain_count <= 3:
            raise ValueError('Terrain basis count must be 0..3')
        if self.physical_background_count not in (0,8):
            raise ValueError('Physical background count must be 0 or 8')

    @property
    def source_slice(self): return slice(0, 4)
    @property
    def terrain_slice(self): return slice(4, 4 + self.terrain_count)
    @property
    def physical_background_slice(self): return slice(4+self.terrain_count, self.size)
    @property
    def size(self): return 4 + self.terrain_count + self.physical_background_count
    @property
    def names(self):
        return ('east_m', 'north_m', 'depth_m', 'log_moment_am2') + tuple(
            f'log_chi_{k}' for k in range(self.terrain_count)) + tuple(
            f'physical_background_{k}' for k in range(self.physical_background_count))


@dataclass(frozen=True)
class MeasurementEpoch:
    uid: object
    timestamp_s: float
    sensor_ids: tuple
    positions_enu_m: np.ndarray
    values_nt: np.ndarray
    noise_cov_nt2: np.ndarray
    orientations_xyzw: np.ndarray
    quality_flags: tuple = ()

    def __post_init__(self):
        n = len(self.sensor_ids)
        for name, shape in [('positions_enu_m', (n, 3)), ('values_nt', (n,)),
                            ('noise_cov_nt2', (n, n)), ('orientations_xyzw', (n, 4))]:
            a = np.asarray(getattr(self, name), float)
            if a.shape != shape or not np.isfinite(a).all():
                raise ValueError(f'Invalid {name}: {a.shape}')
            object.__setattr__(self, name, a.copy())
        if not n or len(set(self.sensor_ids)) != n or not np.isfinite(self.timestamp_s):
            raise ValueError('Invalid epoch identity')
        if not np.allclose(self.noise_cov_nt2, self.noise_cov_nt2.T):
            raise ValueError('Non-symmetric epoch covariance')
        np.linalg.cholesky(self.noise_cov_nt2)


@dataclass
class Action3D:
    action_id: str
    family: str
    path: np.ndarray
    query_positions: np.ndarray
    query_times: np.ndarray
    epoch_sizes: list
    predicted_time_s: float
    horizontal_distance_m: float
    distance3d_m: float
    terminal_yaw_rad: float
    time_components: dict = field(default_factory=dict)
    safety: dict = field(default_factory=dict)
    score: dict = field(default_factory=dict)
    initial_yaw_rad: float = 0.0
    start_time_s: float = 0.0


@dataclass
class ExecutionFeedback:
    action_id: str
    actual_time_s: float
    actual_distance_m: float
    actual_end: np.ndarray
    completion_kind: str


@dataclass
class Prediction:
    mean_nt: np.ndarray
    covariance_nt2: np.ndarray
    epoch_sizes: list
    posterior_version: int


@dataclass
class MapProducts:
    points_enu_m: np.ndarray
    background_mean_nt: np.ndarray
    background_variance_nt2: np.ndarray
    target_mean_nt: np.ndarray
    target_variance_nt2: np.ndarray
    position_probability: np.ndarray
    ground_m: np.ndarray
    reference_height_m: float
    posterior_version: int
    source_probability: float = 1.0
    background_target_covariance_nt2: np.ndarray = None
    conditional_target_mean_nt: np.ndarray = None
    conditional_target_variance_nt2: np.ndarray = None
    background_actual_target_covariance_nt2: np.ndarray = None
    actual_target_variance_nt2: np.ndarray = None
