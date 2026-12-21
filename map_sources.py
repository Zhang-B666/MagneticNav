"""Windowed, projected survey data from public geographic sources."""
import io
import base64
import hashlib
import json
import math
import re
import threading
import time
from datetime import date, timedelta
from urllib.parse import urlsplit, parse_qs

import numpy as np
import requests
import rasterio
import uuid
from rasterio.windows import Window
from rasterio.warp import transform_bounds, reproject, Resampling
from rasterio.transform import from_bounds
from pyproj import CRS

from survey import ingest

HEADERS={'User-Agent':'AeromagSurveyWorkbench/1.0 (local desktop research)'}
# Concurrent downloads are safe. Serialize only the in-memory projection
# phase, whose GDAL dataset initialization uses a shared warning handler.
WARP_LOCK=threading.RLock()
SEARCH_LOCK=threading.Lock()
LAST_QUERY=0
REGIONS={}
REGION_LOCK=threading.Lock()


def region(server,body):
    key=body['job']
    if not isinstance(key,str) or not re.fullmatch('[a-f0-9-]{36}',key):raise ValueError('测区请求编号错误')
    with REGION_LOCK:
        if key in REGIONS or len(REGIONS)>=2:raise ValueError('已有测区正在生成，请稍后再试')
        REGIONS[key]=dict(stage='检查测区范围',cancelled=False)
    def progress(stage):
        with REGION_LOCK:
            entry=REGIONS[key]
            if entry['cancelled']:raise ValueError('测区生成已取消，当前实验不变')
            entry['stage']=stage
    try:
        site=build(server,body,progress)
        progress('正在配准地物与航片，生成独立的实景和避障数据')
        if site.get('manifest',{}).get('auto_photo'):
            # Cold-start imagery and local scan extraction can run during the
            # OSM/land-cover lookup. A failed rendering must not cancel a survey.
            try:
                import scenery_service
                scenery_service.start(server,site)
            except Exception:
                import logging
                logging.exception('Display cache unavailable for %s',site['id'])
        import world_builder
        world_builder.build(server,site,True)
        progress('正在保存测区')
        return site
    except (requests.RequestException,rasterio.errors.RasterioIOError) as error:
        raise ValueError('在线数据源暂不可用，请核对覆盖范围和网络后重试，或直接导入本地文件') from error
    finally:
        with REGION_LOCK:REGIONS.pop(key,None)


def status(body):
    with REGION_LOCK:
        entry=REGIONS.get(body['job'])
        if not entry:return dict(stage='等待数据')
        if body.get('cancel') and entry['stage']!='正在保存测区':
            entry.update(cancelled=True,stage='取消中，等待当前数据块结束')
        return entry.copy()



def lookup(server, query):
    global LAST_QUERY
    query=str(query).strip()
    if not query or len(query)>500:raise ValueError('请输入地点名或完整地图链接')
    if '://' in query:
        url=urlsplit(query)
        params=parse_qs(url.query)
        if url.hostname in ('www.openstreetmap.org','openstreetmap.org') and url.fragment.startswith('map='):
            coords=url.fragment.split('&')[0].split('/')[1:3]
        elif url.hostname in ('www.google.com','maps.google.com','google.com') and url.path.startswith('/maps'):
            point=(params.get('center') or params.get('query') or [''])[0]
            if not point and '/@' in url.path:point=','.join(url.path.split('/@')[1].split(',')[:2])
            coords=point.split(',')
        else:raise ValueError('仅解析 OpenStreetMap 或 Google Maps 明文坐标链接，不访问短链')
        if len(coords)!=2:raise ValueError('链接中没有可识别的坐标')
        return [dict(name='地图坐标 · 请核对中心',lat=server.finite(coords[0],'纬度',-85,85),lon=server.finite(coords[1],'经度',-180,180))]
    if re.match(r'^https?:',query):raise ValueError('请使用完整地图链接')
    cache=server.DATA/'place_cache'
    cache.mkdir(exist_ok=True)
    path=cache/(hashlib.sha256(query.encode()).hexdigest()+'.json')
    with SEARCH_LOCK:
        if path.exists():
            import json
            return json.loads(path.read_bytes())
        time.sleep(max(0,LAST_QUERY+1.1-time.monotonic()))
        LAST_QUERY=time.monotonic()
        response=requests.get('https://nominatim.openstreetmap.org/search',params=dict(q=query,format='jsonv2',limit=5),
                              headers=HEADERS,timeout=15)
        response.raise_for_status()
        results=[dict(name=item['display_name'],lat=float(item['lat']),lon=float(item['lon'])) for item in response.json()]
        server.write_json(path,results)
        return results


