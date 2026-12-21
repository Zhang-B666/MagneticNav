"""Run in the bundled interpreter. No writes to the user's run archive."""
import json, os, sys, tempfile, io, base64
from pathlib import Path
from collections import Counter
import numpy as np
sys.path[:0]=[str(Path(__file__).parent),str(Path(__file__).parent/'geo_vendor')]

def check(root):
    os.environ["AEROMAG_WORKSPACE"]=str(root)
    import server as s, survey as lab, rasterio as rio, laspy
    def encode(name,b):
        return dict(name=name,data=base64.b64encode(b).decode())
    def tif(z,dx=0):
        with rio.MemoryFile() as mf:
            with mf.open(driver="GTiff",width=65,height=65,count=len(z),dtype=z.dtype,crs='EPSG:32612',
                         transform=rio.transform.from_origin(422000+dx,4400000,2,2)) as f:f.write(z)
            return encode("survey.tif",mf.read())
    y,x=np.mgrid[:65,:65];ground=(100.+x*.1+y*.1)[None];surface=ground.copy();surface[:,24:41,23:43]+=42
    b=dict(ground=tif(ground),surface=tif(surface),ortho=tif(np.ones((3,65,65),'uint8')*160),vertical="test")
    item=lab.ingest(s,b)
    v=item["preview"]
    assert np.isclose(np.max(np.subtract(v['surface'],v['z'])),42) and v['ortho'].startswith('data:image/')
    assert np.isclose(v['z'][0][0],0) and np.isclose(v['z'][0][-1],6.4)
    print("PASS co-registered DTM, DSM, orthophoto and projection",item['manifest']['origin'])
    try:lab.ingest(s,dict(b,surface=tif(surface,1)))
    except ValueError:pass
    else:raise AssertionError('shifted surface should be rejected')
    ground[0,0,0]=np.nan
    try:lab.ingest(s,dict(b,ground=tif(ground)))
    except ValueError:pass
    else:raise AssertionError('missing sample should be rejected')
    p=lab.ingest(s,dict(b,crop=[20,20,80,80]))
    assert p['grid_limit']==39
    print("PASS shifted-raster rejection, missing data rejection and crop")
    pts=laspy.create(point_format=3,file_version="1.2")
    pts.x=x.ravel()*2;pts.y=y.ravel()*2;pts.z=102+np.sin(x.ravel()*.01);pts.classification=np.full(x.size,2,dtype=np.uint8)
    for compressed in (False,True):
        out=io.BytesIO();pts.write(out,do_compress=compressed)
        laser=lab.ingest(s,dict(ground=encode('ground.laz' if compressed else 'ground.las',out.getvalue())))
        assert laser['preview']['source'].startswith('Survey') and laser['manifest']['max_ground_distance_m']<1.5
    print('PASS classified LAS / LAZ')
    opts=dict(count=1,lines=3,height=12,speed=4)
    req=dict(draft=dict(terrain_asset=item['id']),options=opts)
    opts["policy"]='bare'
    risk=lab.preview(s,req)['min_clearance']
    opts["policy"]='safe'
    clear=lab.preview(s,req)['min_clearance']
    print('TEST same course bare / surface clearance',risk,clear)
    assert risk<0 and clear>=11.99
    opts.update(count=2)
    a,b=lab.preview(s,req)['paths']
    assert max(row[1] for row in a)<min(row[1] for row in b)
    print('PASS route envelope and aircraft partition')

def check_result(r):
    p=r['packets']
    assert len(p)==len({(q['uav'],q['seq']) for q in p})==len({q['id'] for q in p})
    valid=[q for q in p if q['arrival'] is not None]
    if r["options"].get("array"):
        from scipy.spatial.transform import Rotation
        assert r['received_observations']==len(valid)*4 and r['observations']==len(p)*4
        lever=np.asarray(r['audit']['lever_arms_m'])
        np.testing.assert_allclose(lever,np.vstack([np.zeros(3),np.eye(3)*.5]),atol=1e-8)
        rotations=Rotation.from_quat([q['quat'] for q in p]).as_matrix()
        predicted=np.asarray([q['pos'] for q in p])[:,None,:]+np.einsum('nij,kj->nki', rotations,lever)
        actual=np.asarray([[sensor['pos'] for sensor in q['probes']] for q in p])
        np.testing.assert_allclose(predicted,actual,atol=1e-7,rtol=0)
        assert all(q['nt']==q['probes'][0]['nt'] and [k['sensor'] for k in q['probes']]==list(range(4)) for q in p)
        print("PASS array geometry and packet accounting", r["observations"],r["received_observations"])
    assert r['received']==len(valid)
    assert all(q['t']<=q['send']<=q['arrival']<=q['used']<=r['duration'] for q in valid)
    assert all(q['arrival'] is not None or 'used' not in q for q in p)
    if r['options'].get('retry') and r['options'].get('outage'):
        late=[q for q in p if 10<=q['t']<25]
        assert late and all(q['send']>=25 for q in late)
        print('delayed packets',len(late))
    print(r['id'],r.get('completed_route'),r['options']['backend'],r['options']['radio'],len(p),len(valid),Counter(q['uav'] for q in valid))

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as temp:check(Path(temp))
    for n in ['twin','radio','array-flight','outcrop/flight']:
        check_result(json.loads((Path(__file__).parent/'dist'/(n+'.json')).read_bytes())['result'])
    for name in sys.argv[1:]:check_result(json.loads(Path(name).read_bytes()))

