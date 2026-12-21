"""Read-only vegetation sampling in local ENU. Display data only, no downloads.

Rows run south to north, columns west to east. The eight-byte centre samples
follow tools/build_scenery.py. Confidence encodes display weight, not probability.
"""
from contextlib import ExitStack
import hashlib
import json
import math
from pathlib import Path
import re
import sys
import uuid
import zipfile

import numpy as np
from scipy.ndimage import (gaussian_filter, maximum_filter, minimum_filter,
                           uniform_filter, label, binary_erosion)

import resource_ready
from scene_geometry import _fit_ground, _sample

CELL = np.dtype([('bed', '<i2'), ('top', '<i2'), ('confidence', 'u1'),
                 ('lower', 'u1'), ('density', 'u1'), ('count', 'u1')])
TILE = re.compile(r'swisssurface3d_(\d{4})_(\d{4})-(\d{4})_2056_5728\.(?:las\.zip|las|copc\.laz|laz)')
MAX_SIDE = 1800


def _block(data, key, shape):
    if not re.fullmatch(r'[a-f0-9]{64}', key):
        raise ValueError('地表数据块编号无效')
    path = data / 'relief' / (key + '.bin')
    resource_ready.verify_block(path)
    if path.stat().st_size != math.prod(shape)*4:
        raise ValueError('地表数据块尺寸不符')
    return np.memmap(path, dtype='<f4', mode='r', shape=tuple(shape))


def _inputs(server, site, box):
    """The safety envelope in preview.surface is never a measured treetop."""
    p, m = site['preview'], site.get('manifest') or {}
    cloud = top = None
    if m.get('relief'):
        bed, top = _block(server.DATA, m['relief'], [2, *m['render_shape']])
    elif m.get('bed_key'):
        bed = _block(server.DATA, m['bed_key'], m['source_shape'])
        if m.get('top_key'):
            top = _block(server.DATA, m['top_key'], bed.shape)
    else:
        if 'z' not in p:
            return None, None, None
        bed = np.asarray(p['z'], dtype='f4')
        if not any(m.get(k) for k in ('surface_method','flight_guard_m','local_cloud','cloud_key')):
            raw = p.get('_native_surface', p.get('surface'))
            if raw is not None:
                top = np.asarray(raw, dtype='f4')
    if m.get('local_cloud'):
        resource_ready.verify_cloud(server, m)
        cloud = np.load(server.DATA/'cloud_sources'/(m['local_cloud']+'.npy'), mmap_mode='r', allow_pickle=False)
        bed, _ = _fit_ground(cloud, bed, box, int(m.get('class_counts', {}).get('2', 0)))
    return bed, top, cloud


def _swiss_projection(meta, box):
    """Do not assume a local X/Y pair or a vertical datum alone is LV95."""
    if (meta.get('vertical') != 'LN02' or meta.get('units','m')!='m'
            or not meta.get('crs') or meta['crs']=='LOCAL_ENU'):
        return
    from pyproj import CRS, Transformer
    try:
        origin = tuple(map(float,meta.get('origin',())))
        if len(origin)!=3 or not all(map(math.isfinite,origin)):
            return
        source = CRS.from_user_input(meta['crs'])
        if not source.is_projected or any(axis.unit_conversion_factor!=1 for axis in source.axis_info[:2]):
            return
        projected = Transformer.from_crs(source, 2056, always_xy=True)
        bounds = projected.transform_bounds(*(a+b for a,b in zip(box,origin[:2]*2)),errcheck=True)
    except (TypeError,ValueError,RuntimeError):
        return
    w,s,e,n = bounds
    if not (2400000<w<e<2900000 and 1000000<s<n<1400000 and e-w<1500 and n-s<1500):
        return
    return projected, bounds, origin


def _tiles(folder, meta, box):
    """Only select complete coverage in the matching Swiss vertical datum."""
    projection = _swiss_projection(meta,box)
    if not projection or not folder.is_dir() or max(box[2]-box[0], box[3]-box[1]) > 1001:
        return
    projected,bounds,origin = projection
    w,s,e,n = bounds
    required = {(x, y) for x in range(math.floor(w/1000), math.ceil(e/1000))
                for y in range(math.floor(s/1000), math.ceil(n/1000))}
    found = {}
    for path in sorted(folder.glob('swisssurface3d_*')):
        hit = TILE.fullmatch(path.name)
        if hit:
            _, x, y = map(int, hit.groups())
            if (x,y) in required:
                found[x,y] = path
    if set(found) != required:
        return
    hashes = {}
    for record in folder.glob('*.json'):
        if record.stat().st_size > 1_000_000:
            continue
        try:
            for item in json.loads(record.read_bytes()).get('sources_las', []):
                hashes[item['name']] = item['sha256']
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    files = list(found.values())
    for path in files:
        if path.name in hashes:
            resource_ready._verify(path, hashes[path.name])
    return files, projected, bounds, origin


