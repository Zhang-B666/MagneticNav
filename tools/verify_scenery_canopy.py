"""Read-only source regression for scenery_canopy. All builds use temporary paths.

Pass --existing to compare against the bundled forest and an already built
local test tile. No server or network access.
"""
import base64
import io
import json
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT),str(ROOT/'geo_vendor')]
import laspy
import numpy as np
import scenery_canopy as canopy
from runtime_guard import write_json
from survey import ingest


def raster(folder, meta):
    data = np.fromfile(folder/'canopy.bin',canopy.CELL).reshape(meta['rows'],meta['columns'])
    assert data.nbytes==meta['bytes']==data.size*8
    h = data['top'].astype('i4')-data['bed']
    assert (h>=0).all() and np.array_equal(h>0,data['confidence']>0)
    assert int((h>0).sum())==meta['vegetated_cells']
    assert int((data['count']>0).sum())==meta['measured_cells']
    assert not np.any((data['density']>0)&(h==0))
    return data


def upload(folder, extension):
    # Genuine laspy writer + project's actual LAS/LAZ import, including the
    # full resolution cloud and independent, voxel-thinned display block.
    folder.mkdir()
    (folder/'assets').mkdir()
    def load(cfg):
        with np.load(cfg['terrain']['path']) as raw:
            return {k:raw[v].tolist() for k,v in [('x','x_m'),('y','y_m'),('z','elevation_m')]}
    server = SimpleNamespace(DATA=folder,ROOT=ROOT,write_json=write_json,
                             finite=lambda v,*args:float(v),load_terrain=load,terrain_view=lambda item,n:item)
    grid = np.arange(-15,15.1,.5)
    x,y = np.meshgrid(grid,grid)
    rows = [np.column_stack((x.ravel(),y.ravel(),np.zeros(x.size),np.full(x.size,2)))]
    for cls,sx,sy,z in [(3,-8,8,1.4),(4,0,8,4),(5,8,8,11),(6,0,-8,7),(7,8,-8,4)]:
        inside = (x-sx)**2+(y-sy)**2<=2.5**2
        n = int(inside.sum())
        rows.append(np.column_stack((x[inside],y[inside],np.full(n,z),np.full(n,cls))))
    X,Y,Z,C = np.vstack(rows).T
    scan = laspy.create(point_format=3,file_version='1.2')
    scan.x=X+1200
    scan.y=Y+200
    scan.z=Z+1500
    scan.classification=C.astype('u1')
    buf = io.BytesIO()
    scan.write(buf,do_compress=extension=='laz')
    site = ingest(server,dict(ground=dict(name='test.'+extension,data=base64.b64encode(buf.getvalue()).decode())))
    before = json.dumps(site)
    result = canopy.build(server,site,folder/'test')
    assert json.dumps(site)==before and result['origin']=='local_cloud' and result['returns']==len(C)
    data = raster(folder/'test', result)
    north,south = data[len(data)//2:],data[:len(data)//2]
    assert (south['confidence']==0).all()
    for group in np.array_split(north,3,axis=1):
        assert (group['count']>0).sum()>15
    print('PASS',extension,result['returns'],result['measured_cells'])
    return result


def safety(folder):
    box=(-300.,-300.,300.,300.)
    for crs in ('LOCAL_ENU','EPSG:4326','not-a-crs',None):
        assert not canopy._swiss_projection(dict(vertical='LN02',crs=crs,origin=[0,0,0]),box)
    assert not canopy._swiss_projection(dict(vertical='LN02',crs='EPSG:2056',origin=[0,0,0]),box)
    assert not canopy._swiss_projection(dict(vertical='LN02',crs='EPSG:2056',origin=[2767800,1164200,0],units='ft'),box)
    box = [-20.,20.]
    server=SimpleNamespace(DATA=folder)
    x,y=np.meshgrid(np.linspace(-20,20,121),np.linspace(-20,20,121))
    z=np.where(x<-10,-(x+10)*5,0.)
    surface=z.copy()
    surface[(x>3)&(x<17)&(abs(y)<7)] += 8
    surface[x<-11] += 7
    surface += np.maximum(0,1-(x**2+(y-11)**2)/20)*6
    p=dict(x=box,y=box,z=z,surface=surface)
    assert canopy.build(server,dict(preview=p,manifest=dict(surface_method='guard')),folder/'bad') is None
    assert canopy.build(server,dict(preview=dict(x=box,y=box)),folder/'missing') is None
    r=canopy.build(server,dict(preview=p,manifest={}),folder/'height')
    data = raster(folder/'height',r)
    glow = data['confidence']>0
    assert glow[80:110,45:75].any()
    assert not glow[:, :25].any() and not glow[36:84,68:115].any()
    assert not data['count'].any() and not data['lower'].any()
    print('PASS unsupported georeferencing, guard, cliff, flat roof and estimated crown')


def existing(folder):
    root=ROOT/'user_workspace'
    report={}
    for key in ['asset_55f99a700fc9','asset_b27caf2a9846']:
        source = json.loads((root/'assets'/(key+'.json')).read_bytes())
        world = folder/key
        (world/'relief').mkdir(parents=True)
        path=source['manifest']['relief']+'.bin'
        shutil.copyfile(root/'relief'/path,world/'relief'/path)
        result=canopy.build(SimpleNamespace(DATA=world),source,world/'test')
        a=raster(world/'test',result)['confidence']>0
        assert result['source']=='height' and a.any() and not result['measured_cells'] and not result['lower_cells']
        laser=ROOT/('dist/mission/scenery/forest.bin' if key.endswith('fc9') else 'output/r23/canopy-test/canopy.bin')
        if laser.is_file():
            b=np.fromfile(laser,canopy.CELL).reshape(a.shape)['confidence']>0
            result.update(overlap=int((a&b).sum()),laser_cells=int(b.sum()),height_cells=int(a.sum()))
        report[key]=result
        print('PASS height only',key,result['vegetated_cells'],flush=True)
    output=ROOT/'output/r23/canopy-test'
    output.mkdir(parents=True,exist_ok=True)
    write_json(output/'no-las.json',report)
    for key in ['asset_55f99a700fc9','asset_4cbf22aa2936']:
        source=json.loads((root/'assets'/(key+'.json')).read_bytes())
        result=canopy.build(SimpleNamespace(DATA=root),source,folder/'cached')
        assert result['origin']==('paired_crop' if key.endswith('fc9') else 'local_cloud')
        if result['origin']=='paired_crop':
            assert all(v.startswith('swisssurface3d_2020_') for v in result['tiles']) and result['tiles']
        assert result['measured_cells']>50000
        raster(folder/'cached',result)
        print('PASS full resolution',key,result['origin'],result['measured_cells'],flush=True)
        report[key+'_classified']=result
    return report


if __name__=='__main__':
    with tempfile.TemporaryDirectory(prefix='r23-canopy-') as tmp:
        home=Path(tmp)
        report={ext:upload(home/ext,ext) for ext in ('las','laz')}
        safety(home)
        if '--existing' in sys.argv:
            report.update(existing(home))
            write_json(ROOT/'output/r23/canopy-test/checks.json',report)
