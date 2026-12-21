"""Project official Swiss data for the two visual surroundings only.
Run with the bundled Python to refresh local files. --photos-only keeps the
existing terrain geometry. --verify checks the delivered files fully offline.
These files are never read by the flight solver.
"""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse, hashlib, io, math, re, sys, json, time, threading
ROOT = Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'geo_vendor'),str(ROOT)]
import requests, numpy as np
from PIL import Image
from rasterio.transform import from_bounds
from rasterio.warp import transform_bounds, reproject, Resampling
from reconstruction import read_tile, HEADERS

OUT=ROOT/'dist/mission/scenery'
SITES={'forest':'d16fe3a7af6e','hill':'4cbf22aa2936'}
TEMPLATE='https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.swissimage/default/current/3857/17/{x}/{y}.jpeg'
local=threading.local()
cache={}


def fetch(coords):
    if not hasattr(local,'session'):
        local.session=requests.Session()
    x,y=coords
    for attempt in range(3):
        try:
            r=local.session.get(TEMPLATE.format(x=x,y=y),headers=HEADERS,timeout=(7,16))
            r.raise_for_status()
            with Image.open(io.BytesIO(r.content)) as im:
                if im.size!=(256,256) or im.format!='JPEG':
                    raise ValueError('Unexpected tile format')
                pixels=np.array(im.convert('RGB'))
            if pixels.std()<2 or np.mean(pixels.min(axis=2)==255)>.1:
                raise ValueError('Blank SWISSIMAGE tile')
            return coords,pixels,len(r.content)
        except (requests.RequestException,ValueError,OSError):
            if attempt==2:raise
            time.sleep(1.5*(attempt+1))


def aerial(crs,bounds,pool):
    radius=6378137*math.pi
    span=2*radius/(1<<17)
    pad=5*span/256
    west,south,east,north=transform_bounds(crs,3857,*bounds)
    x0,x1=(math.floor((radius+x)/span) for x in (west-pad,east+pad))
    y0,y1=(math.floor((radius-y)/span) for y in (north+pad,south-pad))
    tiles=[(x,y) for y in range(y0,y1+1) for x in range(x0,x1+1)]
    missing=[pair for pair in tiles if pair not in cache]
    if len(tiles)>196:
        raise ValueError('Context tile count out of bounds')
    print(len(tiles),'tiles,',len(missing),'new',flush=True)
    for i,(key,pixels,n) in enumerate(pool.map(fetch,missing),1):
        cache[key]=(pixels,n)
        if i%50==0:print(i,'downloaded',flush=True)
    sheet=np.empty(((y1-y0+1)*256,(x1-x0+1)*256,3),dtype='u1')
    for x,y in tiles:
        r,c=(y-y0)*256,(x-x0)*256
        sheet[r:r+256,c:c+256]=cache[x,y][0]
    # Reproject all bands at once. Preserve a guard band at all edges for
    # Lanczos interpolation. A sentinel in the alpha band detects any gaps.
    src=from_bounds(x0*span-radius,radius-(y1+1)*span,(x1+1)*span-radius,
                    radius-y0*span,sheet.shape[1],sheet.shape[0])
    side=round(((east-west)+(north-south))*128/span)
    dst=from_bounds(*bounds,side,side)
    out=np.zeros((4,side,side),dtype='u1')
    reproject(sheet.transpose(2,0,1),out,src_crs=3857,src_transform=src,
              dst_crs=crs,dst_transform=dst,dst_alpha=4,
              resampling=Resampling.lanczos,num_threads=2)
    if not np.all(out[3]==255):
        raise ValueError('Incomplete coverage of context')
    rgb=out[:3].transpose(1,2,0)
    info=dict(url=TEMPLATE,zoom=17,x=[x0,x1],y=[y0,y1],tile_count=len(tiles),
              bounds=list(bounds),step_m=(bounds[2]-bounds[0])/side,north_up=True,
              product='https://www.swisstopo.admin.ch/en/orthoimage-swissimage-10',
              terms='https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices')
    return rgb,info


