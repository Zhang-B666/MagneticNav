"""Exercise the imagery builder without starting the simulation or writing to the library.

Use --online once if the dedicated output/r23/imagery-test cache is empty.
The normal run denies all HTTP requests, including retries and fallbacks.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch
from contextlib import nullcontext

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT/'geo_vendor'),str(ROOT)]
import numpy as np
from PIL import Image
from scipy.signal import fftconvolve
import scenery_imagery as imagery
import surface_photo

OUTPUT = ROOT/'output/r23/imagery-test'
ASSETS = ROOT/'user_workspace'
SERVER = SimpleNamespace(DATA=OUTPUT,SCENERY_TILE_CACHE=OUTPUT/'tiles')


def extent(lat,lon):
    return dict(kind='terrain',id='imagery_test',preview=dict(x=[-300,300],y=[-200,200]),
                manifest=dict(origin=[0,0,0],crs=f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +type=crs'))


def inspect(site,folder):
    started=time.monotonic()
    meta=imagery.build(SERVER,site,folder)
    elapsed=time.monotonic()-started
    img=Image.open(folder/'photo.jpg')
    assert img.size==(meta['width'],meta['height'])
    q=np.asarray(img)
    edges=np.concatenate((q[0],q[-1],q[:,0],q[:,-1]))
    report=dict(time_s=round(elapsed,3),result=meta,crs=site['manifest']['crs'],
                bounds_m=[site['preview'][k][i] for i in (0,-1) for k in ('x','y')],
                black_edge_pixels=int(np.sum(edges.max(axis=1)==0)),
                photo_sha256=hashlib.sha256((folder/'photo.jpg').read_bytes()).hexdigest())
    if site['id']=='imagery_test':
        assert 'NAIP Plus' in meta['credit'] and img.size==(1000,667)
        report['endpoint']=imagery.NAIP
        return report
    assert meta['context']['size']==2400 and meta['context']['side']==481 and img.size==(4096,4096)
    outer=Image.open(folder/'context.jpg')
    assert outer.size==(3000,3000)
    a=np.asarray(img.convert('L').resize((750,750),Image.Resampling.LANCZOS),dtype='f4')
    b=np.asarray(outer.convert('L').crop((1125,1125,1875,1875)),dtype='f4')
    c=fftconvolve(a-a.mean(),(b-b.mean())[::-1,::-1])
    report['peak_offset_pixels']=(np.array(np.unravel_index(np.argmax(c),c.shape))-np.array(a.shape)+1).tolist()
    report['centre_corr']=float(np.corrcoef(a.ravel(),b.ravel())[0,1])
    assert report['peak_offset_pixels']==[0,0] and report['centre_corr']>.8
    heights=np.fromfile(folder/'context.bin',dtype='<i2').reshape(481,481)/10
    raw=ASSETS/'relief'/(site['manifest']['relief']+'.bin')
    ground=np.memmap(raw,dtype='<f4',mode='r',shape=(1201,1201))[::-10,::10]
    err=np.abs(heights[180:301,180:301]-ground)
    report.update(nodes=int(err.size),median_abs_difference_m=float(np.median(err)),max_abs_difference_m=float(err.max()))
    assert report['median_abs_difference_m']<1
    return report


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--online',action='store_true')
    args=parser.parse_args()
    OUTPUT.mkdir(parents=True,exist_ok=True)
    swiss=json.loads((ASSETS/'assets/asset_b27caf2a9846.json').read_bytes())
    negative=extent(49.2827,-123.1207)  # Vancouver, Canada, inside the loose geographic prefilter.
    guard=nullcontext() if args.online else patch('requests.sessions.Session.request',side_effect=AssertionError('unexpected network'))
    with guard as network:
        report=dict(online_allowed=args.online,swiss=inspect(swiss,OUTPUT),seattle=inspect(extent(47.6205,-122.3493),OUTPUT/'seattle'))
        with tempfile.TemporaryDirectory(dir=OUTPUT) as temp:
            # The NAIP response itself is real. Stop before a satellite request.
            with patch.object(surface_photo,'lookup',side_effect=ValueError('stop at fallback')) as stop:
                try:
                    imagery.build(SERVER,negative,Path(temp))
                except ValueError:
                    pass
                else:
                    raise AssertionError('Accepted a blank NAIP image outside its coverage')
                assert stop.call_count==1 and not (Path(temp)/'photo.jpg').exists()
                report['vancouver_naip_rejected_fallback_called']=True
        if not args.online:
            assert network.call_count==0
            report['http_requests']=0
    print(json.dumps(report,ensure_ascii=False,indent=2))
    (OUTPUT/'validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')


if __name__=='__main__':
    main()
