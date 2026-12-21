from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np

from .geology import build_geological_model, geology_cache_payload
from .models import MagneticFieldVolume, OreBody, TerrainModel


MU0 = 4.0e-7 * np.pi


def axis_from_range(values: list[float]) -> np.ndarray:
    start, stop, step = (float(value) for value in values)
    return np.arange(start, stop + 0.5 * step, step, dtype=float)


def background_field_enu_nt(config: dict[str, Any]) -> np.ndarray:
    field = config["earth_field"]
    intensity = float(field["intensity_nt"])
    inclination = np.deg2rad(float(field["inclination_deg"]))
    declination = np.deg2rad(float(field["declination_deg"]))
    horizontal = intensity * np.cos(inclination)
    # Geomagnetic inclination is positive downward; ENU z is positive upward.
    return np.array(
        [
            horizontal * np.sin(declination),
            horizontal * np.cos(declination),
            -intensity * np.sin(inclination),
        ],
        dtype=float,
    )


def background_intensity_gradient_enu_nt_per_m(config: dict[str, Any]) -> np.ndarray:
    """Return a configurable regional main-field gradient in nT/m."""
    values = config["earth_field"].get("gradient_enu_nt_per_km", [0.0, 0.0, 0.0])
    return np.asarray(values, dtype=float).reshape(3) / 1000.0


def ore_bodies_from_config(config: dict[str, Any]) -> list[OreBody]:
    bodies: list[OreBody] = []
    for item in config.get("ore_bodies", []):
        bodies.append(
            OreBody(
                id=str(item["id"]),
                shape=str(item.get("shape", "ellipsoid")),
                center_enu_m=np.asarray(item["center_enu_m"], dtype=float),
                dimensions_m=np.asarray(item["dimensions_m"], dtype=float),
                euler_deg=np.asarray(item.get("euler_deg", [0.0, 0.0, 0.0]), dtype=float),
                susceptibility_si=float(item["susceptibility_si"]),
                remanent_magnetization_enu_am=np.asarray(
                    item.get("remanent_magnetization_enu_am", [0.0, 0.0, 0.0]),
                    dtype=float,
                ).reshape(3),
                color=str(item.get("color", "#ff6b35")),
            )
        )
    return bodies


def _analytic_field(
    config: dict[str, Any],
    terrain: TerrainModel,
    x: np.ndarray,
    y: np.ndarray,
    z: np.ndarray,
) -> MagneticFieldVolume:
    del terrain
    background = background_field_enu_nt(config)
    unit = background / np.linalg.norm(background)
    xx, yy, zz = np.meshgrid(x, y, z, indexing="xy")
    points = np.column_stack([xx.ravel(), yy.ravel(), zz.ravel()])
    anomaly_t = np.zeros((points.shape[0], 3), dtype=float)

    for body in ore_bodies_from_config(config):
        a, b, c = body.semi_axes_m
        volume = 4.0 / 3.0 * np.pi * a * b * c
        h_amp = np.linalg.norm(background) * 1e-9 / MU0
        dipole_moment = body.susceptibility_si * h_amp * volume * unit
        displacement = points - body.center_enu_m
        distance = np.linalg.norm(displacement, axis=1)
        effective_radius = max(float(np.cbrt(a * b * c)), 0.5)
        distance = np.maximum(distance, effective_radius)
        direction = displacement / distance[:, None]
        projection = np.sum(direction * dipole_moment[None, :], axis=1)
        anomaly_t += MU0 / (4.0 * np.pi) * (
            3.0 * direction * projection[:, None] - dipole_moment[None, :]
        ) / distance[:, None] ** 3

    anomaly_nt = anomaly_t * 1e9
    tmi = anomaly_nt @ unit
    shape = (z.size, y.size, x.size)

    def arrange(values: np.ndarray) -> np.ndarray:
        return values.reshape((y.size, x.size, z.size)).transpose(2, 0, 1)

    return MagneticFieldVolume(
        x_m=x,
        y_m=y,
        z_m=z,
        bx_anom_nt=arrange(anomaly_nt[:, 0]),
        by_anom_nt=arrange(anomaly_nt[:, 1]),
        bz_anom_nt=arrange(anomaly_nt[:, 2]),
        tmi_anom_nt=arrange(tmi),
        background_field_world_nt=background,
        backend="analytic_dipole",
        background_intensity_gradient_nt_per_m=background_intensity_gradient_enu_nt_per_m(
            config
        ),
        metadata={"note": "Fast validation backend; formal runs should use SimPEG."},
    )


