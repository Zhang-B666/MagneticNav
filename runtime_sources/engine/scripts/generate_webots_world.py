from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from guide_map.config import PROJECT_ROOT, load_config
from guide_map.terrain import conservative_collision_grid, load_terrain
from guide_map.drone import resolve_initial_position


def _numbers(values: np.ndarray, per_line: int = 10) -> str:
    flat = np.asarray(values, dtype=float).ravel(order="C")
    rows = []
    for start in range(0, flat.size, per_line):
        rows.append("        " + " ".join(f"{value:.6f}" for value in flat[start : start + per_line]))
    return "\n".join(rows)


def _magnetometer_visuals(config: dict) -> str:
    sensors = config.get("magnetometers") or [config.get("magnetometer", {})]
    nodes: list[str] = []
    levers = [
        np.asarray(sensor.get("lever_arm_body_m", [0.0, 0.0, 0.0]), dtype=float)
        for sensor in sensors
    ]
    if len(levers) >= 2 and all(
        abs(float(item[0] - levers[0][0])) < 1e-6
        and abs(float(item[2] - levers[0][2])) < 1e-6
        for item in levers
    ):
        y_min = min(float(item[1]) for item in levers)
        y_max = max(float(item[1]) for item in levers)
        nodes.append(
            f'''    Pose {{
      translation {levers[0][0]:.6f} {0.5 * (y_min + y_max):.6f} {levers[0][2]:.6f}
      children [
        Shape {{
          appearance PBRAppearance {{ baseColor 0.95 0.55 0.05 roughness 0.45 metalness 0.2 }}
          geometry Box {{ size 0.025 {max(y_max - y_min, 0.08):.6f} 0.025 }}
        }}
      ]
    }}'''
        )
    colors = ((0.05, 0.80, 0.75), (0.95, 0.55, 0.05), (0.65, 0.35, 0.95))
    for index, (sensor, lever) in enumerate(zip(sensors, levers)):
        color = colors[index % len(colors)]
        sensor_id = str(sensor.get("sensor_id", f"mag_{index}"))
        nodes.append(
            f'''    Pose {{
      translation {lever[0]:.6f} {lever[1]:.6f} {lever[2]:.6f}
      children [
        Shape {{
          appearance PBRAppearance {{
            baseColor {color[0]:.3f} {color[1]:.3f} {color[2]:.3f}
            emissiveColor {0.12 * color[0]:.3f} {0.12 * color[1]:.3f} {0.12 * color[2]:.3f}
            roughness 0.25
          }}
          geometry Sphere {{ radius 0.045 subdivision 2 }}
        }}
      ]
    }} # {sensor_id}'''
        )
    return "\n".join(nodes)


