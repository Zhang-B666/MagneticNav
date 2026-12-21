"""A magnetic scene belongs to a terrain, independent of the flight controller."""
import copy
import contextlib
import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import threading
from concurrent.futures import Future, wait

import numpy as np
import yaml
from guide_map import geology, magnetics
from guide_map.models import MagneticFieldVolume
from guide_map.terrain import load_terrain
import magnetic_prisms as prisms
import ore_shapes

BUILD = threading.Lock()
_PENDING = {}
_PENDING_LOCK = threading.Lock()
_BUILDS = {}
_BUILDS_LOCK = threading.Lock()
REFINED_POINT_LIMIT = 500_000
REFINED_WORK_LIMIT = 4_000_000_000
# A running server must identify the solver code it loaded, even if files are
# replaced on disk before the next restart.
_MODEL_DIGEST = hashlib.sha256(b''.join(Path(module.__file__).read_bytes()
                                       for module in (magnetics, geology, prisms))).digest()


class _Cancelled(ValueError):
    pass


@contextlib.contextmanager
def track(token):
    """Own one live browser calculation. Never persist partial volumes."""
    if token is None:
        yield None
        return
    if not isinstance(token,str) or not 20 <= len(token) <= 64:
        raise ValueError('无效的正演查询编号')
    item = dict(stage='正在校验测区',done=0,total=0,cancel=False)
    with _PENDING_LOCK:
        if token in _PENDING:raise ValueError('正演编号重复')
        _PENDING[token] = item
    def update(stage,done=0,total=0):
        with _PENDING_LOCK:
            if item['cancel']:raise _Cancelled('测区或参数已变更，原正演已取消')
            item.update(stage=stage,done=done,total=total)
    try:
        yield update
    finally:
        with _PENDING_LOCK:
            _PENDING.pop(token,None)


def progress(token,cancel=False):
    with _PENDING_LOCK:
        item=_PENDING.get(token)
        if item is None:return dict(active=False)
        if cancel:item['cancel']=True
        return dict(active=True,**item)


def _axis(spec):
    lo, hi, step = spec
    # arange can miss the final valid point by a few ulps. The declared
    # endpoints must also be legal sample locations for a boundary probe.
    return np.linspace(lo, hi, 1+round((hi-lo)/step))


def _standard_grid(field):
    """Recover fitted standard spacing if passed an archived effective configuration."""
    grid = copy.deepcopy(field)
    if grid.pop('_receiver_refine', 1) == 2:
        for axis in 'xyz':
            grid[axis+'_range_m'][2] *= 2
    return grid


def _receivers(field, factor):
    if type(factor) is not int or factor not in (1, 2):
        raise ValueError('正演接收网格仅支持标准或各轴间距减半')
    if factor == 1:
        return field
    grid = copy.deepcopy(field)
    grid['_receiver_refine'] = factor
    count = 1
    for axis in 'xyz':
        limits = grid[axis+'_range_m']
        limits[2] /= factor
        count *= 1 + round((limits[1]-limits[0])/limits[2])
    if count > REFINED_POINT_LIMIT:
        raise ValueError(f'加密后有 {count:,} 个接收点，超过 {REFINED_POINT_LIMIT:,} 个上限。请裁剪测区或选标准网格。')
    return grid


