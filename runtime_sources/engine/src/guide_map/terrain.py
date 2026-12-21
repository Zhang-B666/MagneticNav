from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
from scipy.interpolate import RegularGridInterpolator

from .config import resolve_project_path
from .models import TerrainModel


def conservative_collision_grid(
    terrain: TerrainModel,
    max_points_per_axis: int = 21,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict[str, float]]:
    """Return a coarse collision DEM that never undercuts the loaded DEM grid.

    Rendering, magnetic forward modelling and the common terrain-safety layer
    continue to use the full terrain.  Only Webots contact geometry uses this
    conservative approximation, avoiding thousands of unnecessary collision
    triangles while the aircraft is tens of metres above ground.
    """

    count = max(3, int(max_points_per_axis))
    nx = min(count, int(terrain.x_m.size))
    ny = min(count, int(terrain.y_m.size))
    x = np.linspace(float(terrain.x_m[0]), float(terrain.x_m[-1]), nx)
    y = np.linspace(float(terrain.y_m[0]), float(terrain.y_m[-1]), ny)
    source = RegularGridInterpolator(
        (terrain.y_m, terrain.x_m),
        terrain.elevation_m,
        bounds_error=False,
        fill_value=None,
    )
    xx, yy = np.meshgrid(x, y)
    coarse = source(np.column_stack((yy.ravel(), xx.ravel()))).reshape(ny, nx)

    # Raise the complete coarse surface by the largest interpolation deficit
    # observed on the authoritative terrain grid.  Contact geometry is thus
    # conservative: it may be slightly high, but is never lower at a DEM node.
    coarse_interpolator = RegularGridInterpolator(
        (y, x), coarse, bounds_error=False, fill_value=None
    )
    full_xx, full_yy = np.meshgrid(terrain.x_m, terrain.y_m)
    reconstructed = coarse_interpolator(
        np.column_stack((full_yy.ravel(), full_xx.ravel()))
    ).reshape(terrain.elevation_m.shape)
    offset_m = max(
        0.0,
        float(np.nanmax(np.asarray(terrain.elevation_m) - reconstructed)),
    ) + 0.05
    collision = coarse + offset_m
    reconstructed_conservative = reconstructed + offset_m
    return x, y, collision, {
        "vertical_offset_m": float(offset_m),
        "minimum_margin_m": float(
            np.nanmin(reconstructed_conservative - terrain.elevation_m)
        ),
        "maximum_overestimate_m": float(
            np.nanmax(reconstructed_conservative - terrain.elevation_m)
        ),
    }