def _matching_crop(server, meta, box):
    """Same derivation as cloud_scene.crop, including the ENU altitude origin."""
    if not _swiss_projection(meta,box):
        return
    folder = server.DATA/'cloud_sources'
    key = hashlib.sha256(repr(('crop1',meta['crs'],box,meta['origin'])).encode()).hexdigest()
    record = folder/(key+'.json')
    if not record.is_file() or record.stat().st_size>1_000_000:
        return
    try:
        entry = json.loads(record.read_bytes())
        if entry.get('local_cloud')!=key or not entry.get('sources_las'):
            return
        resource_ready.verify_cloud(server,entry)
        points = np.load(folder/(key+'.npy'),mmap_mode='r',allow_pickle=False)
        tiles = [f['name'] for f in entry['sources_las'] if TILE.fullmatch(f.get('name',''))]
        return points, tiles
    except (OSError, ValueError, TypeError, AttributeError):
        return


def _swiss_chunks(files, projected, bounds, origin):
    vendor = str(Path(__file__).resolve().parent/'geo_vendor')
    if vendor not in sys.path:
        sys.path.insert(0, vendor)
    import laspy
    try:
        yield from _las_returns(laspy, files, projected, bounds, origin)
    except laspy.errors.LaspyException as exc:
        raise ValueError('本机点云分区不可用') from exc


def _las_returns(laspy, files, projected, bounds, origin):
    w, s, e, n = bounds
    ox, oy, oz = origin
    for path in files:
        with ExitStack() as stack:
            source = path
            if path.suffix == '.zip':
                archive = stack.enter_context(zipfile.ZipFile(path))
                entries = [entry for entry in archive.infolist() if entry.filename.lower().endswith('.las')]
                if len(entries) != 1 or entries[0].file_size > 3_000_000_000:
                    raise ValueError('无效的 LAS 分区')
                source = stack.enter_context(archive.open(entries[0]))
            reader = stack.enter_context(laspy.open(source, read_evlrs=False))
            for p in reader.chunk_iterator(400000):
                a, b = np.asarray(p.x), np.asarray(p.y)
                mask = (a>=w)&(a<=e)&(b>=s)&(b<=n)&(np.asarray(p.withheld)==0)
                if not mask.any():
                    continue
                x, y = projected.transform(a[mask], b[mask], direction='INVERSE')
                yield x-ox, y-oy, np.asarray(p.z)[mask]-oz, np.asarray(p.classification)[mask]


def _local_chunks(points):
    for i in range(0, len(points), 400000):
        chunk = points[i:i+400000]
        yield tuple(chunk[name] for name in ('x','y','z','cls'))


def height_at(mesh, u, v):
    """Interpolate along the renderer's SW-NE diagonal, including sharp terrain."""
    u = np.clip(u, 0., 1.) * (mesh.shape[1] - 1)
    v = np.clip(v, 0., 1.) * (mesh.shape[0] - 1)
    col = u.astype('i4').clip(0, mesh.shape[1]-2)
    row = v.astype('i4').clip(0, mesh.shape[0]-2)
    fx, fy = (u-col).astype('f4'), (v-row).astype('f4')
    return ((1-np.maximum(fx, fy))*mesh[row, col] + np.minimum(fx, fy)*mesh[row+1, col+1]
            + np.maximum(fx-fy, 0)*mesh[row, col+1] + np.maximum(fy-fx, 0)*mesh[row+1, col])


def nearby(a, size):
    return uniform_filter(a.astype('f4'), size, mode='constant') * (size * size)


def smooth(a):
    return gaussian_filter(a.astype('f4', copy=False), 1.04, mode='constant', truncate=2.5)


def byte(a):
    return np.rint(255 * np.clip(a, 0., 1.)).astype('u1')


def _centres(mesh, shape):
    ny, nx = shape
    return height_at(mesh, (np.arange(nx)[None,:]+.5)/nx, (np.arange(ny)[:,None]+.5)/ny)


