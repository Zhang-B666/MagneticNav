"""User-defined ore outlines, in local XY before rotation and scaling."""
from dataclasses import replace
import hashlib
from pathlib import Path

import numpy as np

DIGEST = hashlib.sha256(Path(__file__).read_bytes()).digest()
SHAPES = ('ellipsoid', 'prism', 'cylinder', 'polygon')


def _intersects(a, b, c, d):
    def side(p, q, r):
        t = (q[0]-p[0])*(r[1]-p[1]) - (q[1]-p[1])*(r[0]-p[0])
        return 0 if abs(t) < 1e-10 else (1 if t > 0 else -1)

    if any(max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i])
           for i in (0, 1)):
        return False
    return side(a, b, c)*side(a, b, d) <= 0 and side(c, d, a)*side(c, d, b) <= 0


def geometry(item, finite):
    shape = item.get('shape', 'ellipsoid')
    if shape not in SHAPES:
        raise ValueError('可选椭球、长方体、椭圆柱或自定义轮廓')
    if shape != 'polygon':
        return dict(shape=shape)
    points = item.get('outline_xy')
    if not isinstance(points, list) or not 3 <= len(points) <= 64:
        raise ValueError('自定义磁体需要 3 至 64 个轮廓顶点')
    if any(not isinstance(p, list) or len(p) != 2 for p in points):
        raise ValueError('每个轮廓顶点需要两个坐标')
    pts = [[finite(v, '轮廓坐标', -.5, .5) for v in p] for p in points]
    n = len(pts)
    edges = list(zip(pts, pts[1:]+pts[:1]))
    for i, (a, b) in enumerate(edges):
        if abs(a[0]-b[0])+abs(a[1]-b[1]) < 1e-6:
            raise ValueError('相邻顶点重合，请分开或删除一个顶点')
        for j in range(i+2, n):
            if not (i == 0 and j == n-1) and _intersects(a, b, *edges[j]):
                raise ValueError('磁体轮廓不能交叉或重叠，请调整顶点')
    if abs(sum(a[0]*b[1]-a[1]*b[0] for a, b in edges)) < 1e-5:
        raise ValueError('磁体轮廓过窄，请增加面积')
    return dict(shape=shape, outline_xy=pts)


def _polygon_cells(points, body, outline):
    """Even-odd inclusion with closed boundaries for concave simple polygons."""
    from scipy.spatial.transform import Rotation

    xy = np.asarray(outline, dtype=float)
    xy = (xy-xy.min(axis=0))/np.ptp(xy, axis=0)-.5
    r = Rotation.from_euler('xyz', body.euler_deg, degrees=True)
    local = r.inv().apply(points-body.center_enu_m)/body.dimensions_m
    near = np.all(np.abs(local) <= .5+1e-10, axis=1)
    x, y = local[near, :2].T
    inside = np.zeros(len(x), dtype=bool)
    on_edge = inside.copy()
    for (ax, ay), (bx, by) in zip(xy, np.roll(xy, -1, axis=0)):
        cross = (x-ax)*(by-ay) - (y-ay)*(bx-ax)
        on_edge |= (np.abs(cross) <= 1e-10) & ((x-ax)*(x-bx)+(y-ay)*(y-by) <= 1e-10)
        if by != ay:
            inside ^= ((ay > y) != (by > y)) & (cross/(by-ay) < 0)
    near[near] = inside | on_edge
    return near


def geological_model(cfg, terrain, bodies, *grid):
    """Refine the whole rotated extent, then assign materials on the actual footprint."""
    from guide_map import geology
    from scipy.spatial.transform import Rotation

    if not any(b.shape == 'polygon' for b in bodies):
        return geology.build_geological_model(cfg, terrain, bodies, *grid)
    refinement = []
    for body in bodies:
        if body.shape == 'polygon':
            rotation = Rotation.from_euler('xyz', body.euler_deg, degrees=True)
            span = np.abs(rotation.as_matrix()) @ body.dimensions_m
            body = replace(body, shape='prism', dimensions_m=span, euler_deg=np.zeros(3))
        refinement.append(body)
    model = geology.build_geological_model(cfg, terrain, refinement, *grid)
    # Restore the original host values under every refinement box. Reapply all
    # inclusions so a neighbouring ore can occupy a concavity of a custom solid.
    layers = model.definition.layers
    model.susceptibility_si[:] = np.array([l.susceptibility_si for l in layers])[model.lithology_id]
    model.remanent_magnetization_enu_am[:] = np.array([l.remanent_magnetization_enu_am for l in layers])[model.lithology_id]
    model.body_id.fill(0)
    centres = model.mesh.cell_centers[model.active_cells]
    for i, (body, spec) in enumerate(zip(bodies, cfg['ore_bodies']), 1):
        inside = (_polygon_cells(centres, body, spec['outline_xy']) if body.shape == 'polygon'
                  else geology.ore_body_mask(centres, body))
        others = model.body_id[inside]
        if np.any(others):
            raise ValueError(f'磁体 {i} 与磁体 {int(others.max())} 占据同一地下网格单元，请调整位置或尺寸')
        model.body_id[inside] = i
        model.susceptibility_si[inside] = body.susceptibility_si
        model.remanent_magnetization_enu_am[inside] = body.remanent_magnetization_enu_am
    return model