def signature(cfg, geo, surface):
    field = _standard_grid(cfg['field_volume'])
    # Span both the low valleys and the planner's highest allowed airspace.
    for name, axis in [('x', surface.x_m), ('y', surface.y_m)]:
        lo, hi = float(axis[0]), float(axis[-1])
        step = field[name+'_range_m'][2]
        # Reusing a fitted spacing (e.g. 252 / 26 m) must not add a cell.
        intervals = max(1, min(40, math.ceil((hi-lo)/step - 1e-10)))
        field[name+'_range_m'] = [lo, hi, (hi-lo)/intervals]
    step = field['z_range_m'][2]
    start = cfg['drone']['initial_position_enu_m'][2]
    reach = max([5.] + [math.dist(s['lever_arm_body_m'], [0,0,0]) + 2 for s in cfg['magnetometers']])
    low = float(surface.elevation_m.min()) - reach
    top = float(surface.elevation_m.max())
    high = max(start, top + max(80., cfg['drone']['terrain_tracking_clearance_m'])) + reach
    levels = math.ceil((high-low)/step)
    if levels > 256:
        raise ValueError('高程跨度过大，请裁剪测区或检查起点高度')
    field['z_range_m'] = [low, low+step*levels, step]
    field = _receivers(field, cfg.get('_field_refine', 1))
    bare = load_terrain(dict(cfg, terrain=dict(cfg['terrain'], path=cfg['_ground_path']))) if '_ground_path' in cfg else surface
    settings = dict(schema=9, field=field, geology=geo, geological_settings=cfg['geology'],
                    coupling=cfg.get('_field_coupling','linear'), earth=cfg['earth_field'], ores=cfg['ore_bodies'])
    h = hashlib.sha256(json.dumps(settings, sort_keys=True, allow_nan=False).encode())
    h.update(_MODEL_DIGEST)
    if any(ore.get('shape') == 'polygon' for ore in cfg['ore_bodies']):
        h.update(ore_shapes.DIGEST)
    for grid in (bare, surface):
        for axis in (grid.x_m, grid.y_m, grid.elevation_m):
            h.update(np.asarray(axis, dtype='<f8').tobytes())
    return h.hexdigest(), bare, field


def load(path, key):
    volume = prisms.PrismVolume.load_npz(path)
    if volume.metadata.get('scene_key') != key or volume.backend != 'simpeg_3d_integral':
        raise ValueError('正演文件与当前场景不一致，请重新生成')
    for axis in (volume.x_m, volume.y_m, volume.z_m):
        if axis.size < 2 or not np.isfinite(axis).all() or not (np.diff(axis) > 0).all():
            raise ValueError('正演坐标轴不完整或顺序错误，请重新生成')
    arrays = (volume.bx_anom_nt, volume.by_anom_nt, volume.bz_anom_nt,
              volume.tmi_anom_nt, volume.background_field_world_nt,
              volume.background_intensity_gradient_nt_per_m)
    if not all(np.isfinite(a).all() for a in arrays):
        raise ValueError('正演文件含无效磁场分量，请重新生成')
    return volume