def _classified(chunks, box, mesh, bed, out):
    w, s, e, n = box
    ny, nx = shape = bed.shape
    relief = maximum_filter(bed, 3) - minimum_filter(bed, 3)
    limit = .40 + np.clip(relief-.78, 0., 15.) * .65
    top = np.zeros(shape, 'f4')
    density = np.zeros(shape, 'i4')
    other = np.zeros(shape, 'i4')
    layers = []
    count = 0
    for x, y, z, cls in chunks:
        inside = (x>=w)&(x<=e)&(y>=s)&(y<=n)&np.isfinite(z)
        count += int(inside.sum())
        u, v = (x[inside].astype('f8')-w)/(e-w), (y[inside].astype('f8')-s)/(n-s)
        k = (np.minimum((v*ny).astype('i4'), ny-1)*nx + np.minimum((u*nx).astype('i4'), nx-1))
        plant = (cls[inside]>=3)&(cls[inside]<=5)
        np.add.at(other.ravel(), k[~plant], 1)
        # Never interpolate an empty canopy cell onto a classified roof,
        # water or deck, even if its immediate neighbours are all vegetated.
        np.add.at(other.ravel(), k[np.isin(cls[inside],(6,9,17))], 4)
        z = z[inside][plant].astype('f4') - height_at(mesh, u[plant], v[plant])
        k = k[plant]
        keep = (z >= limit.ravel()[k]) & (z < 70)
        k, z = k[keep], z[keep]
        layers.append((k, z))
        np.maximum.at(top.ravel(), k, z)
        np.add.at(density.ravel(), k, 1)
    if not count:
        raise ValueError('选区内无回波')
    # Isolated hits have weak spatial support. Preserve open areas and cliffs.
    # The softer rim is carried by the confidence channel.
    measured = density > 0
    close = nearby(measured, 3)
    around = nearby(measured, 5)
    keep = measured & ((close >= 1.9) | ((around >= 3.9) & (density >= 2)))
    keep &= (relief < 2.5) | ((close >= 3.9) & (around >= 8.9))
    keep &= relief < 6
    density[~keep] = 0
    top[~keep] = 0
    near = nearby(keep, 3)
    support = smooth(keep)
    fill = ~measured & (near >= 2.9) & (support > .285) & (relief < 1.55)
    fill &= (other == 0) | ((near >= 5.9) & (other <= 2))
    valid = keep | fill
    # Height-weighted local means favour the crown skin over the lower
    # scattered echoes. Keep sharp boundaries and individual measured peaks.
    weights = np.sqrt(top)
    interp = smooth(top * weights) / np.maximum(smooth(weights), 1e-5)
    profile = np.where(keep, .84*top+.16*interp, 0.)
    profile[fill] = interp[fill]
    confidence = np.where(keep, .20 + .58*support + .22*np.minimum(density/3., 1.), 0.)
    confidence[fill] = .72 * support[fill]
    confidence *= np.clip(1.-.16*np.maximum(0., relief-1.5), .20, 1.)
    # Second layer: weighted mean height of lower measured returns. Do not
    # create an understory just because vegetation was found at the top.
    below = np.zeros(shape, 'f4')
    total = np.zeros(shape, 'f4')
    for k, z in layers:
        roof = profile.ravel()[k]
        low = z < roof - np.maximum(.34, .13*roof)
        np.add.at(below.ravel(), k[low], 1.)
        np.add.at(total.ravel(), k[low], z[low])
    filtered = .55*below + .45*smooth(below)
    mean = (.55*total + .45*smooth(total)) / np.maximum(filtered, 1e-5)
    lower = mean / np.maximum(profile, .05)
    ok = valid & (lower > 0.) & (lower < .95)
    out['confidence'] = byte(confidence)
    out['count'] = density.clip(0, 255)
    out['density'] = byte(np.where(ok, 1.-np.exp(-.85*filtered), 0.))
    out['lower'] = byte(np.where(out['density']>0, lower, 0.))
    return profile, dict(returns=count, rejected_cells=int((measured & ~keep).sum()),
                         interpolated_cells=int(fill.sum()))

def _heights(bed, top, box, out):
    """Conservative visual estimate. Reject cliffs, coherent roof planes and single spikes."""
    ny, nx = bed.shape
    sx, sy = (box[2]-box[0])/nx, (box[3]-box[1])/ny
    dy, dx = np.gradient(bed, sy, sx)
    slope = np.hypot(dx, dy)
    h = top-bed
    jump = maximum_filter(bed,3)-minimum_filter(bed,3)
    base = np.isfinite(h)&(slope<1.25)&(jump<2.0)&(h<55)&(h>.60+.80*slope+.25*jump)
    # A roof is not automatically vegetation. Reject nearly planar cores along
    # with their steep outer edges. This never constructs a building footprint.
    residual = np.abs(top-gaussian_filter(top, 1.25))
    objects, count = label(base)
    if count:
        areas = np.bincount(objects.ravel())
        core = binary_erosion(base, iterations=2)
        size = np.bincount(objects[core], minlength=len(areas))
        flat = np.bincount(objects[core & (residual<.045)], minlength=len(areas))
        good = (areas*sx*sy>=.65)&~((size>=5)&(flat>.68*size))
        base &= good[objects]
    keep = base & (nearby(base,3)>4.9) & (nearby(residual>.09,5)>2.9)
    support = smooth(keep)
    keep &= support>.37
    out['confidence'] = byte(np.where(keep, np.clip(.27+.39*support-.19*slope,.12,.64),0.))
    return np.where(keep,h,0.0), dict(estimated_cells=int(keep.sum()), measured_cells=0)


