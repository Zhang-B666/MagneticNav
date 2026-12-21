from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import yaml
from numpy.typing import NDArray
from scipy.interpolate import RegularGridInterpolator

from .config import resolve_project_path
from .models import OreBody, TerrainModel


FloatArray = NDArray[np.floating]
BoolArray = NDArray[np.bool_]
IntArray = NDArray[np.integer]


@dataclass(frozen=True)
class GeologicalLayer:
    id: str
    name: str
    top_depth_m: float
    bottom_depth_m: float
    susceptibility_si: float
    remanent_magnetization_enu_am: FloatArray
    color: str


@dataclass(frozen=True)
class GeologyDefinition:
    id: str
    name: str
    base_depth_m: float
    layers: tuple[GeologicalLayer, ...]
    source_path: Path | None
    source_sha256: str
    provenance: str
    measured_properties: bool
    base_mode: str = "terrain_relative"

    def flat_base_elevation_m(self, terrain: TerrainModel) -> float | None:
        if self.base_mode == "flat":
            return float(np.nanmin(terrain.elevation_m)) - self.base_depth_m
        return None

    @property
    def layer_boundaries_m(self) -> tuple[float, ...]:
        return (0.0, *(layer.bottom_depth_m for layer in self.layers))

    @property
    def layer_colors(self) -> tuple[str, ...]:
        return tuple(layer.color for layer in self.layers)

    @property
    def summary(self) -> str:
        property_kind = "实测物性" if self.measured_properties else "示例物性"
        base = "水平基底" if self.base_mode == "flat" else "随地表基底"
        return f"{self.name} · {len(self.layers)}层 · {base} · 最小厚度{self.base_depth_m:.0f}米 · {property_kind}"


@dataclass(frozen=True)
class GeologicalModel:
    mesh: Any
    active_cells: BoolArray
    lithology_id: IntArray
    body_id: IntArray
    susceptibility_si: FloatArray
    remanent_magnetization_enu_am: FloatArray
    definition: GeologyDefinition
    body_names: tuple[str, ...]
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        active_count = int(np.count_nonzero(self.active_cells))
        if self.active_cells.shape != (int(self.mesh.n_cells),):
            raise ValueError("active_cells must match the geological mesh")
        if self.lithology_id.shape != (active_count,):
            raise ValueError("lithology_id must have one value per active earth cell")
        if self.body_id.shape != (active_count,):
            raise ValueError("body_id must have one value per active earth cell")
        if self.susceptibility_si.shape != (active_count,):
            raise ValueError("susceptibility_si must have one value per active earth cell")
        if self.remanent_magnetization_enu_am.shape != (active_count, 3):
            raise ValueError("remanent magnetization must have shape (n_active, 3)")
        if not np.all(np.isfinite(self.susceptibility_si)):
            raise ValueError("geological susceptibility contains non-finite values")
        if not np.all(np.isfinite(self.remanent_magnetization_enu_am)):
            raise ValueError("geological remanence contains non-finite values")

    @property
    def has_remanence(self) -> bool:
        return bool(np.any(np.abs(self.remanent_magnetization_enu_am) > 0.0))

    @property
    def summary(self) -> dict[str, Any]:
        return {
            "definition_id": self.definition.id,
            "definition_name": self.definition.name,
            "source_path": (
                None if self.definition.source_path is None else str(self.definition.source_path)
            ),
            "source_sha256": self.definition.source_sha256,
            "base_depth_m": self.definition.base_depth_m,
            "layers": [
                {
                    "id": layer.id,
                    "name": layer.name,
                    "top_depth_m": layer.top_depth_m,
                    "bottom_depth_m": layer.bottom_depth_m,
                    "susceptibility_si": layer.susceptibility_si,
                    "remanent_magnetization_enu_am": (
                        layer.remanent_magnetization_enu_am.tolist()
                    ),
                }
                for layer in self.definition.layers
            ],
            "mesh_type": type(self.mesh).__name__,
            "mesh_cells": int(self.mesh.n_cells),
            "active_earth_cells": int(np.count_nonzero(self.active_cells)),
            "ore_cells": int(np.count_nonzero(self.body_id)),
            "has_remanence": self.has_remanence,
            **self.metadata,
        }


def _non_magnetic_definition(base_depth_m: float) -> GeologyDefinition:
    layer = GeologicalLayer(
        id="non_magnetic_host",
        name="无磁围岩（兼容模式）",
        top_depth_m=0.0,
        bottom_depth_m=base_depth_m,
        susceptibility_si=0.0,
        remanent_magnetization_enu_am=np.zeros(3, dtype=float),
        color="#675d4f",
    )
    return GeologyDefinition(
        id="legacy_non_magnetic_host",
        name="无磁围岩",
        base_depth_m=base_depth_m,
        layers=(layer,),
        source_path=None,
        source_sha256="",
        provenance="Generated compatibility definition",
        measured_properties=False,
    )