def solve(cfg, earth_model, surface=None, update=None):
    """Evaluate the integral on the flight lattice; average across singular prism edges."""
    if update:update('载入 SimPEG 磁场计算模块')
    from simpeg import maps
    from simpeg.potential_fields import magnetics as sim
    base = _standard_grid(cfg['field_volume'])
    factor = cfg.get('_field_refine', cfg['field_volume'].get('_receiver_refine', 1))
    spec, earth = _receivers(base, factor), cfg['earth_field']
    x, y, z = (_axis(spec[k+'_range_m']) for k in 'xyz')
    if factor == 2:
        work = len(x)*len(y)*len(z)*int(np.count_nonzero(earth_model.active_cells))
        if work > REFINED_WORK_LIMIT:
            raise ValueError(f'加密正演的接收点与地下单元组合达 {work:,} 对，超过 {REFINED_WORK_LIMIT:,} 对上限。请裁剪测区或选标准网格。')
    zz, yy, xx = np.meshgrid(z, y, x, indexing='ij')
    receivers = np.column_stack([axis.ravel() for axis in (xx, yy, zz)])
    background = magnetics.background_field_enu_nt(cfg)
    gradient = magnetics.background_intensity_gradient_enu_nt_per_m(cfg)
    # SimPEG uses a uniform inducing field. For fixed field direction, the local
    # strength ratio scales susceptibility exactly in this linear model.
    cell_xyz = earth_model.mesh.cell_centers[earth_model.active_cells]
    if not len(cell_xyz):
        raise ValueError('地质模型没有地下有效单元，请检查测区高程和岩层厚度')
    ratios = 1. + (cell_xyz @ gradient) / earth['intensity_nt']
    if np.min(ratios)<=0 or earth['intensity_nt'] + np.min(receivers @ gradient)<=0:
        raise ValueError('背景场梯度使场强降至零或负值，请检查纳特斯拉每千米及总场强度')
    model = earth_model.susceptibility_si * ratios
    if update:update('计算地下单元磁化强度')
    vectors, sources, coupling = prisms.magnetize(
        earth_model, model[:,None]*background, cfg.get('_field_coupling','linear'))
    mode = 'scalar'
    if earth_model.has_remanence or (coupling['mode']=='ore_cells' and coupling['ore_cells']):
        mode = 'vector'
        model = (vectors/earth['intensity_nt']).ravel(order='F')

    def evaluate(points):
        receiver = sim.receivers.Point(points, components=['bx','by','bz','tmi'])
        source = sim.sources.UniformBackgroundField(receiver_list=[receiver],
            amplitude=earth['intensity_nt'], inclination=earth['inclination_deg'],
            declination=earth['declination_deg'])
        solver = sim.simulation.Simulation3DIntegral(survey=sim.survey.Survey(source),
            mesh=earth_model.mesh, active_cells=earth_model.active_cells,
            chiMap=maps.IdentityMap(nP=model.size), model_type=mode,
            store_sensitivities='forward_only', engine=spec['simpeg_engine'])
        return np.asarray(solver.dpred(model), dtype=float).reshape((-1,4))

    direction = background / np.linalg.norm(background)
    values = prisms.grid_values(receivers, sources, direction, update)
    if update:update('用 SimPEG 独立核对网格节点')
    singular = ~np.isfinite(values).all(axis=1)
    if singular.any():
        # A point on a voxel edge has no finite point value. Use the symmetric
        # mean of eight actual forward solves at the corners of a 2 cm cube.
        offsets = np.array(list(np.ndindex(2,2,2))) * .02 - .01
        shifted = receivers[singular,None,:] + offsets
        values[singular] = evaluate(shifted.reshape(-1,3)).reshape(-1,8,4).mean(axis=1)
    if not np.isfinite(values).all():
        raise ValueError('正演产生无效值，请检查地质参数和网格')
    # Independent library evaluation of all four outputs, including SimPEG's
    # own TMI projection. A mismatched optimized field is never published.
    indices = np.flatnonzero(~singular)
    if not len(indices):
        raise ValueError('正演范围内没有可核对的接收点')
    selected = indices[np.linspace(0,len(indices)-1,min(64,len(indices)),dtype=int)]
    expected = evaluate(receivers[selected])
    if not np.allclose(values[selected], expected, rtol=1.e-8, atol=1.e-5):
        raise ValueError('棱柱磁场与 SimPEG 逐点正演不一致，请核对磁体与地质网格')
    metadata = dict(mesh_cells=earth_model.mesh.n_cells, active_cells=int(earth_model.active_cells.sum()),
        receiver_count=len(receivers), geology=earth_model.summary, magnetization_model=mode, coupling=coupling,
        grid_engine='choclo_shared_corners', reference_backend='simpeg_3d_integral',
        grid_reference=dict(n=len(selected),max_abs_nt=float(np.max(np.abs(values[selected]-expected)))),
        inducing_strength='local_cell_gradient', edge_average_count=int(singular.sum()), edge_average_side_m=.02)
    if factor == 2:
        metadata['refine'] = factor
    volume = prisms.PrismVolume(x, y, z, *(a.reshape(xx.shape) for a in values.T),
        background_field_world_nt=background, backend='simpeg_3d_integral',
        background_intensity_gradient_nt_per_m=gradient,
        metadata=metadata).bind(sources)
    if surface is not None:
        if update:update('核对探头数据与网格插值')
        # Independent forward receivers inside cells, not used to fit the lattice.
        # The reference height is fixed to keep this check invariant across UAVs.
        check_points=[]
        def probe(east, north):
            if not x[0] <= east <= x[-1] or not y[0] <= north <= y[-1]:
                return
            up = float(surface.height_at(east, north)) + 20.
            point = [east, north, up]
            if z[0] < up < z[-1] and point not in check_points:
                check_points.append(point)

        # Compare both resolutions at the very same physical locations.
        check_x, check_y = x[::factor], y[::factor]
        for a in (.1,.3,.5,.7,.9):
            for b in (.1,.3,.5,.7,.9):
                east,north = [float(axis[0]+(axis[1]-axis[0])*(int((len(axis)-1)*fraction)+.5))
                              for axis,fraction in ((check_x,a),(check_y,b))]
                probe(east, north)
        regular_count = len(check_points)
        # A sparse, uniformly distributed check can miss local peaks on a large site.
        for ore in cfg['ore_bodies']:
            east, north, _ = ore['center_enu_m']
            probe(east,north)
            for sign in (-.5,.5):
                probe(east+sign*(check_x[1]-check_x[0]),north)
                probe(east,north+sign*(check_y[1]-check_y[0]))
        if check_points and regular_count:
            positions = np.asarray(check_points)
            # Extra validation positions do not follow either receiver lattice.
            # Use a local generator; never advance a planner or magnetometer RNG.
            xy = np.random.default_rng(18).uniform([x[0],y[0]],[x[-1],y[-1]],size=(24,2))
            heights = (3.,7.,12.,30.)
            holdout = np.array([[e,n,float(surface.height_at(e,n))+heights[i%4]]
                                for i,(e,n) in enumerate(xy)])
            validation = np.vstack((positions,holdout))
            reference = evaluate(validation)[:,:3]
            direct = reference[:len(positions)]
            interp = np.array([MagneticFieldVolume.sample_world(volume,p).b_anomaly_world_nt for p in positions])
            bg = volume.background_field_at(positions)
            errors = np.abs(np.linalg.norm(bg+direct,axis=1)-np.linalg.norm(bg+interp,axis=1))
            if not np.isfinite(errors).all():raise ValueError('磁场插值抽检出现无效数值')
            def summary(data):
                return dict(n=len(data), mean_abs_nt=float(data.mean()), max_abs_nt=float(data.max()))
            check = dict(summary(errors[:regular_count]), height_above_surface=20)
            if len(errors) > regular_count:
                check['near_ore'] = summary(errors[regular_count:])
            # Verify the actual flight sampler against separate SimPEG receivers.
            sampled = np.array([volume.sample_world(p).b_anomaly_world_nt for p in validation])
            vector_error = np.linalg.norm(sampled-reference,axis=1)
            if not np.allclose(sampled,reference,rtol=1.e-8,atol=1.e-5):
                raise ValueError('探头解析场与逐点正演不一致，请检查磁化参数与地下网格')
            local_bg = volume.background_field_at(validation)
            delta = np.abs(np.linalg.norm(local_bg+reference,axis=1)-np.linalg.norm(local_bg+sampled,axis=1))
            for label,sl in [('direct',slice(None,len(positions))),('direct_varied',slice(len(positions),None))]:
                check[label] = dict(summary(delta[sl]),max_vector_nt=float(vector_error[sl].max()))
            check['direct_varied']['heights_m'] = list(heights)
            volume.metadata['check'] = check
    return volume


