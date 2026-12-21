"""Check three candidate footprints against the unthinned Swiss lidar archives.

Run with the delivery Python. Reads only the project workspace source files and
writes the evidence summary to output/r23. Does not import or start server.py.
"""
from collections import Counter
import json
from pathlib import Path
import re
import sys

import numpy as np
from scipy.ndimage import map_coordinates

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from scenery_canopy import _block, _tiles, _swiss_chunks, height_at

ASSET = 'asset_b27caf2a9846'
SCENE = '43f5c62bf23f13e576a41561c7a1b52104a2160265a0a12603a0bee6e54503ba'


def within(x, y, poly):
    """Even–odd polygon membership including an exact edge."""
    mask = np.zeros(len(x),bool)
    edge = mask.copy()
    for (a,b),(c,d) in zip(poly, poly[1:]+poly[:1]):
        if d!=b:
            mask ^= ((y>b)!=(y>d)) & (x < (c-a)*(y-b)/(d-b)+a)
        edge |= ((np.abs((x-a)*(d-b)-(y-b)*(c-a)) < 1.e-9)
                 & (x>=min(a,c)) & (x<=max(a,c)) & (y>=min(b,d)) & (y<=max(b,d)))
    return mask | edge


def counts(classes):
    return {str(int(k)):int(v) for k,v in sorted(Counter(classes).items())}


def run():
    data = ROOT/'user_workspace'
    site = json.loads((data/'assets'/(ASSET+'.json')).read_bytes())
    scene = json.loads((data/'world_cache'/(SCENE+'.scene.json')).read_bytes())
    assert scene['revision']=='95171abec9e6e265797464f8dbb8db02b3731fcc69046ef6f3c6b0e70593fb83'
    p,m = site['preview'],site['manifest']
    mesh,_ = _block(data, m['relief'], [2,*m['render_shape']])
    vis = _block(data, scene['terrain'], scene['shape'])
    box = tuple(p[k][i] for i in (0,-1) for k in ('x','y'))
    w,s,e,n = box
    inputs = _tiles(data/'cloud_sources',m,box)
    if not inputs:
        raise RuntimeError('No local point tiles for this area')
    buildings = scene['buildings']
    assert len(buildings)==3
    groups = [[] for b in buildings]
    areas = [np.asarray(b[0]) for b in buildings]
    count = 0
    for x,y,z,cls in _swiss_chunks(*inputs):
        count += int(np.count_nonzero((x>=w)&(y>=s)&(x<=e)&(y<=n)))
        for j,poly in enumerate(areas):
            a,b = poly.min(axis=0)
            c,d = poly.max(axis=0)
            ids = np.flatnonzero((x>=a)&(x<=c)&(y>=b)&(y<=d))
            if not len(ids):continue
            ids = ids[within(x[ids],y[ids],buildings[j][0])]
            groups[j].append(np.column_stack([x[ids],y[ids],z[ids],cls[ids]]))
    out = dict(asset=ASSET,scene=SCENE,revision=scene['revision'],bounds_m=box,origin=m['origin'],
               vertical=m['vertical'],crs=m['crs'],local_returns=count,
               raw_tiles=[f.name for f in inputs[0]],
               lidar_years=sorted({int(f.name.split('_')[1]) for f in inputs[0]}),
               ground_urls=[url for url in m['source_urls'] if 'swissalti3d' in url],
               ground_years=sorted({int(v) for url in m['source_urls'] for v in re.findall('swissalti3d_([0-9]{4})_',url)}),
               method='All non-withheld LAS returns in each exact footprint. Height above native 0.5 m ground by bilinear interpolation, strict > 2.8 m. Independent check against the rendered mesh.',
               class_key={'1':'unclassified','2':'ground','3':'vegetation','4':'vegetation','5':'vegetation','6':'building'},
               warning='Classification describes the acquisition year. It cannot rule out later construction.',
               buildings=[])
    for j,parts in enumerate(groups):
        x,y,z,cls = np.vstack(parts).T
        u,v = (x-w)/(e-w),(y-s)/(n-s)
        bed = map_coordinates(mesh, (v*(mesh.shape[0]-1),u*(mesh.shape[1]-1)), order=1)
        rendered = height_at(vis,u,v)
        above = z-bed>2.8
        i = int(np.argmax(z-bed))
        out['buildings'].append(dict(index=j+1, source=buildings[j][3],
            box=[*areas[j].min(axis=0),*areas[j].max(axis=0)],
            all_returns=len(cls),all_by_class=counts(cls),high_returns=int(above.sum()),
            high_by_class=counts(cls[above]),render_mesh_high_by_class=counts(cls[z-rendered>2.8]),
            highest=dict(east_m=round(x[i],4),north_m=round(y[i],4),
                         return_z_m=round(z[i],4),ground_z_m=round(float(bed[i]),4),
                         above_ground_m=round(z[i]-bed[i],4),classification=int(cls[i]))))
    dest=ROOT/'output/r23/roof-evidence.json'
    dest.parent.mkdir(exist_ok=True,parents=True)
    dest.write_text(json.dumps(out,indent=2,ensure_ascii=False),encoding='utf8')
    print(json.dumps(out['buildings'],indent=2))


if __name__=='__main__':
    run()