class WindowReader(io.RawIOBase):
    def __init__(self,url):
        self.url=url
        self.cursor=0
        self.blocks={}
        self.session=requests.Session()
        self.session.headers.update(HEADERS)
        self.fetch(0)

    def fetch(self,start):
        end=start+262143
        if len(self.blocks)>=160:raise ValueError('读取数据过多，请缩小范围')
        headers={'Range':f'bytes={start}-{end}','Accept-Encoding':'identity'}
        with self.session.get(self.url,headers=headers,timeout=18,stream=True,allow_redirects=False) as result:
            if result.status_code!=206:raise ValueError(f'数据源缺失或无法分段读取（HTTP {result.status_code}），请更换范围或数据源')
            first,total=result.headers['Content-Range'].split('/')
            self.length=int(total)
            if first!=f'bytes {start}-{min(end,self.length-1)}':raise ValueError('分段数据范围异常')
            self.blocks[start]=result.content
            if len(self.blocks[start])!=min(262144,self.length-start):raise ValueError('数据不完整')

    def seekable(self):return True
    def readable(self):return True
    def tell(self):return self.cursor

    def seek(self,offset,whence=0):
        self.cursor=(0,self.cursor,self.length)[whence]+offset
        return self.cursor

    def read(self,size=-1):
        target=self.length if size<0 else min(self.length,self.cursor+size)
        data=bytearray()
        while self.cursor<target:
            start=self.cursor//262144*262144
            if start not in self.blocks:self.fetch(start)
            piece=self.blocks[start][self.cursor-start:target-start]
            data.extend(piece)
            self.cursor+=len(piece)
        return bytes(data)

    def close(self):
        if hasattr(self,'session'):self.session.close()
        super().close()


def sample(url,crs,bounds,width,height,rgb=False,*,categorical=False):
    output=np.full((3 if rgb else 1,height,width),np.nan,dtype='float32')
    filename=uuid.uuid4().hex+'.tif'
    def opener(path,mode='rb'):
        if str(path).replace('\\','/').split('/')[-1]!=filename:raise FileNotFoundError(path)
        return WindowReader(url)
    with rasterio.Env(GDAL_DISABLE_READDIR_ON_OPEN='EMPTY_DIR'), rasterio.open(filename,opener=opener) as raster:
        left,bottom,right,top=transform_bounds(crs,raster.crs,*bounds)
        row,col=raster.index(left,top)
        last,end=raster.index(right,bottom)
        window=Window(col-2,row-2,end-col+5,last-row+5).intersection(Window(0,0,raster.width,raster.height))
        raw=raster.read(window=window,masked=True).astype('float32').filled(np.nan)
        if rgb:raw[:,np.all(raw==0,axis=0)]=np.nan
        with WARP_LOCK:
            reproject(raw,output,src_transform=raster.window_transform(window),src_crs=raster.crs,src_nodata=np.nan,
                  dst_transform=from_bounds(*bounds,width,height),dst_crs=crs,dst_nodata=np.nan,
                  resampling=Resampling.nearest if categorical else Resampling.bilinear)
    return output


