"""Bake local visual layers without importing the server or altering the survey.

Run with the delivery Python, e.g. python -B -X utf8 tools/build_scenery.py .
The default operation rebuilds only the plant layers from the read-only local
survey. Rebuild the imagery with --swissimage or --photo-dir. Use --verify to
check the delivered files without rebuilding, downloading or writing anything.

Each headerless cell has 8 bytes, south to north, then west to east in a row.
For a centre (i, j), east=(i+.5)/3-width/2 and north=(j+.5)/3-height/2.
Ground and canopy top are signed centimetres in the same local ENU frame.
Divide each of confidence, lower and density by 255. Lower is a fraction of
canopy height above this cell's ground. Confidence and density are rendering
weights, not calibrated probabilities. Count=0 and confidence>0 marks a fill.
For a second ground model on the same site retain the measured canopy tops
in the common ENU frame. These data never enter the solver or collision model.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
from io import BytesIO
import json
import os
import sys
from pathlib import Path
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / 'user_workspace'
DEST = ROOT / 'dist/mission/scenery'
sys.path.insert(0, str(ROOT / 'geo_vendor'))
import numpy as np
from scipy.ndimage import gaussian_filter, maximum_filter, minimum_filter, uniform_filter

SITES = {
    'forest': dict(asset='asset_d16fe3a7af6e', paired='asset_55f99a700fc9',
                   scene='581a14178fbb5676ed7abbd197db5153776b9cdda93414eacf6006855d0c8012',
                   revision='b817103bc976e9340de96b4d581bb03aeeceac678073d7feba8342aad32c2da4',
                   paired_revision='a96f97b559c557e1b22ee739b8fb57d85e60cc8e861ee6c72f6e07c59bf8f837',
                   cloud='af0ed0d9bad8a4a346bd785e8de6e1eb22aec5f81a36dcfd7feb5018b919cb42',
                   payload='0de6fd66c0dda077eb66f750f159abae81d923257c1e153c2fd09ddf3e831b78',
                   width=600, height=600, year=2020, center=[9.614253, 46.606131]),
    'hill': dict(asset='asset_4cbf22aa2936', paired='asset_201ea8032811',
                 scene='11127117e828921163ac077fc00cc786f92b0321528d0980fb00c08c71e55f0f',
                 revision='589ef8bc2eb4a249fe6a9e77d7b0a21fbcfc34ab6afb059db9c76e7bd1633ef5',
                 paired_revision='dbc791ac1a3a5c9ad307af1eb2f52ec93a3f053517f2e20178681653718571fd',
                 cloud='9c455218677481a9159ed3aea92e0f86b142ab05ef89d0497fd1601af17c0e02',
                 payload='e9c546477dd75ea6c019243509ee295639b96b4fc8b929080d3e62d6bfbe3a4b',
                 width=489, height=419, year=2021, center=[9.6299545, 46.6058625]),
}
CELL = np.dtype([('bed', '<i2'), ('top', '<i2'), ('confidence', 'u1'),
                 ('lower', 'u1'), ('density', 'u1'), ('count', 'u1')])
assert CELL.itemsize == 8

# Hashes in the official STAC catalogue for the 2025 0.1 m LV95 products.
# The raster spacing is not the actual optical resolution over the Alps.
IMAGERY = {
    '2766-1163': 'c7912103d7da7f08325a366746602b7deb1a4ccbb11877651e7e36fa133021eb',
    '2766-1164': '411409cea12753fff4fa606b195add6f9a4346adef1fdfed4ef6acb02835bd45',
    '2767-1163': 'e93db7449315e58d0a6cf502d59985c7cb4b787a8ca153b2d4749bf308c32bb5',
    '2767-1164': 'b63cea6080ec81b40ee2dd8b3777f4193e3660fb3df9975e75a38fca39519a4c',
    '2768-1163': '2fb13926c7bf5026dbdffec3dcffe7335ac9a61151fcc44eb6541d6e7755c774',
    '2768-1164': 'bdd30a855dcfeb68f820b138513890e7c0f3d50f1e211c8c6de0bf94fd89dbc0',
}


def photo_url(tile):
    key = f'swissimage-dop10_2025_{tile}'
    return f'https://data.geo.admin.ch/ch.swisstopo.swissimage-dop10/{key}/{key}_0.1_2056.tif'


def photo_source(tile, folder):
    url = photo_url(tile)
    if folder:
        buf = (folder/url.rsplit('/', 1)[1]).read_bytes()
    else:
        with urlopen(url, timeout=90) as response:
            buf = response.read(100_000_000)
    if hashlib.sha256(buf).hexdigest() != IMAGERY[tile]:
        raise ValueError(f'SWISSIMAGE {tile}: unexpected file or incomplete download ({len(buf)} bytes)')
    print('SWISSIMAGE', tile, len(buf), 'bytes verified', flush=True)
    return tile, buf


def photo(name, folder):
    """Reproject one continuous LV95 mosaic, never a stretched WGS84 bounding box."""
    import rasterio
    from rasterio.warp import reproject, Resampling
    from rasterio.transform import from_bounds
    from rasterio.windows import Window
    from pyproj import Transformer
    from PIL import Image
    site = SITES[name]
    w, h = site['width'], site['height']
    lon, lat = site['center']
    local = f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +type=crs'
    target = (-w/2, -h/2, w/2, h/2)
    box = Transformer.from_crs(local, 2056, always_xy=True).transform_bounds(*target)
    west, south = int(box[0])-2, int(box[1])-2
    east, north = int(box[2])+3, int(box[3])+3
    mosaic = np.zeros((3, 10*(north-south), 10*(east-west)), dtype='u1')
    tiles = [f'{x}-{y}' for x in range(west//1000, east//1000+1)
             for y in range(south//1000, north//1000+1)]
    covered = 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        for key, buf in pool.map(lambda k: photo_source(k, folder), tiles):
            with rasterio.MemoryFile(buf) as f, f.open() as src:
                left, bottom = [int(t)*1000 for t in key.split('-')]
                right, top = left+1000, bottom+1000
                if (src.crs.to_epsg() != 2056 or not np.allclose(src.res, (.1, .1))
                        or not np.allclose(src.bounds, (left, bottom, right, top), rtol=0, atol=.001)):
                    raise ValueError('Unexpected georeferencing for '+key)
                x1, x2 = max(west, left), min(east, right)
                y1, y2 = max(south, bottom), min(north, top)
                win = Window(10*(x1-left), 10*(top-y2), 10*(x2-x1), 10*(y2-y1))
                mosaic[:, 10*(north-y2):10*(north-y1), 10*(x1-west):10*(x2-west)] = src.read([1,2,3], window=win)
                covered += win.width*win.height
            del buf
    if covered != mosaic.shape[1]*mosaic.shape[2]:
        raise ValueError('Incomplete SWISSIMAGE coverage')
    nx, ny = round(w/.15), round(h/.15)
    img = np.zeros((3, ny, nx), dtype='u1')
    reproject(mosaic, img, src_crs='EPSG:2056', dst_crs=local,
              src_transform=from_bounds(west, south, east, north, mosaic.shape[2], mosaic.shape[1]),
              dst_transform=from_bounds(*target, nx, ny), resampling=Resampling.lanczos, num_threads=2)
    if np.mean(img.max(0)==0) > .001:
        raise ValueError('Unexpected empty pixels in projected SWISSIMAGE')
    out = BytesIO()
    Image.fromarray(img.transpose(1,2,0)).save(out, format='JPEG', quality=95, subsampling=0, optimize=True)
    checksum = publish(DEST/(name+'.jpg'), out.getvalue())
    print('Orthophoto', name, nx, ny, len(out.getvalue()), flush=True)
    return dict(file=name+'.jpg', width=nx, height=ny, sha256=checksum, crs=local, bounds=list(target),
                north_up=True, credit='SWISSIMAGE ©swisstopo', mosaic_year=2025,
                product='https://www.swisstopo.admin.ch/en/orthoimage-swissimage-10',
                terms='https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices',
                sources=[dict(url=photo_url(tile), sha256=IMAGERY[tile]) for tile in tiles])


def publish(path, data):
    checksum = hashlib.sha256(data).hexdigest()
    if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == checksum:
        return checksum
    tmp = path.with_suffix(path.suffix + '.part')
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return checksum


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


def build(name):
    site = SITES[name]
    w, h = site['width'], site['height']
    ny, nx = h*3, w*3
    shape = (ny, nx)
    scene = json.loads((SOURCE / 'world_cache' / (site['scene']+'.scene.json')).read_bytes())
    mesh = np.fromfile(SOURCE/'relief'/(scene['terrain']+'.bin'), dtype='<f4').reshape(scene['shape'])
    cloud = np.load(SOURCE/'cloud_sources'/(site['cloud']+'.npy'), mmap_mode='r', allow_pickle=False)
    if (scene['revision'] != site['revision'] or hashlib.sha256(mesh).hexdigest() != scene['terrain']
            or hashlib.sha256(cloud).hexdigest() != site['payload']):
        raise ValueError('Source differs from the audited scene')
    print(name, 'point returns', len(cloud), 'output cells', shape, flush=True)
    bed = height_at(mesh, (np.arange(nx)[None, :]+.5)/nx, (np.arange(ny)[:, None]+.5)/ny)
    # Extremely steep steps make height above a single-valued grid ambiguous.
    # Require stronger support there. Ground/unknown returns are never promoted.
    relief = maximum_filter(bed, 3) - minimum_filter(bed, 3)
    limit = .40 + np.clip(relief-.78, 0., 15.) * .65
    top = np.zeros(shape, 'f4')
    density = np.zeros(shape, 'i4')
    other = np.zeros(shape, 'i4')
    layers = []
    for start in range(0, len(cloud), 400000):
        q = cloud[start:start+400000]
        u = q['x'].astype('f8')/w + .5
        v = q['y'].astype('f8')/h + .5
        k = (np.clip((v*ny).astype('i4'), 0, ny-1) * nx
             + np.clip((u*nx).astype('i4'), 0, nx-1))
        plant = (q['cls'] >= 3) & (q['cls'] <= 5)
        np.add.at(other.ravel(), k[~plant], 1)
        z = q['z'][plant] - height_at(mesh, u[plant], v[plant])
        k = k[plant]
        keep = (z >= limit.ravel()[k]) & (z < 70)
        k, z = k[keep], z[keep]
        layers.append((k, z))
        np.maximum.at(top.ravel(), k, z)
        np.add.at(density.ravel(), k, 1)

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
    out = np.zeros(shape, CELL)
    for field, arr in (('bed', bed), ('top', bed+profile)):
        scaled = np.rint(arr*100)
        if not np.isfinite(scaled).all() or scaled.max()>32767 or scaled.min()<-32768:
            raise ValueError('Height outside signed centimetre range')
        out[field] = scaled
    out['confidence'] = byte(confidence)
    out['count'] = density.clip(0, 255)
    out['density'] = byte(np.where(ok, 1.-np.exp(-.85*filtered), 0.))
    out['lower'] = byte(np.where(out['density']>0, lower, 0.))
    if not np.array_equal(out['top'] > out['bed'], out['confidence'] > 0):
        raise ValueError('Empty vegetation mask disagrees with geometry')
    checksum = publish(DEST / (name+'.bin'), out.tobytes())
    record = dict(**site, shape=list(shape), sha256=checksum, source_ground=scene['terrain'],
                  returns=len(cloud), measured_cells=int(keep.sum()), interpolated_cells=int(fill.sum()),
                  rejected_cells=int((measured & ~keep).sum()),
                  low_measured_cells=int((keep & (out['top']-out['bed']>=50) & (out['top']-out['bed']<=280)).sum()),
                  max_height_m=round(float(profile.max()), 3), lower_cells=int((out['density']>0).sum()))
    print(name, record['measured_cells'], 'measured cells,', record['interpolated_cells'], 'filled', flush=True)
    return record


def verify():
    """Use only shipped files. Check encoding, orientation, a known cliff and two crowns."""
    from PIL import Image
    data = json.loads((DEST/'manifest.json').read_bytes())
    if data['format'] != 'scenery/1':
        raise ValueError('Unknown scenery layout')
    for name, site in SITES.items():
        m = data['sites'][name]
        if any(m.get(k) != v for k, v in site.items()):
            raise ValueError('Survey identity mismatch for '+name)
        shape = (site['height']*3, site['width']*3)
        cells = np.fromfile(DEST/(name+'.bin'), CELL).reshape(shape)
        if list(shape) != m['shape'] or hashlib.sha256(cells).hexdigest() != m['sha256']:
            raise ValueError('Invalid grid or SHA-256 for '+name)
        height = cells['top'].astype('i4') - cells['bed']
        valid = cells['confidence']>0
        measured = cells['count']>0
        if (np.any(height<0) or not np.array_equal(valid, height>0)
                or np.any(~valid & (measured | (cells['density']>0)))
                or int(measured.sum()) != m['measured_cells']
                or int((valid & ~measured).sum()) != m['interpolated_cells']
                or int(((height>=50) & (height<=280) & measured).sum()) != m['low_measured_cells']):
            raise ValueError('Inconsistent encoded cells for '+name)
        if name == 'hill':
            for x, y, vegetated in [(-78.25, -38, True), (-206.75, 35.75, True), (150.9682, 30.99489, False)]:
                col, row = round(x*3+(shape[1]-1)/2), round(y*3+(shape[0]-1)/2)
                z = height[row-3:row+4, col-3:col+4]
                if (vegetated and z.max()<280) or (not vegetated and z.max()>0):
                    raise ValueError('Unexpected vegetation near '+str((x, y)))
        if 'orthophoto' in m:
            photo_info = m['orthophoto']
            raw = (DEST/(name+'.jpg')).read_bytes()
            if hashlib.sha256(raw).hexdigest() != photo_info['sha256']:
                raise ValueError('Invalid SWISSIMAGE digest for '+name)
            with Image.open(BytesIO(raw)) as img:
                img.load()
                if img.size != (photo_info['width'], photo_info['height']) or img.mode!='RGB':
                    raise ValueError('Invalid orthophoto geometry for '+name)
        print(name, 'ok', shape, 'verified cells:', height.size, 'orthophoto:', 'orthophoto' in m)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    photos = parser.add_mutually_exclusive_group()
    photos.add_argument('--swissimage', action='store_true', help='Fetch six verified 2025 orthophoto tiles from swisstopo')
    photos.add_argument('--photo-dir', type=Path, help='Build offline from six already downloaded .tif files')
    photos.add_argument('--verify', action='store_true', help='Verify delivered scenery offline without modifying it')
    parser.add_argument('--photos-only', action='store_true', help='Reuse the checked local point layers')
    args = parser.parse_args()
    if args.photos_only and not (args.swissimage or args.photo_dir):
        parser.error('--photos-only requires --swissimage or --photo-dir')
    if args.verify:
        return verify()
    DEST.mkdir(parents=True, exist_ok=True)
    manifest = dict(format='scenery/1', units='metres', order='south to north, west to east',
                    step_m=1/3, sample='cell centre', channels=['i16le ground z cm','i16le canopy z cm',
                    'u8 coverage confidence','u8 lower height fraction','u8 lower density','u8 accepted count'],
                    credit='swissSURFACE3D + swissALTI3D ©swisstopo',
                    low_measured_cells_definition='cells with at least one accepted return and encoded top 0.50 to 2.80 m above ground',
                    use='visual only, not a collision model', sites={})
    previous = DEST/'manifest.json'
    saved = json.loads(previous.read_bytes())['sites'] if previous.is_file() else {}
    for key, site in SITES.items():
        if args.photos_only:
            entry = saved[key]
            if (hashlib.sha256((DEST/(key+'.bin')).read_bytes()).hexdigest()!=entry['sha256']
                    or entry['revision']!=site['revision']):
                raise ValueError('Build the current survey first')
        else:
            entry = build(key)
        if args.swissimage or args.photo_dir:
            entry['orthophoto'] = photo(key, args.photo_dir)
        elif 'orthophoto' in saved.get(key, {}):
            existing = saved[key]['orthophoto']
            path = DEST/(key+'.jpg')
            if path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest()==existing['sha256']:
                entry['orthophoto'] = existing
        manifest['sites'][key] = entry
    publish(DEST/'manifest.json', (json.dumps(manifest, ensure_ascii=False, indent=2)+'\n').encode())


if __name__ == '__main__':
    main()