def build(server, site, folder):
    """Build only in the caller's derivative folder. No network or world cache writes."""
    p, m = site.get('preview',{}), site.get('manifest') or {}
    if any(k not in p or len(p[k])<2 for k in ('x','y')):
        return
    box = tuple(float(p[k][i]) for i in (0,-1) for k in ('x','y'))
    w, h = box[2]-box[0], box[3]-box[1]
    if not (0<w<=5001 and 0<h<=5001):
        return
    mesh, top, cloud = _inputs(server, site, box)
    if mesh is None or mesh.ndim!=2 or min(mesh.shape)<2 or not np.isfinite(mesh).all():
        return
    paired = None
    if cloud is None and m.get('vertical')=='LN02':
        paired = _matching_crop(server,m,box)
        if paired is not None:
            cloud, tiles = paired
    if cloud is None and top is None and m.get('vertical')!='LN02':
        return
    scale = min(3., MAX_SIDE/max(w,h))
    if cloud is not None:
        # At one return per metre a fixed 33 cm lattice would discard every
        # otherwise contiguous classified tree as an isolated hit.
        scale = min(scale,max(.5, math.sqrt(len(cloud)/(w*h))))
    shape = (max(3,round(h*scale)), max(3,round(w*scale)))
    ground = _sample(mesh,tuple(min(1025,n) for n in mesh.shape))
    bed = _centres(ground,shape)
    cells = np.zeros(shape,CELL)
    profile = None
    meta = {}
    if cloud is not None:
        profile, meta = _classified(_local_chunks(cloud),box,ground,bed,cells)
        meta.update(credit=m.get('credit') or '本地分类点云', origin='paired_crop' if paired else 'local_cloud')
        if paired:
            meta.update(tiles=tiles)
    elif m.get('vertical')=='LN02':
        try:
            tiles = _tiles(server.DATA/'cloud_sources', m, box)
            if tiles:
                profile, meta = _classified(_swiss_chunks(*tiles),box,ground,bed,cells)
                meta.update(credit='swissSURFACE3D © swisstopo', origin='local_tiles',
                            tiles=[f.name for f in tiles[0]])
        except (ImportError, OSError, ValueError, EOFError, zipfile.BadZipFile, RuntimeError):
            cells.fill(0)
    if profile is not None:
        meta.update(source='classified', quality='仅使用植被分类回波，冠层边缘及枝叶为估计')
    elif top is not None and top.shape==mesh.shape and np.isfinite(top).all():
        # Estimate from co-registered native grids. Never subtract two differently
        # decimated steep surfaces, which can create false trees on cliffs.
        profile, meta = _heights(_centres(mesh,shape),_centres(top,shape),box,cells)
        meta.update(source='height',credit=m.get('credit') or '本地高程与表面',
                    quality='裸地与表面高差估计，可能混入岩块或构筑物，无分类及下层回波')
    else:
        return
    z0, z1 = np.rint(100*bed), np.rint(100*(bed+profile))
    inside = (z0>=-32768)&(z1<=32767)
    if not inside.any():
        return
    active = inside & (cells['confidence']>0) & (z1>z0)
    cells[~active] = 0
    cells['bed'] = np.where(inside,z0,0)
    cells['top'] = np.where(active,z1,cells['bed'])
    height = cells['top'].astype('i4')-cells['bed']
    folder = Path(folder)
    folder.mkdir(parents=True,exist_ok=True)
    tmp = folder/(uuid.uuid4().hex+'.part')
    try:
        cells.tofile(tmp)
        tmp.replace(folder/'canopy.bin')
    finally:
        tmp.unlink(missing_ok=True)
    meta.update(columns=shape[1],rows=shape[0],bytes=cells.nbytes,sha256=hashlib.sha256(cells).hexdigest(),
                vegetated_cells=int(active.sum()),measured_cells=int((cells['count']>0).sum()),
                lower_cells=int((cells['density']>0).sum()),low_cells=int(((height>0)&(height<=280)).sum()),
                max_height_m=int(height.max())/100, outside_range_cells=int((~inside).sum()))
    return meta