def layered_exterior_field(config, terrain, receiver_locations, core_bounds,
                           padding_m, *, inner_cell_m=4., growth=1.15,
                           components=("bx", "by", "bz"), include_core=False):
    """Exact prism integrals for the layered host outside a fixed core box.

    Each horizontal column has DEM-derived elevation and exact layer thickness.
    There is no empty-air voxel mesh or alteration of susceptibility. Horizontal
    quadrature/DEM resolution must be checked independently of domain padding.
    This helper does not replace the 3D core or model any ore outside that core.
    """
    from discretize import TensorMesh
    from simpeg import maps
    from simpeg.potential_fields import magnetics
    from .geology import load_geology_definition
    if padding_m<=0 or inner_cell_m<=0 or growth<1:
        raise ValueError('Invalid exterior discretization')
    def widths(lo,hi):
        count=int(round((hi-lo)/inner_cell_m))
        if not np.isclose(count*inner_cell_m,hi-lo):
            raise ValueError('Core bounds must align with column lattice')
        outer=[];remaining=float(padding_m);size=float(inner_cell_m)
        while remaining>1e-8:
            width=min(size,remaining);outer.append(width);remaining-=width;size*=growth
        return np.r_[outer[::-1],np.full(count,inner_cell_m),outer]
    xmin,xmax,ymin,ymax=core_bounds
    mesh=TensorMesh([widths(xmin,xmax),widths(ymin,ymax)],x0=[xmin-padding_m,ymin-padding_m])
    xy=mesh.cell_centers
    active=(xy[:,0]<xmin)|(xy[:,0]>xmax)|(xy[:,1]<ymin)|(xy[:,1]>ymax)
    if include_core:active=np.ones(len(xy),dtype=bool)
    xy=xy[active]
    # Explicit bounds check: RegularGridInterpolator callers must not silently
    # extrapolate an unobserved flat rim beyond the actual surrounding DEM.
    if (xy[:,0].min()<terrain.x_m[0] or xy[:,0].max()>terrain.x_m[-1]
        or xy[:,1].min()<terrain.y_m[0] or xy[:,1].max()>terrain.y_m[-1]):
        raise ValueError('Exterior prisms extend beyond surrounding DEM')
    from scipy.interpolate import RegularGridInterpolator
    surface=RegularGridInterpolator((terrain.y_m,terrain.x_m),terrain.elevation_m)(xy[:,[1,0]])
    earth=config['earth_field']
    receiver=magnetics.receivers.Point(receiver_locations,components=list(components))
    source=magnetics.sources.UniformBackgroundField(receiver_list=[receiver],amplitude=earth['intensity_nt'],
        inclination=earth['inclination_deg'],declination=earth['declination_deg'])
    survey=magnetics.survey.Survey(source)
    values=np.zeros((len(receiver_locations),len(components)))
    for layer in load_geology_definition(config).layers:
        if np.any(layer.remanent_magnetization_enu_am):
            raise NotImplementedError('Exterior remanence requires vector layer model')
        if layer.susceptibility_si==0.:continue
        simulation=magnetics.simulation.SimulationEquivalentSourceLayer(mesh,
            cell_z_top=surface-layer.top_depth_m,cell_z_bottom=surface-layer.bottom_depth_m,
            active_cells=active,survey=survey,chiMap=maps.IdentityMap(nP=len(surface)),
            store_sensitivities='forward_only',engine='choclo')
        values+=np.asarray(simulation.dpred(np.full(len(surface),layer.susceptibility_si))).reshape(values.shape)
    return values,dict(exterior_columns=len(surface),growth=growth,inner_cell_m=inner_cell_m,padding_m=padding_m)