def satellite(crs,bounds,area,params):
    stop=date.fromisoformat(params['date'])
    limit=float(params['cloud'])
    if not 0<=limit<=100:raise ValueError('请设置有效的云量百分比')
    query=dict(collections='sentinel-2-l2a',bbox=','.join(map(str,area)),limit=50,
               datetime=f'{stop-timedelta(days=30)}T00:00:00Z/{stop}T23:59:59Z')
    response=requests.get('https://earth-search.aws.element84.com/v1/search',params=query,headers=HEADERS,timeout=25)
    response.raise_for_status()
    scenes=sorted(response.json()['features'],key=lambda item:item['properties']['eo:cloud_cover'])
    for scene in scenes[:4]:
        cover=scene['properties']['eo:cloud_cover']
        if cover>limit:break
        url=scene['assets']['visual']['href']
        if not re.fullmatch(r'https://sentinel-cogs\.s3\.us-west-2\.amazonaws\.com/sentinel-s2-l2a-cogs/[a-zA-Z0-9_/]+/TCI\.tif',url):
            continue
        image=sample(url,crs,bounds,max(3,round((bounds[2]-bounds[0])/10)),max(3,round((bounds[3]-bounds[1])/10)),True)
        if np.isfinite(image).all():
            return image.transpose(1,2,0).clip(0,255).astype(np.uint8),dict(scene=scene['id'],cloud_percent=cover,
                date=scene['properties']['datetime'],url=url,credit='Contains modified Copernicus Sentinel-2 data')
    raise ValueError('该时段没有满足云量且完整覆盖选区的单景影像，请调整日期或选择无影像')


def publish(server, name, arrays, manifest):
    buffer=io.BytesIO()
    np.savez_compressed(buffer,**arrays)
    body=dict(ground=dict(name=name+'.npz',data=base64.b64encode(buffer.getvalue()).decode()))
    return ingest(server,body,provenance=manifest)


def mesh(server,params):
    width=server.finite(params['width'],'东西跨度',1,5000)
    height=server.finite(params['height'],'南北跨度',1,5000)
    grid=np.array(params['grid'],dtype=float)
    if grid.shape!=(129,129) or not np.isfinite(grid).all() or np.abs(grid).max()>1e6:
        raise ValueError('请检查三维表面')
    base=float(np.median(grid))
    axes=dict(x_m=np.linspace(-width/2,width/2,129),y_m=np.linspace(-height/2,height/2,129))
    source=server.studio_config.label(params['name'])
    manifest=dict(data_kind='mesh',axis=params['axis'],scale=params['scale'],origin=[0,0,base],
                  envelope=bool(params['multi']),original=source)
    if params.get('visual'):
        contents=base64.b64decode(params['visual'],validate=True)
        if len(contents)>60_000_000 or not source.lower().endswith(('.glb','.obj')):
            raise ValueError('请提供完整的 GLB 或 OBJ 场景')
        from cloud_scene import store_block
        manifest.update(visual_key=store_block(server,contents),visual_type=source.lower().split('.')[-1],
                        visual_center=[server.finite(v,'中心坐标',-1e9,1e9) for v in params['center']]+[base])
    return publish(server,source,dict(**axes,elevation_m=grid-base),manifest)


def _cached_classified(server,lat,lon,width,height):
    """Use a single complete registered cloud, never splice different height datums."""
    service=getattr(server,'QUICK',None)
    if not service:return
    from quick_service import connection
    with connection(service.path,True) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='resources'").fetchone():return
        rows=db.execute("SELECT metadata FROM resources WHERE kind='terrain' AND deleted_at IS NULL ORDER BY updated DESC,id")
        for row in rows:
            entry=json.loads(row[0])
            m=entry.get('manifest',{})
            if m.get('geometry')!='classified' or m.get('center')!=[lon,lat]:continue
            bounds=m.get('point_bounds',[])
            if len(bounds)!=6 or bounds[:2]!=[-width/2,-height/2] or bounds[3:5]!=[width/2,height/2]:continue
            if not all(re.fullmatch('[0-9a-f]{64}',m.get(k,'')) for k in ('cloud_key','local_cloud')):continue
            if not (server.DATA/'cloud_sources'/(m['local_cloud']+'.npy')).is_file():continue
            if not (server.DATA/'relief'/(m['cloud_key']+'.bin')).is_file():continue
            try:
                site=server.asset(entry['id'])
                if hashlib.sha256((server.DATA/'assets'/site['url'].split('/')[-1]).read_bytes()).hexdigest()==site['sha256']:
                    return site
            except FileNotFoundError:continue