def elevations(name,lat,lon,z0):
    crs=f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m +type=crs'
    half=1200
    step=5
    side=2*half//step+1
    edge=half+step*.5
    est=(-edge,-edge,edge,edge)
    area=transform_bounds(crs,4326,*est)
    box=transform_bounds(crs,2056,*est)
    tr=from_bounds(*est,side,side)
    url='https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swissalti3d/items'
    result=requests.get(url,params={'bbox':','.join(map(str,area)), 'limit':100},headers=HEADERS,timeout=25)
    result.raise_for_status()
    products={}
    for f in result.json()['features']:
        match=re.fullmatch(r'swissalti3d_(\d{4})_(\d{4})-(\d{4})',f['id'])
        if not match:continue
        year,x,y=map(int,match.groups())
        if x*1000>=box[2] or y*1000>=box[3] or (x+1)*1000<=box[0] or (y+1)*1000<=box[1]:continue
        file=f['id']+'_2_2056_5728.tif'
        if file in f['assets'] and year>products.get((x,y),(0,))[0]:
            products[x,y]=year,f['assets'][file]['href']
    dem=np.full((side,side),np.nan,dtype=np.float32)
    def read(item):
        link=item[1]
        for attempt in range(3):
            try:return read_tile(link,dem,tr,crs)
            except Exception:
                if attempt==2:raise
    with ThreadPoolExecutor(4) as pool:
        for buffer in pool.map(read,products.values()):np.fmax(dem,buffer,out=dem)
    print(name,'tiles',len(products),'missing',np.isnan(dem).sum(),flush=True)
    assert np.isfinite(dem).all()
    record=dict(crs=crs,origin=[0,0,z0],side=side,step_m=step,half_m=half,
                orientation='north first, local Z in decimetres',tiles=[a[1] for a in products.values()])
    return record,np.rint((dem-z0)*10).astype('<i2').tobytes()


def verify(name,record,raw,jpg):
    if (record['side'],record['step_m'],record['half_m'],len(raw))!=(481,5,1200,481*481*2):
        raise ValueError('Unexpected terrain grid')
    if hashlib.sha256(raw).hexdigest()!=record['terrain_sha256'] or hashlib.sha256(jpg).hexdigest()!=record['image_sha256']:
        raise ValueError('Context checksum failed')
    with Image.open(io.BytesIO(jpg)) as im:
        w,h=im.size
        if [h,w]!=record['image_size'] or w!=h or not 2850<=w<=3050:
            raise ValueError('Unexpected image size')
        mono=np.asarray(im.convert('L'))
        for border in (mono[:3],mono[-3:],mono[:,:3],mono[:,-3:]):
            if np.mean(border<2)>.005 or np.mean(border>253)>.005:
                raise ValueError('Black or white border')
        print(name,w,h,'outside-edge checks passed',flush=True)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    mode=parser.add_mutually_exclusive_group()
    mode.add_argument('--photos-only',action='store_true')
    mode.add_argument('--verify',action='store_true')
    args=parser.parse_args()
    outputs={}
    with ThreadPoolExecutor(6) as pool:
        for name,identifier in SITES.items():
            base=OUT/(name+'-context')
            if args.photos_only or args.verify:
                record=json.loads(base.with_suffix('.json').read_bytes())
                raw=base.with_suffix('.bin').read_bytes()
            else:
                metadata=json.loads((ROOT/'user_workspace/assets'/('asset_'+identifier+'.json')).read_bytes())['manifest']
                x,y=metadata['center']
                record,raw=elevations(name,y,x,metadata['origin'][2])
            if args.verify:
                verify(name,record,raw,base.with_suffix('.jpg').read_bytes())
                continue
            half=record['half_m']
            rgb,info=aerial(record['crs'],(-half,-half,half,half),pool)
            buf=io.BytesIO()
            Image.fromarray(rgb).save(buf,'JPEG',quality=94,subsampling=0,optimize=True)
            jpg=buf.getvalue()
            record.update(credit='SWISSIMAGE ©swisstopo · swissALTI3D ©swisstopo',
                          image_size=list(rgb.shape[:2]),imagery=info,
                          terrain_sha256=hashlib.sha256(raw).hexdigest(),
                          image_sha256=hashlib.sha256(jpg).hexdigest())
            verify(name,record,raw,jpg)
            if not args.photos_only:outputs[base.with_suffix('.bin')]=raw
            outputs[base.with_suffix('.jpg')]=jpg
            outputs[base.with_suffix('.json')]=(json.dumps(record,indent=2,ensure_ascii=False)+'\n').encode('utf-8')
    if outputs:
        print(len(cache),'unique WMTS tiles,',sum(v[1] for v in cache.values()),'downloaded bytes')
        OUT.mkdir(parents=True,exist_ok=True)
        # Both mosaics must pass validation before replacing any prior file.
        for path,buf in outputs.items():
            part=path.with_suffix(path.suffix+'.part')
            try:
                part.write_bytes(buf)
                part.replace(path)
            finally:
                part.unlink(missing_ok=True)

if __name__=='__main__':
    main()
