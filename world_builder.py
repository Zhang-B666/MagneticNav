"""A versioned ENU scene shared by the renderer and collision engine.

The input asset is immutable. Generated objects never become geology samples.
"""
import hashlib,json,math,re,threading,time,uuid
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from pyproj import Transformer
from rasterio.errors import RasterioError
from rasterio.warp import transform_bounds
import requests
import resource_ready
from scene_geometry import compose
from map_sources import HEADERS

_LOCKS=[threading.Lock() for _ in range(32)]
VERSION=8

def land_cover(meta,box):
    from map_sources import sample as read_cog
    ox,oy=meta['origin'][:2]
    area=[v+(ox if i%2==0 else oy) for i,v in enumerate(box)]
    crs=meta['crs']
    x1,y1,x2,y2=transform_bounds(crs,4326,*area)
    if not (0<x2-x1<.2 and 0<y2-y1<.2):raise ValueError('范围错误')
    cols=max(3,math.ceil((box[2]-box[0])/6))
    rows=max(3,math.ceil((box[3]-box[1])/6))
    grid=np.zeros((rows,cols),'u1')
    for x in range(math.floor(x1/3)*3,math.ceil(x2/3)*3,3):
        for y in range(math.floor(y1/3)*3,math.ceil(y2/3)*3,3):
            name=f"{'S' if y<0 else 'N'}{abs(y):02}{'W' if x<0 else 'E'}{abs(x):03}"
            url=f'https://esa-worldcover.s3.eu-central-1.amazonaws.com/v200/2021/map/ESA_WorldCover_10m_2021_v200_{name}_Map.tif'
            layer=read_cog(url,crs,area,cols,rows,categorical=True)[0][::-1]
            grid[layer==10]=2
            grid[layer==80]=3
    return grid

def clip(ring,box):
    for k,limit in enumerate(box):
        if not ring:return []
        axis=k%2
        out=[]
        a=ring[-1]
        for b in ring:
            ia=(a[axis]>=limit) if k<2 else (a[axis]<=limit)
            ib=(b[axis]>=limit) if k<2 else (b[axis]<=limit)
            if ia!=ib:
                f=(limit-a[axis])/(b[axis]-a[axis])
                out.append(tuple(i+(j-i)*f for i,j in zip(a,b)))
            if ib:out.append(b)
            a=b
        ring=out
    return [(round(x,2),round(y,2)) for x,y in ring]

def _osm(path,limit,params=None,deadline=None):
    timeout=(5,18)
    if deadline is not None:
        left=deadline-time.monotonic()
        if left<=0:raise ValueError('跨区水系查询超时')
        timeout=(min(3,left),min(5,left))
    url='https://api.openstreetmap.org/api/0.6/'+path
    with requests.get(url,params=params,headers=HEADERS,timeout=timeout,stream=True) as r:
        r.raise_for_status()
        buf=bytearray()
        for chunk in r.iter_content(65536):
            if deadline is not None and time.monotonic()>deadline:raise ValueError('跨区水系查询超时')
            buf.extend(chunk)
            if len(buf)>limit:raise ValueError('地物过多，请缩小范围')
        return json.loads(buf)['elements']

def _water_relations(elements,ways):
    """A map bbox may return only one way of a long river's outer ring.

    Request complete known water relations only, never a larger bbox. Keep
    supplementary ways out of the general building and road extraction.
    """
    stats=dict(recovered=0,incomplete=0)
    extra=[]
    deadline=time.monotonic()+8
    attempts=0
    for obj in elements:
        tags=obj.get('tags',{})
        if obj['type']!='relation' or tags.get('type')!='multipolygon':continue
        if tags.get('natural')!='water' and tags.get('waterway')!='riverbank':continue
        refs=[m['ref'] for m in obj['members'] if m['type']=='way' and m['role'] in ('outer','inner','')]
        if not refs or all(ref in ways for ref in refs):continue
        if attempts>=2 or len(refs)>300 or time.monotonic()>=deadline:
            stats['incomplete']+=1
            continue
        attempts+=1
        try:
            parts=_osm(f"relation/{int(obj['id'])}/full.json",2_500_000,deadline=deadline)
            available={p['id'] for p in parts if p['type']=='way'}
            if not all(ref in available for ref in refs):raise ValueError('河道边界不全')
        except (OSError,ValueError,KeyError,requests.RequestException):
            stats['incomplete']+=1
            continue
        stats['recovered']+=1
        extra.extend(p for p in parts if p['type'] in ('way','node'))
    return extra,stats

def _inside(x,y,ring):
    hit=False
    u,v=ring[-1]
    for a,b in ring:
        if (b>y)!=(v>y) and x<(u-a)*(y-b)/(v-b)+a:hit=not hit
        u,v=a,b
    return hit