def _resample_grid(
    x: np.ndarray,
    y: np.ndarray,
    elevation: np.ndarray,
    max_points: int,
    target_points: int | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    requested = int(target_points) if target_points is not None else max(x.size, y.size)
    nx = min(max_points, max(x.size, requested))
    ny = min(max_points, max(y.size, requested))
    if x.size == nx and y.size == ny:
        return x, y, elevation
    new_x = np.linspace(float(x[0]), float(x[-1]), nx)
    new_y = np.linspace(float(y[0]), float(y[-1]), ny)
    xx, yy = np.meshgrid(new_x, new_y)
    interpolator = RegularGridInterpolator((y, x), elevation, bounds_error=False, fill_value=np.nan)
    new_elevation = interpolator(np.column_stack([yy.ravel(), xx.ravel()])).reshape(ny, nx)
    return new_x, new_y, new_elevation


def synthetic_terrain(config: dict[str, Any]) -> TerrainModel:
    terrain_cfg = config["terrain"]
    x_limits = terrain_cfg.get("x_range_m", [-60.0, 60.0])
    y_limits = terrain_cfg.get("y_range_m", [-60.0, 60.0])
    count = int(terrain_cfg.get("points_per_axis", 61))
    x = np.linspace(*x_limits, count)
    y = np.linspace(*y_limits, count)
    xx, yy = np.meshgrid(x, y)
    elevation = (
        4.5 * np.exp(-((xx + 24.0) ** 2 + (yy - 12.0) ** 2) / 900.0)
        + 3.0 * np.exp(-((xx - 28.0) ** 2 + (yy + 22.0) ** 2) / 650.0)
        + 1.2 * np.sin(xx / 18.0) * np.cos(yy / 25.0)
    )
    elevation -= float(np.nanmin(elevation))
    return TerrainModel(
        x_m=x,
        y_m=y,
        elevation_m=elevation,
        source_name="合成起伏地形（演示）",
        metadata={"is_real": False, "provider": "synthetic"},
    )


def load_npz_terrain(config: dict[str, Any], path: Path) -> TerrainModel:
    with np.load(path, allow_pickle=False) as data:
        x = np.asarray(data["x_m"], dtype=float)
        y = np.asarray(data["y_m"], dtype=float)
        elevation = np.asarray(data["elevation_m"], dtype=float)
        source_name = str(data["source_name"].item()) if "source_name" in data else "真实DEM子区"
        crs_wkt = str(data["crs_wkt"].item()) if "crs_wkt" in data else "LOCAL_ENU"
        source_bounds = data["source_bounds"].tolist() if "source_bounds" in data else None
        texture_rgb = np.asarray(data["texture_rgb"], dtype=np.uint8) if "texture_rgb" in data else None
        coordinate_version = str(data['coordinate_version'].item()) if 'coordinate_version' in data else 'legacy_local'
    if '3857' in crs_wkt and coordinate_version != 'local_metric_v4':
        raise ValueError('Legacy translated Web Mercator NPZ must be rebuilt from the source DEM')
    max_points = int(config["terrain"].get("max_points_per_axis", 81))
    target_points = config["terrain"].get("display_points_per_axis")
    x, y, elevation = _resample_grid(x, y, elevation, max_points, target_points)
    return TerrainModel(
        x_m=x,
        y_m=y,
        elevation_m=elevation,
        source_name=source_name,
        crs_wkt=crs_wkt,
        source_path=path,
        texture_rgb=texture_rgb,
        metadata={
            "is_real": config['terrain'].get('is_real',True),
            "provider": "npz",
            "source_bounds": source_bounds,
            "provenance": config['terrain'].get('provenance',"PyVista Ruapehu crater DEM example"),
            "native_spacing_m": float(np.median(np.diff(x))),
            "coordinate_version": coordinate_version,
        },
    )


def _project_dem_to_metric_grid(path: Path, settings: dict[str, Any]):
    """E1: metric projected DEM with explicit immutable horizontal/vertical datum."""
    import rasterio
    from rasterio.warp import calculate_default_transform, reproject, Resampling, transform
    with rasterio.open(path) as dataset:
        if dataset.crs is None:raise ValueError('Georeferenced terrain requires a source CRS')
        center=settings.get('center_lonlat')
        if center is None:
            cx=(dataset.bounds.left+dataset.bounds.right)/2;cy=(dataset.bounds.bottom+dataset.bounds.top)/2
            lon,lat=transform(dataset.crs,'EPSG:4326',[cx],[cy]);center=[lon[0],lat[0]]
        lon,lat=center
        zone=min(60,max(1,int((lon+180)//6)+1))
        crs=rasterio.crs.CRS.from_user_input(settings.get('metric_crs',f'EPSG:{32600+zone if lat>=0 else 32700+zone}'))
        affine,width,height=calculate_default_transform(dataset.crs,crs,dataset.width,dataset.height,*dataset.bounds,
                                                        resolution=settings.get('metric_resolution_m'))
        elevation=np.full((height,width),np.nan)
        reproject(source=rasterio.band(dataset,1),destination=elevation,src_transform=dataset.transform,
            src_crs=dataset.crs,src_nodata=dataset.nodata,dst_transform=affine,dst_crs=crs,
            dst_nodata=np.nan,resampling=Resampling.bilinear)
        x=affine.c+(np.arange(width)+.5)*affine.a
        y=affine.f+(np.arange(height)+.5)*affine.e
        ox,oy=transform('EPSG:4326',crs,[lon],[lat]);origin=settings.get('projected_origin',[ox[0],oy[0]])
        original_crs=dataset.crs.to_wkt()
    if y[0]>y[-1]:y=y[::-1];elevation=elevation[::-1]
    x=x-origin[0];y=y-origin[1]
    # Default anchor is source elevation at the fixed geographic centre,
    # never the minimum of a changing crop.
    reference=settings.get('elevation_reference_m')
    if reference is None:
        reference=float(RegularGridInterpolator((y,x),elevation)([[0.,0.]])[0])
    if not np.isfinite(reference):raise ValueError('Missing elevation at fixed vertical datum')
    elevation=elevation-reference
    bounds=settings.get('local_bounds_m')
    if bounds is not None:
        xmin,xmax,ymin,ymax=map(float,bounds)
        if x[0]>xmin or x[-1]<xmax or y[0]>ymin or y[-1]<ymax:
            raise ValueError('Source DEM does not cover requested local metric bounds')
        sx=(x>=xmin)&(x<=xmax);sy=(y>=ymin)&(y<=ymax)
        # Include one bracketing pixel; exact central lattice is interpolated.
        ix=np.flatnonzero(sx);iy=np.flatnonzero(sy)
        ix=np.arange(max(0,ix[0]-1),min(len(x),ix[-1]+2));iy=np.arange(max(0,iy[0]-1),min(len(y),iy[-1]+2))
        elevation=elevation[np.ix_(iy,ix)];x=x[ix];y=y[iy]
    metadata=dict(coordinate_version='local_metric_v4',source_crs=original_crs,metric_crs=crs.to_wkt(),
                  projected_origin=list(origin),center_lonlat=list(center),elevation_reference_m=reference,
                  native_spacing_m=float(abs(affine.a)))
    return x,y,elevation,metadata


def load_geotiff_terrain(config: dict[str, Any], path: Path) -> TerrainModel:
    terrain_cfg = config['terrain']
    x,y,elevation,metadata=_project_dem_to_metric_grid(path,terrain_cfg)
    x, y, elevation = _resample_grid(
        x,
        y,
        elevation,
        int(terrain_cfg.get("max_points_per_axis", 81)),
    )
    return TerrainModel(
        x_m=x,
        y_m=y,
        elevation_m=elevation,
        source_name=str(terrain_cfg.get("display_name", f"数字高程地形：{path.name}")),
        crs_wkt=metadata['metric_crs'],
        source_path=path,
        metadata={
            "is_real": True,
            "provider": "geotiff",
            **metadata,
            "provenance": terrain_cfg.get("provenance"),
            "source_url": terrain_cfg.get("source_url"),
            "license": terrain_cfg.get("license"),
        },
    )


def load_terrain(config: dict[str, Any]) -> TerrainModel:
    terrain_cfg = config["terrain"]
    provider = terrain_cfg.get("provider", "synthetic")
    if provider == "synthetic":
        return synthetic_terrain(config)

    if provider in {"npz", "geotiff"}:
        path = resolve_project_path(config, terrain_cfg["path"])
        if path.exists():
            if provider == "npz":
                return load_npz_terrain(config, path)
            return load_geotiff_terrain(config, path)
        if terrain_cfg.get("fallback_provider") == "synthetic":
            terrain = synthetic_terrain(config)
            metadata = dict(terrain.metadata)
            metadata["fallback_reason"] = f"找不到地形文件：{path}"
            return TerrainModel(
                x_m=terrain.x_m,
                y_m=terrain.y_m,
                elevation_m=terrain.elevation_m,
                source_name="合成地形（真实DEM尚未下载）",
                metadata=metadata,
            )
        raise FileNotFoundError(path)

    raise ValueError(f"Unsupported terrain provider: {provider}")


def prepare_pyvista_crater_asset(output_path: Path) -> Path:
    """Download a real Ruapehu DEM and store a compact local ENU subset."""
    from pyvista import examples

    dataset = examples.download_crater_topo()
    dims = tuple(int(value) for value in dataset.dimensions)
    scalar_name = dataset.active_scalars_name
    if not scalar_name:
        raise RuntimeError("Downloaded terrain dataset has no active elevation scalar")
    values = np.asarray(dataset.point_data[scalar_name], dtype=float)
    elevation_full = values.reshape(dims, order="F")[:, :, 0].T

    # A physically scaled 240 m x 240 m summit subarea at the native 15 m spacing.
    # The previous 9x9 crop hid most landform detail; 17x17 preserves a readable
    # ridge/crater shape while keeping the SimPEG and kinematic demos lightweight.
    # Select a rugged, data-rich crater-wall window instead of the nearly
    # planar raster centre. Indices refer to the published 1400x1200 DEM.
    center_x, center_y = 757, 469
    half = 8
    x_slice = slice(center_x - half, center_x + half + 1)
    y_slice = slice(center_y - half, center_y + half + 1)
    elevation = elevation_full[y_slice, x_slice]
    spacing_x, spacing_y = float(dataset.spacing[0]), float(dataset.spacing[1])
    projected_x = float(dataset.origin[0]) + np.arange(center_x - half, center_x + half + 1) * spacing_x
    projected_y = float(dataset.origin[1]) + np.arange(center_y - half, center_y + half + 1) * spacing_y
    x = np.arange(elevation.shape[1], dtype=float) * spacing_x
    y = np.arange(elevation.shape[0], dtype=float) * spacing_y
    x -= 0.5 * (x[0] + x[-1])
    y -= 0.5 * (y[0] + y[-1])
    elevation -= float(np.nanmin(elevation))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        output_path,
        x_m=x,
        y_m=y,
        elevation_m=elevation,
        source_name=np.asarray("鲁阿佩胡火山口真实DEM子区"),
        crs_wkt=np.asarray("NZTM2000 source; converted to local ENU"),
        source_bounds=np.asarray(
            [projected_x[0], projected_x[-1], projected_y[0], projected_y[-1]],
            dtype=float,
        ),
    )
    return output_path