def build(server, params, progress=lambda stage:None):
    lat=server.finite(params['lat'],'纬度',-84,84)
    lon=server.finite(params['lon'],'经度',-179.99,179.99)
    spacing=int(params['spacing'])
    if spacing not in (30,90):raise ValueError('请选择 30 或 90 米地表模型')
    width=server.finite(params['width'],'东西跨度',3*spacing,5000)
    height=server.finite(params['height'],'南北跨度',3*spacing,5000)
    if params.get('texture') in ('auto','cloud'):
        existing=_cached_classified(server,lat,lon,width,height)
        if existing:
            progress('已匹配同范围、同坐标的分类点云')
            return existing
    if params.get('texture') in ('auto','lidar','cloud') and 5.95<=lon<=10.5 and 45.8<=lat<=47.82 and max(width,height)<=1000:
        import reconstruction
        try:
            site=reconstruction.swiss(server,lat,lon,width,height,progress)
            if params.get('texture')=='cloud':
                import cloud_scene
                return cloud_scene.build(server,site,progress)
            return site
        except (OSError,ValueError) as error:
            if params.get('texture') in ('lidar','cloud') or '取消' in str(error):raise
            if isinstance(error,OSError):
                progress('实测高程下载暂不可用，使用普通地表，稍后可重试升级')
            else:
                progress('实测高程未完整覆盖或校验未通过，使用普通地表')
    elif params.get('texture') in ('lidar','cloud'):
        raise ValueError('实测重建支持瑞士境内每边不超过 1000 米的选区')
    crs=CRS.from_proj4(f'+proj=aeqd +lat_0={lat} +lon_0={lon} +datum=WGS84 +units=m')
    cols,rows=round(width/spacing)+1,round(height/spacing)+1
    east=np.linspace(-width/2,width/2,cols)
    north=np.linspace(-height/2,height/2,rows)
    half_x=width*cols/(cols-1)/2
    half_y=height*rows/(rows-1)/2
    bounds=(-half_x,-half_y,half_x,half_y)
    area=transform_bounds(crs,'EPSG:4326',*bounds)
    if area[2]<=area[0] or area[2]-area[0]>1:raise ValueError('暂不支持跨日期变更线的测区')
    grid=np.full((rows,cols),np.nan)
    urls=[]
    for south in range(math.floor(area[1]),math.ceil(area[3])):
        for west in range(math.floor(area[0]),math.ceil(area[2])):
            name=f"Copernicus_DSM_COG_{spacing//3}_{'N' if south>=0 else 'S'}{abs(south):02}_00_{'E' if west>=0 else 'W'}{abs(west):03}_00_DEM"
            url=f'https://copernicus-dem-{spacing}m.s3.amazonaws.com/{name}/{name}.tif'
            urls.append(url)
            progress(f'读取地表高程 · 第 {len(urls)} 个分区')
            values=sample(url,crs,bounds,cols,rows)[0]
            grid=np.fmax(grid,values)
    if not np.isfinite(grid).all():raise ValueError('测区高程有缺测，请缩小范围并避开数据边界')
    origin=float(np.median(grid))
    arrays=dict(x_m=east,y_m=north,elevation_m=grid[::-1]-origin)
    manifest=dict(crs=crs.to_string(),origin=[0,0,origin],vertical='EGM2008',center=[lon,lat],source_urls=urls,
                  data_kind='DSM',auto_photo=params.get('texture')!='off',source_step_m=spacing,credit='Copernicus DEM GLO-'+str(spacing),
                  ground_assumption='地表代替裸地 · 合成地质')
    if params.get('image'):
        progress('检索并配准 Sentinel-2 影像')
        arrays['texture_rgb'],manifest['image']=satellite(crs,(-width/2,-height/2,width/2,height/2),area,params)
    progress('正在保存测区')
    return publish(server,f'GLO-{spacing} · {lat:.5f}, {lon:.5f}',arrays,manifest)