def comparison_anomaly(field, x, y, altitude):
    """Evaluate an independent reference plane for display and postflight scoring."""
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    xx, yy = np.meshgrid(x, y)
    truth = np.full(xx.shape, np.nan)
    if not isinstance(field, prisms.PrismVolume) or not hasattr(field, '_sources'):
        # Older scenes can have different vertical coordinates. Preserve the
        # archived point sampler, including its coverage mask and arithmetic.
        for ix in np.ndindex(xx.shape):
            sample = field.sample_world([xx[ix], yy[ix], altitude])
            if sample.valid:
                p = sample.position_world_m
                truth[ix] = (np.linalg.norm(field.background_field_at(p)+sample.b_anomaly_world_nt)
                             - field.background_intensity_at(p))
        return truth
    # The last online and postflight frames often share a grid. Store one
    # plane only, attached to this immutable run field, never to a planner.
    key = (x.tobytes(), y.tobytes(), float(altitude))
    cached = getattr(field, '_comparison', None)
    if cached is not None and cached[0] == key:
        return cached[1].copy()
    plane = np.stack((xx, yy, np.full_like(xx, altitude)), axis=-1)
    inside = np.all((field._low <= plane) & (plane <= field._high), axis=2)
    points = plane[inside]
    if len(points):
        anomaly = prisms.grid_values(points, field._sources, field._direction)[:, :3]
        singular = ~np.isfinite(anomaly).all(axis=1)
        if singular.any():
            anomaly[singular] = prisms.integrate(points[singular], field._sources)
        truth[inside] = (np.linalg.norm(field.background_field_at(points)+anomaly, axis=1)
                         - field.background_intensity_at(points))
    field._comparison = key, truth.copy()
    return truth