def local_ore_contrast_field(config,terrain,receiver_locations,cell_m,components=("bx","by","bz"),exact_sphere=False):
    """Single-body local voxel refinement against the same layered host.

    Add this susceptibility *contrast* to an independently integrated full host.
    It avoids refining hundreds of square kilometres just to resolve one body.
    Multiple/overlapping bodies retain the existing 3D geological backend.
    """
    from discretize import TensorMesh
    from simpeg import maps
    from simpeg.potential_fields import magnetics
    from scipy.interpolate import RegularGridInterpolator
    from .geology import load_geology_definition,ore_body_mask
    bodies=ore_bodies_from_config(config)
    if len(bodies)!=1:raise ValueError('Local contrast diagnostic requires one body')
    body=bodies[0]
    if np.any(body.remanent_magnetization_enu_am):raise NotImplementedError('Use vector 3D backend for remanence')
    if exact_sphere and body.shape=='sphere' and np.allclose(body.semi_axes_m,body.semi_axes_m[0]):
        r=float(body.semi_axes_m[0]);x,y,z=body.center_enu_m
        # Bilinear DEM extrema over an enclosing grid rectangle bound every
        # surface height above the body. Only a single homogeneous host layer
        # permits the closed form; otherwise retain the voxel integral.
        ix=np.flatnonzero((terrain.x_m>=x-r)&(terrain.x_m<=x+r))
        iy=np.flatnonzero((terrain.y_m>=y-r)&(terrain.y_m<=y+r))
        if len(ix) and len(iy):
            patch=terrain.elevation_m[max(0,iy[0]-1):iy[-1]+2,max(0,ix[0]-1):ix[-1]+2]
            low=float(patch.min()-z-r);high=float(patch.max()-z+r)
            definition=load_geology_definition(config)
            for layer in definition.layers:
                if low>=layer.top_depth_m and high<layer.bottom_depth_m and not np.any(layer.remanent_magnetization_enu_am):
                    displacement=np.asarray(receiver_locations)-body.center_enu_m
                    distance=np.linalg.norm(displacement,axis=1)
                    if np.any(distance<=r):break
                    volume=4*np.pi*r**3/3
                    moment=(body.susceptibility_si-layer.susceptibility_si)*background_field_enu_nt(config)*1e-9/MU0*volume
                    unit=displacement/distance[:,None]
                    field=100*(3*unit*(unit@moment)[:,None]-moment)/distance[:,None]**3
                    if tuple(components)!=("bx","by","bz"):raise ValueError('Exact sphere supports vector components')
                    return field,dict(method='exact_uniform_sphere_exterior',body_volume_m3=volume,
                        displaced_host_susceptibility_si=layer.susceptibility_si,body_id=body.id,
                        assumption='Prescribed induced magnetization, same as SimPEG integral model; no self-demagnetization correction.')
    if cell_m<=0:raise ValueError('Voxel size must be positive')
    radius=float(np.max(body.semi_axes_m) if body.shape in ('sphere','ellipsoid') else np.linalg.norm(body.semi_axes_m))
    count=int(np.ceil(2*radius/cell_m));width=2*radius/count
    mesh=TensorMesh([np.full(count,width)]*3,x0=body.center_enu_m-radius)
    centers=mesh.cell_centers;active=ore_body_mask(centers,body);centers=centers[active]
    surface=RegularGridInterpolator((terrain.y_m,terrain.x_m),terrain.elevation_m)(centers[:,[1,0]])
    depth=surface-centers[:,2];host=np.zeros(len(centers))
    for layer in load_geology_definition(config).layers:
        if np.any(layer.remanent_magnetization_enu_am):raise NotImplementedError('Use vector backend for host remanence')
        inside=(depth>=layer.top_depth_m)&(depth<layer.bottom_depth_m)
        host[inside]=layer.susceptibility_si
    contrast=body.susceptibility_si-host
    earth=config['earth_field']
    receiver=magnetics.receivers.Point(receiver_locations,components=list(components))
    source=magnetics.sources.UniformBackgroundField(receiver_list=[receiver],amplitude=earth['intensity_nt'],
        inclination=earth['inclination_deg'],declination=earth['declination_deg'])
    sim=magnetics.simulation.Simulation3DIntegral(mesh=mesh,active_cells=active,
        survey=magnetics.survey.Survey(source),chiMap=maps.IdentityMap(nP=len(contrast)),
        store_sensitivities='forward_only',engine='choclo')
    field=np.asarray(sim.dpred(contrast)).reshape(len(receiver_locations),len(components))
    return field,dict(requested_cell_m=cell_m,actual_cell_m=width,active_cells=int(active.sum()),
        voxel_body_volume_m3=float(active.sum()*width**3),body_id=body.id)