def vectors(meta,box):
    crs=meta['crs']
    ox,oy=meta['origin'][:2]
    bounds=[v+(ox if i%2==0 else oy) for i,v in enumerate(box)]
    area=transform_bounds(crs,4326,*bounds)
    if not 0<area[2]-area[0]<.2 or not 0<area[3]-area[1]<.2:
        raise ValueError('地理范围异常')
    raw=_osm('map.json',30_000_000,params={'bbox':','.join('%.7f'%v for v in area)})
    transform=Transformer.from_crs(4326,crs,always_xy=True).transform
    nodes={}
    ways={}
    for o in raw:
        if o['type']=='node':
            x,y=transform(o['lon'],o['lat'])
            nodes[o['id']]=(x-ox,y-oy)
        elif o['type']=='way':ways[o['id']]=o
    def kind(t):
        if t.get('building') not in (None,'no'):return 'building'
        if t.get('natural')=='water' or t.get('waterway')=='riverbank':return 'water'
        if t.get('landuse')=='forest' or t.get('natural')=='wood':return 'forest'
        if t.get('landuse') in ('grass','meadow') or t.get('leisure')=='park':return 'grass'
        if t.get('highway') and t.get('tunnel','no')=='no' and t.get('area')!='yes':
            return 'road' if t.get('bridge','no')=='no' else 'bridge'
    features=[]
    def add(t,ids,holes=()):
        typ=kind(t)
        if not typ or len(ids)<2 or not all(i in nodes for i in ids):return
        p=[nodes[i] for i in ids]
        if typ in ('road','bridge'):
            default=2 if t['highway'] in ('path','footway','steps','cycleway') else 5
            try:width=float(t.get('width','').strip().rstrip('m'))
            except ValueError:width=default
            if not .4<=width<=50:width=default
            features.append([typ,p,width,[]])
            return
        if ids[0]!=ids[-1]:return
        poly=clip(p[:-1],box)
        if len(poly)<3:return
        if holes:
            # Inner rings in another arm of a multipolygon are not islands
            # in this arm. Keep them out of both raster and geometry.
            holes=[h for h in holes if any(_inside(x,y,poly) for x,y in h[:3])]
        height=0
        if typ=='building':
            try:height=float(t.get('height','').strip().rstrip('m')) if 'height' in t else 3.1*float(t.get('building:levels','0'))
            except ValueError:pass
            if not 1<=height<=900:height=0
        source='tag' if 'height' in t else 'levels' if height else 'estimate'
        if typ=='water' and (t.get('water')=='river' or t.get('waterway')=='riverbank'):source='river'
        features.append([typ,poly,height,holes,source])
    for key in sorted(ways):
        way=ways[key]
        add(way.get('tags',{}),way['nodes'])
    extra,stats=_water_relations(raw,ways)
    for obj in extra:
        key=obj['id']
        if obj['type']=='way':ways.setdefault(key,obj)
        elif key not in nodes:
            x,y=transform(obj['lon'],obj['lat'])
            nodes[key]=(x-ox,y-oy)
    for rel in raw:
        t=rel.get('tags',{})
        if rel['type']!='relation' or t.get('type')!='multipolygon' or kind(t) not in ('water','forest','grass'):continue
        if kind(t)=='water' and any(m['type']=='way' and m['ref'] not in ways for m in rel['members']):
            continue
        rings=[]
        complete=True
        for role in ('outer','inner'):
            lines=[ways[m['ref']]['nodes'][:] for m in rel['members'] if (m['role'] or 'outer')==role and m['type']=='way' and m['ref'] in ways]
            closed=[]
            while lines:
                a=lines.pop()
                while a[0]!=a[-1]:
                    b=next((b for b in lines if a[-1] in (b[0],b[-1])),None)
                    if not b:break
                    lines.remove(b)
                    a.extend((b if a[-1]==b[0] else b[::-1])[1:])
                if a[0]==a[-1]:closed.append(a)
                else:complete=False
            rings.append(closed)
        if kind(t)=='water' and (not complete or not rings[0]):
            stats['incomplete']+=1
            continue
        holes=[p for a in rings[1] if all(i in nodes for i in a)
               and len(p:=clip([nodes[i] for i in a[:-1]],box))>=3]
        for a in rings[0]:add(t,a,holes)
    for o in raw:
        if o['type']=='node' and o.get('tags',{}).get('natural')=='tree':
            x,y=nodes[o['id']]
            if box[0]<=x<=box[2] and box[1]<=y<=box[3]:
                try:height=float(o.get('tags',{}).get('height','').strip().rstrip('m'))
                except ValueError:height=0
                features.append(['tree',[(x,y)],height if 1<height<80 else 0,[]])
    out=dict(features=features,hydrology=stats)
    if stats['incomplete']:out['retryAfter']=time.time()+21600
    return out

def _hash(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,allow_nan=False,separators=(',',':')).encode()).hexdigest()

def _save(path,value):
    tmp=path.parent/(uuid.uuid4().hex+'.tmp')
    try:
        tmp.write_text(json.dumps(value,ensure_ascii=False,allow_nan=False,separators=(',',':')),encoding='utf-8')
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)

def _read(path):
    try:return json.loads(path.read_bytes())
    except (FileNotFoundError,ValueError):return None