def _cached(target, key):
    if target.is_file():
        try:
            volume = load(target,key)
            os.utime(target,None)
            return volume
        except Exception:
            # Atomic replacement after a successful rebuild, never expose a
            # partially written file or delete another thread's result.
            return None


@contextlib.contextmanager
def _queue(report):
    while not BUILD.acquire(timeout=.18):
        report('等待其他测区释放计算资源')
    try:
        yield
    finally:
        BUILD.release()


def prepare(root, cfg, geo, surface, update=None):
    if update:update('核对地质场景与缓存')
    key, bare, spec = signature(cfg, geo, surface)
    cache = root/'forward'
    cache.mkdir(exist_ok=True)
    target = cache/(key+'.npz')
    height = float(surface.elevation_m.max()) + 40
    # Already complete fields must not wait behind a different large build.
    ready = _cached(target,key)
    if ready is not None:
        return preview(ready,height)
    # Share a single result for equivalent drafts. A departing browser may
    # cancel its subscription without aborting work for a second observer.
    with _BUILDS_LOCK:
        owner = target not in _BUILDS
        job = _BUILDS.setdefault(target,dict(future=Future(),users=0,state=('等待磁场计算',)))
        job['users'] += 1
    future = job['future']
    def report(*state):
        job['state'] = state
        if update:
            try:
                update(*state)
            except _Cancelled:
                with _BUILDS_LOCK:
                    if job['users'] == 1:
                        raise
    try:
        if owner:
            try:
                value = _build(target,key,bare,spec,cfg,geo,surface,report)
                future.set_result(value)
            except Exception as exc:
                future.set_exception(exc)
                raise
        else:
            while not future.done():
                if update:update(*job['state'])
                wait([future],timeout=.18)
        if update:update('载入正演结果')
        return future.result()
    finally:
        with _BUILDS_LOCK:
            job['users'] -= 1
            if owner:
                _BUILDS.pop(target,None)