def load_geology_definition(config: dict[str, Any]) -> GeologyDefinition:
    geology_cfg = config.get("geology", {})
    default_base_depth_m = max(float(geology_cfg.get("base_depth_m", 120.0)), 1.0)
    if not bool(geology_cfg.get("enabled", False)):
        return _non_magnetic_definition(default_base_depth_m)

    provider = str(geology_cfg.get("provider", "layered_file"))
    if provider != "layered_file":
        raise ValueError(f"首版只支持 layered_file 岩层源，当前为：{provider}")
    if "source" not in geology_cfg:
        raise ValueError("geology.source 未配置岩层 YAML 文件")
    source_path = resolve_project_path(config, geology_cfg["source"]).resolve()
    if not source_path.exists():
        raise FileNotFoundError(f"找不到岩层定义文件：{source_path}")
    raw = source_path.read_bytes()
    payload = yaml.safe_load(raw.decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("岩层定义必须是 YAML 对象")

    model_cfg = payload.get("model", {})
    base_depth_m = max(
        float(geology_cfg.get("base_depth_m", model_cfg.get("base_depth_m", 120.0))),
        1.0,
    )
    layers: list[GeologicalLayer] = []
    for item in payload.get("layers", []):
        remanence = np.asarray(
            item.get("remanent_magnetization_enu_am", [0.0, 0.0, 0.0]),
            dtype=float,
        ).reshape(3)
        layers.append(
            GeologicalLayer(
                id=str(item["id"]),
                name=str(item.get("name", item["id"])),
                top_depth_m=float(item["top_depth_m"]),
                bottom_depth_m=float(item["bottom_depth_m"]),
                susceptibility_si=float(item["susceptibility_si"]),
                remanent_magnetization_enu_am=remanence,
                color=str(item.get("color", "#675d4f")),
            )
        )
    layers.sort(key=lambda layer: layer.top_depth_m)
    _validate_layers(layers, base_depth_m)
    base_mode = str(geology_cfg.get("base_mode", model_cfg.get("base_mode", "terrain_relative")))
    if base_mode not in {"terrain_relative", "flat"}:
        raise ValueError(f"Unsupported geological base mode: {base_mode}")
    return GeologyDefinition(
        id=str(model_cfg.get("id", source_path.stem)),
        name=str(model_cfg.get("name", source_path.stem)),
        base_depth_m=base_depth_m,
        layers=tuple(layers),
        source_path=source_path,
        source_sha256=hashlib.sha256(raw).hexdigest(),
        provenance=str(model_cfg.get("provenance", "User supplied layered geology")),
        measured_properties=bool(model_cfg.get("measured_properties", False)),
        base_mode=base_mode,
    )


def _validate_layers(layers: Sequence[GeologicalLayer], base_depth_m: float) -> None:
    if not layers:
        raise ValueError("岩层定义至少需要一个 layer")
    tolerance = 1e-6
    expected_top = 0.0
    for layer in layers:
        if layer.top_depth_m < -tolerance:
            raise ValueError(f"岩层 {layer.id} 的顶深不能小于 0")
        if layer.bottom_depth_m <= layer.top_depth_m:
            raise ValueError(f"岩层 {layer.id} 的底深必须大于顶深")
        if abs(layer.top_depth_m - expected_top) > tolerance:
            raise ValueError(
                f"岩层在 {expected_top:.3f}–{layer.top_depth_m:.3f} 米之间存在空隙或重叠"
            )
        if layer.susceptibility_si < 0.0:
            raise ValueError(f"岩层 {layer.id} 的磁化率不能为负")
        expected_top = layer.bottom_depth_m
    if abs(expected_top - base_depth_m) > tolerance:
        raise ValueError(
            f"最后一层底深 {expected_top:.3f} 米必须等于模型基底深度 {base_depth_m:.3f} 米"
        )


def geology_cache_payload(config: dict[str, Any]) -> dict[str, Any]:
    definition = load_geology_definition(config)
    return {
        "enabled": bool(config.get("geology", {}).get("enabled", False)),
        "definition_id": definition.id,
        "source_sha256": definition.source_sha256,
        "base_depth_m": definition.base_depth_m,
        "base_mode": definition.base_mode,
        "grid": config.get("geology", {}).get("grid", {}),
    }


def _axis_cell_count(span_m: float, target_cell_m: float) -> int:
    requested = max(int(np.ceil(span_m / max(target_cell_m, 1e-6))), 2)
    return int(2 ** np.ceil(np.log2(requested)))


def build_geological_model(
    config: dict[str, Any],
    terrain: TerrainModel,
    ore_bodies: Sequence[OreBody],
    x_bounds_m: tuple[float, float],
    y_bounds_m: tuple[float, float],
    default_cell_size_m: float,
    *,
    forward_terrain: TerrainModel | None = None,
) -> GeologicalModel:
    from discretize import TreeMesh
    from discretize.utils import active_from_xyz

    definition = load_geology_definition(config)
    geology_cfg = config.get("geology", {})
    grid_cfg = geology_cfg.get("grid", {})
    requested_size = np.asarray(
        grid_cfg.get(
            "base_cell_size_m",
            [default_cell_size_m, default_cell_size_m, default_cell_size_m],
        ),
        dtype=float,
    ).reshape(3)
    x_min, x_max = (float(value) for value in x_bounds_m)
    y_min, y_max = (float(value) for value in y_bounds_m)
    central_bounds=(x_min,x_max,y_min,y_max)
    forward_padding=float(grid_cfg.get('forward_padding_m',0.))
    if forward_padding<0:raise ValueError('Negative forward padding')
    surface=forward_terrain if forward_terrain is not None else terrain
    x_min-=forward_padding;x_max+=forward_padding;y_min-=forward_padding;y_max+=forward_padding
    domain_bounds=(x_min,x_max,y_min,y_max)
    if forward_padding and (surface.x_m[0]>x_min or surface.x_m[-1]<x_max or surface.y_m[0]>y_min or surface.y_m[-1]<y_max):
        raise ValueError('Forward DEM does not cover padded geological domain')
    # The forward domain includes surrounding relief. Using the flight DEM's
    # extrema clips elevated outer rock (and deeper low-lying outer layers).
    # Keep the same surrounding DEM for all padding convergence runs so the
    # vertical lattice does not change when only the horizontal extent changes.
    terrain_min = float(np.nanmin(surface.elevation_m))
    terrain_max = float(np.nanmax(surface.elevation_m))
    z_min = terrain_min - definition.base_depth_m
    z_max = terrain_max + max(float(requested_size[2]), 1.0)
    if forward_padding:
        z_min=np.floor(z_min/requested_size[2])*requested_size[2]
    spans = np.asarray([x_max - x_min, y_max - y_min, z_max - z_min], dtype=float)
    if np.any(spans <= 0.0):
        raise ValueError("地质网格范围必须具有正尺寸")
    counts = np.asarray(
        [_axis_cell_count(span, target) for span, target in zip(spans, requested_size)],
        dtype=int,
    )
    cell_widths = spans / counts
    if forward_padding:
        # Fixed central lattice under domain expansion, not revoxelized ore.
        cell_widths=requested_size.copy()
        center_x=(central_bounds[0]+central_bounds[1])/2
        center_y=(central_bounds[2]+central_bounds[3])/2
        x_min=center_x-counts[0]*cell_widths[0]/2
        y_min=center_y-counts[1]*cell_widths[1]/2
        z_min=np.floor(z_min/cell_widths[2])*cell_widths[2]
    mesh = TreeMesh(
        [
            np.full(int(counts[0]), cell_widths[0]),
            np.full(int(counts[1]), cell_widths[1]),
            np.full(int(counts[2]), cell_widths[2]),
        ],
        x0=[x_min, y_min, z_min],
        diagonal_balance=False,
    )

    topo_xx, topo_yy = np.meshgrid(surface.x_m, surface.y_m)
    topo_xyz = np.column_stack(
        [topo_xx.ravel(), topo_yy.ravel(), surface.elevation_m.ravel()]
    )
    topo_xyz=topo_xyz[np.isfinite(topo_xyz).all(axis=1)]
    mesh.refine_surface(topo_xyz, level=-3 if forward_padding else -1, finalize=False)
    core=(topo_xyz[:,0]>=central_bounds[0]-requested_size[0])&(topo_xyz[:,0]<=central_bounds[1]+requested_size[0])&(topo_xyz[:,1]>=central_bounds[2]-requested_size[1])&(topo_xyz[:,1]<=central_bounds[3]+requested_size[1])
    if forward_padding:mesh.refine_surface(topo_xyz[core],level=-1,finalize=False)
    layer_refinement_level = int(grid_cfg.get("layer_refinement_level", -2))
    outer_layer_level = int(grid_cfg.get("outer_layer_refinement_level", -3))
    for layer in definition.layers[:-1]:
        if forward_padding:
            outer_boundary = topo_xyz.copy()
            outer_boundary[:, 2] -= layer.bottom_depth_m
            mesh.refine_surface(outer_boundary, level=outer_layer_level, finalize=False)
        boundary_xyz = topo_xyz[core].copy() if forward_padding else topo_xyz.copy()
        boundary_xyz[:, 2] -= layer.bottom_depth_m
        mesh.refine_surface(
            boundary_xyz,
            level=layer_refinement_level,
            finalize=False,
        )
    for body in ore_bodies:
        padding = np.maximum(body.semi_axes_m * 0.25, cell_widths)
        lower = np.maximum(body.center_enu_m - body.semi_axes_m - padding, [x_min, y_min, z_min])
        upper = np.minimum(body.center_enu_m + body.semi_axes_m + padding, [x_max, y_max, z_max])
        if np.all(upper > lower):
            mesh.refine_box(
                np.asarray([lower]),
                np.asarray([upper]),
                levels=np.asarray([mesh.max_level]),
                finalize=False,
            )
    mesh.finalize()

    below_surface = active_from_xyz(mesh, topo_xyz, grid_reference="CC")
    centers = np.asarray(mesh.cell_centers, dtype=float)
    height_interpolator = RegularGridInterpolator(
        (surface.y_m, surface.x_m),
        surface.elevation_m,
        bounds_error=False,
        fill_value=np.nan,
    )
    local_surface = height_interpolator(np.column_stack([centers[:, 1], centers[:, 0]]))
    depth_m = local_surface - centers[:, 2]
    active_cells = (
        below_surface
        & np.isfinite(depth_m)
        & (depth_m >= 0.0)
        & ((centers[:, 2] >= z_min) if definition.base_mode == "flat" else (depth_m <= definition.base_depth_m))
        & (centers[:,0]>=domain_bounds[0]) & (centers[:,0]<=domain_bounds[1])
        & (centers[:,1]>=domain_bounds[2]) & (centers[:,1]<=domain_bounds[3])
    )
    active_centers = centers[active_cells]
    active_depth = depth_m[active_cells]
    active_count = int(active_centers.shape[0])
    max_active_cells = int(grid_cfg.get("max_active_cells", 200_000))
    if active_count > max_active_cells:
        raise ValueError(
            f"地下活动网格达到 {active_count} 个，超过上限 {max_active_cells}；"
            "请增大 base_cell_size_m 或减少加密范围"
        )

    lithology_id = np.full(active_count, -1, dtype=np.int32)
    susceptibility = np.full(active_count, np.nan, dtype=float)
    remanence = np.zeros((active_count, 3), dtype=float)
    for index, layer in enumerate(definition.layers):
        is_last = index == len(definition.layers) - 1
        mask = (active_depth >= layer.top_depth_m) & (
            np.ones(active_count, dtype=bool)
            if is_last and definition.base_mode == "flat"
            else active_depth <= layer.bottom_depth_m
            if is_last
            else active_depth < layer.bottom_depth_m
        )
        lithology_id[mask] = index
        susceptibility[mask] = layer.susceptibility_si
        remanence[mask] = layer.remanent_magnetization_enu_am
    if np.any(lithology_id < 0) or np.any(~np.isfinite(susceptibility)):
        raise ValueError("部分地下单元没有匹配到岩层，请检查深度区间")

    body_id = np.zeros(active_count, dtype=np.int32)
    for index, body in enumerate(ore_bodies, start=1):
        mask = ore_body_mask(active_centers, body)
        body_id[mask] = index
        susceptibility[mask] = body.susceptibility_si
        remanence[mask] = body.remanent_magnetization_enu_am

    return GeologicalModel(
        mesh=mesh,
        active_cells=active_cells,
        lithology_id=lithology_id,
        body_id=body_id,
        susceptibility_si=susceptibility,
        remanent_magnetization_enu_am=remanence,
        definition=definition,
        body_names=tuple(body.id for body in ore_bodies),
        metadata={
            "base_mode": definition.base_mode,
            "flat_base_elevation_m": definition.flat_base_elevation_m(surface),
            "cell_width_min_m": np.min(mesh.h_gridded, axis=0).tolist(),
            "cell_width_max_m": np.max(mesh.h_gridded, axis=0).tolist(),
        },
    )


def ore_body_mask(points: np.ndarray, body: OreBody) -> np.ndarray:
    from scipy.spatial.transform import Rotation

    rotation = Rotation.from_euler("xyz", body.euler_deg, degrees=True)
    local = rotation.inv().apply(points - body.center_enu_m)
    radii = np.maximum(body.semi_axes_m, 1e-6)
    if body.shape in {"ellipsoid", "sphere"}:
        return np.sum((local / radii) ** 2, axis=1) <= 1.0
    if body.shape in {"prism", "box"}:
        return np.all(np.abs(local) <= radii, axis=1)
    if body.shape == "cylinder":
        radial = (local[:, 0] / radii[0]) ** 2 + (local[:, 1] / radii[1]) ** 2
        return (radial <= 1.0) & (np.abs(local[:, 2]) <= radii[2])
    raise NotImplementedError(f"Unsupported ore body shape: {body.shape}")