def _acquire(path,legacy,fetch,online):
    """Reuse successful downloads. Back off for six hours after source errors."""
    data=_read(path)
    if data is not None:
        expired=isinstance(data,dict) and data.get('retryAfter',float('inf'))<time.time()
        if not online or not expired:return data,False
    retry=path.with_suffix('.retry')
    if online and (_read(retry) or 0)<time.time():
        try:
            data=fetch()
        except (ValueError,OSError,KeyError,RuntimeError,RasterioError,requests.RequestException):
            _save(retry,time.time()+21600)
        else:
            _save(path,data)
            retry.unlink(missing_ok=True)
            return data,False
    return data if data is not None else _read(legacy),True

def _blocks_valid(s,result):
    blocks=[('terrain','shape',4),('mask','maskShape',1)]
    if result.get('terrainGuardKey'):blocks.append(('terrainGuardKey','terrainGuardShape',4))
    for key,shape,width in blocks:
        value=result.get(key,'')
        if not re.fullmatch('[a-f0-9]{64}',value) or not result.get(shape):return False
        path=s.DATA/'relief'/(value+'.bin')
        try:
            if path.stat().st_size!=math.prod(result[shape])*width:return False
            resource_ready.verify_block(path)
        except (OSError,ValueError):
            return False
    return True


def _valid_scene(s,scene,box,meta):
    if not isinstance(scene,dict) or not scene.get('revision'):
        return False
    try:
        if resource_ready.proxy_reason(meta) and scene['quality']['ground']!='surface_proxy':
            return False
        payload={k:v for k,v in scene.items() if k!='revision'}
        return scene['revision']==_hash((VERSION,box,payload)) and _blocks_valid(s,scene)
    except (KeyError,TypeError,ValueError):
        return False


def build(s,a,online=False,*,with_path=False):
    if a.get('kind')!='terrain':raise ValueError('请选择地形')
    from survey import compatible_asset
    a=compatible_asset(a)
    resource_ready.verify_terrain(s,a)
    p=a['preview']
    box=tuple(p[k][i] for i in (0,-1) for k in ('x','y'))
    m=a.get('manifest',{})
    folder=s.DATA/'world_cache'
    folder.mkdir(exist_ok=True)
    # Identical area and reference frame share the downloaded map, independent
    # of user-visible name, randomly allocated resource ID or local Z origin.
    georef=bool(m.get('crs') and m.get('crs')!='LOCAL_ENU')
    location=_hash((3,m.get('crs'),m.get('origin',[0,0])[:2],box))
    legacy=hashlib.sha256(repr((3,a['id'],a.get('sha256'),box,m.get('cloud_key'))).encode()).hexdigest()
    with _LOCKS[int(location[:4],16)%len(_LOCKS)]:
        features=regional=hydrology=None
        warnings=[]
        def fetch(name,fn):
            return _acquire(folder/(location+name),folder/(legacy+name),fn,online)
        if georef:
            coarse=m.get('source_step_m',0)>=10 or bool(m.get('use_landcover')) or m.get('geometry')=='lidar'
            # Parallelize only independent providers, never issue multiple
            # copies of the same regional request from viewer and solver.
            with ThreadPoolExecutor(1) as pool:
                future=pool.submit(fetch,'.cover.json',lambda:land_cover(m,box).tolist()) if coarse else None
                previous=folder/(location+'.osm.json')
                if not previous.exists():previous=folder/(legacy+'.osm.json')
                features,missing=_acquire(folder/(location+'.hydro.osm.json'),previous,lambda:vectors(m,box),online)
                if missing and (online or features is not None):
                    warnings.append('地图地物暂缺' if features is None else '使用既有地图缓存')
                if isinstance(features,dict):
                    hydrology=features['hydrology']
                    features=features['features']
                    if hydrology['incomplete']:warnings.append(f"跨区水域边界缺失 {hydrology['incomplete']} 组")
                elif features is not None:
                    warnings.append('跨区水系未核验')
                if future:
                    regional,missing=future.result()
                    if missing and online and regional is None:warnings.append('全球地表分类暂缺')
        tag=_hash((VERSION,a.get('sha256'),box,m,features,regional))
        if '_native_surface' in p:tag=_hash((tag,p['_native_surface']))
        path=folder/(tag+'.scene.json')
        result=_read(path)
        # Only affected proxy scenes need refreshed quality metadata. Preserve
        # the identity of previously validated surveys and their collisions.
        if not _valid_scene(s,result,box,m):
            result=compose(s,a,box,features or [],np.asarray(regional,dtype='u1') if regional is not None else None)
            result['osm']=features is not None
            result.setdefault('bridgeDecks',[])
            result['revision']=_hash((VERSION,box,result))
            _save(path,result)
        if hydrology is not None:
            hydrology=dict(hydrology,polygons=len(result.get('waterPolygons',[])))
            rivers=sum(1 for row in features if row[0]=='water' and len(row)>4 and row[4]=='river')
            if rivers and not result.get('waterPolygons'):warnings.append('河面缺少可靠高程')
        model=dict(result,hydrology=hydrology,warning=' · '.join(warnings))
        return (model,path) if with_path else model