def _build(target,key,bare,spec,cfg,geo,surface,update):
    cache = target.parent
    with _queue(update):
        update('核对缓存与地质模型')
        volume = _cached(target,key)
        cached = volume is not None
        if not cached:
            cfg = copy.deepcopy(cfg)
            with tempfile.TemporaryDirectory(dir=cache) as tmp:
                source = Path(tmp)/'layers.yaml'
                source.write_text(yaml.safe_dump(geo, allow_unicode=True), encoding='utf-8')
                cfg['geology']['source'] = str(source)
                # Geological discretisation must not depend on receiver spacing.
                base = _standard_grid(spec)
                cfg['field_volume'] = base
                bodies = magnetics.ore_bodies_from_config(cfg)
                bounds = [base[k+'_range_m'][:2] for k in 'xy']
                update('将裸地、岩层和磁体离散为地下单元')
                model = ore_shapes.geological_model(cfg, bare, bodies, *bounds,
                    max(3., min(base['x_range_m'][2], base['y_range_m'][2])))
                if len(bodies) > 1 and not any(body.shape == 'polygon' for body in bodies):
                    # The engine assigns overlapping cells to the last body. A
                    # result that depends on the list order is not reproducible.
                    centres = model.mesh.cell_centers[model.active_cells]
                    for index, body in enumerate(bodies,1):
                        inside = geology.ore_body_mask(centres,body)
                        other = np.unique(model.body_id[inside & (model.body_id != index)])
                        if other.size:
                            raise ValueError(f'磁体 {index} 与磁体 {int(other[0])} 占据同一地下网格单元，请调整位置或尺寸')
                counts = np.bincount(model.body_id, minlength=len(bodies)+1)[1:].tolist()
                missing = [str(i+1) for i,n in enumerate(counts) if not n]
                if missing:
                    raise ValueError('磁体 '+ '、'.join(missing)+' 未占据有效地下网格，请检查尺寸、埋深和磁体重叠')
                volume = solve(cfg, model, surface, update)
                volume.prepare_slice(float(surface.elevation_m.max()) + 40, update)
                if update:update('保存完整三维场体')
                volume.metadata['scene_key'] = key
                volume.metadata['ore_cells'] = counts
                volume.metadata['geology']['source_path'] = 'geology.yaml'
                ready = Path(tmp)/'field.npz'
                volume.save_npz(ready)
                update('确认完整正演结果')
                os.replace(ready, target)
            files = (p for p in cache.glob('*.npz') if len(p.stem)==64 and p!=target)
            for old in sorted(files, key=lambda p:p.stat().st_mtime, reverse=True)[9:]:
                try:
                    old.unlink()
                except OSError:
                    pass
    return preview(volume, float(surface.elevation_m.max()) + 40, cached)


def preview(volume, height, cached=True):
    key = volume.metadata['scene_key']
    xx, yy = np.meshgrid(volume.x_m,volume.y_m)
    points = np.stack((xx,yy,np.full_like(xx,height)),axis=-1)
    total = volume.horizontal_slice(height, 'tmi_total')
    anomaly = total-volume.background_intensity_at(points)
    return dict(key=key, cached=cached, height=height, backend=volume.backend,
                refine=volume.metadata.get('refine',1),
                grid_engine=volume.metadata.get('grid_engine','simpeg_3d_integral'),
                reference_backend=volume.metadata.get('reference_backend','simpeg_3d_integral'),
                grid_reference=volume.metadata.get('grid_reference'),
                sampler=volume.metadata.get('sampler','grid_linear'),
                coupling=volume.metadata.get('coupling',{'mode':'linear'}),
                check=volume.metadata.get('check'),
                spacing=[float(axis[1]-axis[0]) for axis in (volume.x_m,volume.y_m,volume.z_m)],
                edge_average_count=volume.metadata.get('edge_average_count',0),
                ore_cells=volume.metadata.get('ore_cells', []),
                x=volume.x_m.tolist(), y=volume.y_m.tolist(), levels=len(volume.z_m),
                projection=volume.horizontal_slice(height, 'tmi').tolist(),
                anomaly=anomaly.tolist(), total=total.tolist())


def check(root, cfg, geo, surface, expected):
    key, _, spec = signature(cfg, geo, surface)
    source = root/'forward'/(key+'.npz')
    if key != expected or not source.is_file():
        raise ValueError('正演结果缺失或已过期，请重新生成当前地形磁场')
    load(source, key)
    cfg['_forward'] = dict(key=key, grid=spec, height=float(surface.elevation_m.max())+40,
                           sha256=hashlib.sha256(source.read_bytes()).hexdigest())
    return source


def for_run(cfg, folder):
    spec = cfg['_forward']
    path = folder/'field.npz'
    if hashlib.sha256(path.read_bytes()).hexdigest()!=spec['sha256']:
        raise ValueError('实验正演文件校验失败，请重新生成')
    return load(path, spec['key'])