def build_world(
    config_path: str | Path,
    output_path: Path,
    basic_timestep_ms: int | None = None,
) -> Path:
    config = load_config(config_path)
    terrain = load_terrain(config)
    drone_cfg = config["drone"]
    if basic_timestep_ms is None:
        basic_timestep_ms = int(drone_cfg.get("webots_basic_timestep_ms", 8))
    if basic_timestep_ms not in (8, 16, 32):
        raise ValueError("webots basic timestep must be one of 8, 16 or 32 ms")
    sgp_cfg = config.get("sgp", {})
    initial = resolve_initial_position(drone_cfg, terrain)
    ground = terrain.height_at(float(initial[0]), float(initial[1]))
    if not np.isfinite(ground):
        raise ValueError("无人机初始位置超出DEM范围")
    if str(drone_cfg.get("initial_altitude_mode", "absolute")).lower() != "agl":
        initial[2] = ground + float(sgp_cfg.get("reference_agl_m", 30.0))
    launch_pad_height_m = float(drone_cfg.get("launch_pad_height_m", 1.5))
    # A tall pad can contain the legacy ground+30 spawn before the controller
    # performs its reset. Never initialize an airframe inside contact geometry.
    initial[2] = max(float(initial[2]), ground + launch_pad_height_m + 0.07)

    dx = float(np.mean(np.diff(terrain.x_m)))
    dy = float(np.mean(np.diff(terrain.y_m)))
    x0 = float(terrain.x_m[0])
    y0 = float(terrain.y_m[0])
    width = float(terrain.x_m[-1] - terrain.x_m[0] + dx)
    depth = float(terrain.y_m[-1] - terrain.y_m[0] + dy)
    terrain_floor = float(np.nanmin(terrain.elevation_m)) - 8.0
    center_x = 0.5 * float(terrain.x_m[0] + terrain.x_m[-1])
    center_y = 0.5 * float(terrain.y_m[0] + terrain.y_m[-1])
    view_z = float(np.nanmax(terrain.elevation_m)) + 230.0
    heights = _numbers(terrain.elevation_m)
    collision_x, collision_y, collision_z, collision_metadata = conservative_collision_grid(
        terrain,
        max_points_per_axis=int(config["terrain"].get("collision_points_per_axis", 21)),
    )
    collision_heights = _numbers(collision_z)
    collision_dx = float(np.mean(np.diff(collision_x)))
    collision_dy = float(np.mean(np.diff(collision_y)))
    magnetometer_visuals = _magnetometer_visuals(config)

    world = f'''#VRML_SIM R2025a utf8

EXTERNPROTO "webots://projects/robots/dji/mavic/protos/Mavic2Pro.proto"

WorldInfo {{
  info [
    "GUIDE MAP Windows-native magnetic UAV research world"
    "Terrain: {terrain.source_name}"
    "Coordinates: local ENU metres; magnetic truth is supplied by SimPEG"
    "Collision DEM: {collision_x.size}x{collision_y.size}, conservative offset {collision_metadata['vertical_offset_m']:.3f} m"
  ]
  title "GUIDE MAP - Webots High Fidelity Magnetic Survey"
  basicTimeStep {basic_timestep_ms}
  coordinateSystem "ENU"
  defaultDamping Damping {{
    linear 0.5
    angular 0.5
  }}
}}
Viewpoint {{
  orientation 0.3399 0.8951 0.2888 1.222
  position {center_x - 265.0:.3f} {center_y - 285.0:.3f} {view_z:.3f}
  near 0.2
  follow "磁航无人机 / DJI Mavic 2 Pro"
  followSmoothness 0.12
}}
Background {{ skyColor [ 0.42 0.58 0.72 ] }}
DirectionalLight {{
  direction -0.45 -0.25 -1
  intensity 2.2
  ambientIntensity 0.55
}}

DEF GUIDE_TERRAIN Solid {{
  translation {x0:.6f} {y0:.6f} 0
  children [
    Shape {{
      appearance PBRAppearance {{
        baseColor 0.31 0.39 0.22
        roughness 0.92
        metalness 0
      }}
      geometry DEF GUIDE_DEM ElevationGrid {{
        height [
{heights}
        ]
        xDimension {terrain.x_m.size}
        xSpacing {dx:.6f}
        yDimension {terrain.y_m.size}
        ySpacing {dy:.6f}
      }}
    }}
  ]
  name "真实DEM地形 / {terrain.source_name}"
  boundingObject DEF GUIDE_COLLISION_DEM ElevationGrid {{
    height [
{collision_heights}
    ]
    xDimension {collision_x.size}
    xSpacing {collision_dx:.6f}
    yDimension {collision_y.size}
    ySpacing {collision_dy:.6f}
  }}
  locked TRUE
}}

DEF GUIDE_BASE Solid {{
  translation {center_x:.6f} {center_y:.6f} {terrain_floor - 2.5:.6f}
  children [
    Shape {{
      appearance PBRAppearance {{ baseColor 0.16 0.14 0.11 roughness 1 metalness 0 }}
      geometry DEF GUIDE_BASE_BOX Box {{ size {width:.3f} {depth:.3f} 5 }}
    }}
  ]
  name "地形基底"
  boundingObject Box {{ size {width:.3f} {depth:.3f} 5 }}
  locked TRUE
}}

DEF GUIDE_PAD Solid {{
  translation {initial[0]:.6f} {initial[1]:.6f} {ground + 0.5 * launch_pad_height_m:.6f}
  children [
    Shape {{
      appearance PBRAppearance {{ baseColor 0.22 0.25 0.27 roughness 0.78 metalness 0.05 }}
      geometry DEF LAUNCH_PAD Box {{ size 4 4 {launch_pad_height_m:.3f} }}
    }}
  ]
  name "无人机水平起降台"
  boundingObject USE LAUNCH_PAD
  locked TRUE
}}

Mavic2Pro {{
  translation {initial[0]:.6f} {initial[1]:.6f} {initial[2]:.6f}
  name "磁航无人机 / DJI Mavic 2 Pro"
  controller "magnetic_uav"
  supervisor TRUE
  synchronization TRUE
  bodySlot [
{magnetometer_visuals}
  ]
  # This experiment does not use an optical camera.  Keeping the slot empty
  # avoids a misleading black camera overlay in the Webots 3-D window.
  cameraSlot []
}}
'''
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(world, encoding="utf-8")
    print(f"Webots world generated: {output_path}")
    print(f"Terrain grid: {terrain.x_m.size} x {terrain.y_m.size}; initial ENU: {initial.tolist()}")
    print(
        "Collision grid: "
        f"{collision_x.size} x {collision_y.size}; "
        f"minimum conservative margin={collision_metadata['minimum_margin_m']:.3f} m; "
        f"maximum overestimate={collision_metadata['maximum_overestimate_m']:.3f} m"
    )
    return output_path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", required=True, help="Path to a task scenario")
    parser.add_argument("--output", required=True, help="Path of the generated Webots world")
    parser.add_argument("--basic-timestep-ms", type=int, choices=[8, 16, 32])
    args = parser.parse_args()
    output = Path(args.output)
    if not output.is_absolute():
        output = (PROJECT_ROOT / output).resolve()
    build_world(args.config, output, basic_timestep_ms=args.basic_timestep_ms)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