def _simpeg_layered_local_field(config,terrain,x,y,z):
    """Finite layered host plus a resolved local ore contrast; same integral physics."""
    from .terrain import load_terrain
    from .geology import load_geology_definition
    xx,yy,zz=np.meshgrid(x,y,z,indexing='xy')
    points=np.c_[xx.ravel(),yy.ravel(),zz.ravel()]
    surface=load_terrain(dict(config,terrain=config['geology']['forward_terrain']))
    grid=config['geology']['grid']
    bounds=(float(x[0]),float(x[-1]),float(y[0]),float(y[-1]))
    host,host_info=layered_exterior_field(config,surface,points,bounds,grid['forward_padding_m'],
        inner_cell_m=grid['host_column_cell_m'],growth=grid['host_column_growth'],include_core=True)
    ore,ore_info=local_ore_contrast_field(config,terrain,points,grid['ore_cell_m'],exact_sphere=True)
    field=host+ore;main=background_field_enu_nt(config)
    def arrange(a):return a.reshape((y.size,x.size,z.size)).transpose(2,0,1)
    definition=load_geology_definition(config)
    return MagneticFieldVolume(x_m=x,y_m=y,z_m=z,
        bx_anom_nt=arrange(field[:,0]),by_anom_nt=arrange(field[:,1]),bz_anom_nt=arrange(field[:,2]),
        tmi_anom_nt=arrange(field@(main/np.linalg.norm(main))),background_field_world_nt=main,
        background_intensity_gradient_nt_per_m=background_intensity_gradient_enu_nt_per_m(config),
        backend='simpeg_layered_local',metadata=dict(host=host_info,ore=ore_info,interpolation_method='cubic',
            physical_model='Finite synthetic magnetic layers; zero susceptibility outside specified geological volume.',
            geology=dict(definition_id=definition.id,base_depth_m=definition.base_depth_m,source_sha256=definition.source_sha256),
            receiver_count=len(points),magnetization_model='scalar',
            reference='Host integrated once; ore voxels contain susceptibility contrast against displaced host.'))


def _simpeg_field(
    config: dict[str, Any],
    terrain: TerrainModel,
    x: np.ndarray,
    y: np.ndarray,
    z: np.ndarray,
) -> MagneticFieldVolume:
    from simpeg import maps
    from simpeg.potential_fields import magnetics

    field_cfg = config["field_volume"]
    horizontal_step = min(
        float(field_cfg["x_range_m"][2]),
        float(field_cfg["y_range_m"][2]),
    )
    cell_size = max(3.0, horizontal_step)
    bodies = ore_bodies_from_config(config)
    x_min, x_max = float(x[0]), float(x[-1])
    y_min, y_max = float(y[0]), float(y[-1])
    forward_terrain=None
    if config.get('geology',{}).get('forward_terrain'):
        from .terrain import load_terrain
        forward_terrain=load_terrain(dict(config,terrain=config['geology']['forward_terrain']))
    geology = build_geological_model(
        config,
        terrain,
        bodies,
        x_bounds_m=(x_min, x_max),
        y_bounds_m=(y_min, y_max),
        default_cell_size_m=cell_size,
        forward_terrain=forward_terrain,
    )
    mesh = geology.mesh
    active = geology.active_cells

    xx, yy, zz = np.meshgrid(x, y, z, indexing="xy")
    receiver_locations = np.column_stack([xx.ravel(), yy.ravel(), zz.ravel()])
    components = ["bx", "by", "bz", "tmi"]
    receivers = magnetics.receivers.Point(receiver_locations, components=components)
    earth = config["earth_field"]
    source = magnetics.sources.UniformBackgroundField(
        receiver_list=[receivers],
        amplitude=float(earth["intensity_nt"]),
        inclination=float(earth["inclination_deg"]),
        declination=float(earth["declination_deg"]),
    )
    survey = magnetics.survey.Survey(source)
    has_remanence = geology.has_remanence
    if has_remanence:
        background = background_field_enu_nt(config)
        unit_field = background / max(float(np.linalg.norm(background)), 1e-12)
        inducing_h_am = float(earth["intensity_nt"]) * 1e-9 / MU0
        effective_susceptibility = (
            geology.susceptibility_si[:, None] * unit_field[None, :]
            + geology.remanent_magnetization_enu_am / max(inducing_h_am, 1e-12)
        )
        model = np.concatenate(
            [effective_susceptibility[:, axis] for axis in range(3)]
        )
        model_type = "vector"
    else:
        model = geology.susceptibility_si
        model_type = "scalar"
    simulation = magnetics.simulation.Simulation3DIntegral(
        survey=survey,
        mesh=mesh,
        chiMap=maps.IdentityMap(nP=int(model.size)),
        active_cells=active,
        model_type=model_type,
        store_sensitivities="forward_only",
        engine=str(field_cfg.get("simpeg_engine", "choclo")),
    )
    predicted = np.asarray(simulation.dpred(model), dtype=float)
    values = predicted.reshape(receiver_locations.shape[0], len(components))

    def arrange(component_values: np.ndarray) -> np.ndarray:
        return component_values.reshape((y.size, x.size, z.size)).transpose(2, 0, 1)

    background = background_field_enu_nt(config)
    return MagneticFieldVolume(
        x_m=x,
        y_m=y,
        z_m=z,
        bx_anom_nt=arrange(values[:, 0]),
        by_anom_nt=arrange(values[:, 1]),
        bz_anom_nt=arrange(values[:, 2]),
        tmi_anom_nt=arrange(values[:, 3]),
        background_field_world_nt=background,
        backend="simpeg_3d_integral",
        background_intensity_gradient_nt_per_m=background_intensity_gradient_enu_nt_per_m(
            config
        ),
        metadata={
            "mesh_cells": int(mesh.n_cells),
            "active_cells": int(active.sum()),
            "receiver_count": int(receiver_locations.shape[0]),
            "geology": geology.summary,
            "magnetization_model": model_type,
        },
    )


def _cache_key(config: dict[str, Any], terrain: TerrainModel, backend: str) -> str:
    terrain_digest = hashlib.sha256(
        np.asarray(terrain.elevation_m, dtype=np.float32).tobytes(order="C")
    ).hexdigest()
    payload = {
        "cache_schema": 5,
        "earth_field": config["earth_field"],
        "ore_bodies": config["ore_bodies"],
        "geology": geology_cache_payload(config),
        "field_volume": config["field_volume"],
        "terrain_source": terrain.source_name,
        "terrain_shape": terrain.elevation_m.shape,
        "terrain_minmax": [
            float(np.nanmin(terrain.elevation_m)),
            float(np.nanmax(terrain.elevation_m)),
        ],
        "terrain_elevation_sha256": terrain_digest,
        "terrain_x_sha256": hashlib.sha256(np.asarray(terrain.x_m).tobytes()).hexdigest(),
        "terrain_y_sha256": hashlib.sha256(np.asarray(terrain.y_m).tobytes()).hexdigest(),
        "terrain_coordinate_metadata": terrain.metadata,
        "forward_terrain_config": config.get('geology',{}).get('forward_terrain'),
        "backend": backend,
    }
    forward=config.get('geology',{}).get('forward_terrain')
    if forward:
        from .config import resolve_project_path
        path=resolve_project_path(config,forward['path'])
        payload['forward_dem_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:16]


def build_field_volume(
    config: dict[str, Any],
    terrain: TerrainModel,
    backend_override: str | None = None,
    force_rebuild: bool = False,
) -> MagneticFieldVolume:
    field_cfg = config["field_volume"]
    backend = backend_override or str(field_cfg.get("backend", "simpeg"))
    x = axis_from_range(field_cfg["x_range_m"])
    y = axis_from_range(field_cfg["y_range_m"])
    z = axis_from_range(field_cfg["z_range_m"])
    key = _cache_key(config, terrain, backend)
    project_root = Path(config["_project_root"])
    cache_path = project_root / "data" / "cache" / f"field_{key}.npz"
    if bool(field_cfg.get("cache", True)) and cache_path.exists() and not force_rebuild:
        return MagneticFieldVolume.load_npz(cache_path, metadata={"cache_key": key, "cached": True})

    if backend == 'simpeg_layered_local':
        volume = _simpeg_layered_local_field(config,terrain,x,y,z)
    elif backend == "simpeg":
        volume = _simpeg_field(config, terrain, x, y, z)
    elif backend in {"analytic", "analytic_dipole"}:
        volume = _analytic_field(config, terrain, x, y, z)
    else:
        raise ValueError(f"Unknown magnetic backend: {backend}")

    volume.metadata.update({"cache_key": key, "cached": False})
    if bool(field_cfg.get("cache", True)):
        volume.save_npz(cache_path)
    return volume
