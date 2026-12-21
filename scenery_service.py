"""Display-only imagery, local returns and terrain context. No flight/model writes."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time

VERSION = 3
FILES = ('photo.jpg','canopy.bin','context.jpg','context.bin')
_LOCK = threading.Lock()
_PENDING = {}
# Limit concurrent raster memory independently of the experiment scheduler.
_POOL = ThreadPoolExecutor(2, thread_name_prefix='scenery')
_CLOUD = threading.Semaphore(1)


def _frame(site):
    m, p = site.get('manifest',{}), site['preview']
    box = [p[k][i] for i in (0,-1) for k in ('x','y')]
    return dict(box=box, crs=m.get('crs'), origin=m.get('origin'), vertical=m.get('vertical'),
                geometry=m.get('geometry'), center=m.get('center'))


def _bundled(s, frame, manifest):
    """Shipped offline mosaics are a spatial cache, never a list of resource IDs."""
    if frame['geometry'] not in ('lidar','classified') or frame['vertical']!='LN02':
        return
    root=s.ROOT/'dist/mission/scenery'
    try:
        data=json.loads((root/'manifest.json').read_bytes())
        for name,a in data['sites'].items():
            pic=a['orthophoto']
            if frame['center']!=a['center'] or frame['box']!=pic['bounds'] or frame['crs']!=pic['crs']:
                continue
            ctx=json.loads((root/(name+'-context.json')).read_bytes())
            if frame['origin']!=ctx['origin']:continue
            if frame['geometry']=='classified' and manifest.get('local_cloud')!=a['cloud']:continue
            if frame['geometry']=='lidar':
                # Prevent reuse across acquisitions with different surface years.
                years={match[1] for url in manifest.get('source_urls',[])
                       if (match:=re.search(r'swisssurface3d-raster_([0-9]{4})_',url))}
                if years!={str(a['year'])}:continue
            h,w=a['shape']
            if (root/(name+'.bin')).stat().st_size!=h*w*8:continue
            if not all((root/(name+suffix)).is_file() for suffix in ('.jpg','-context.bin','-context.jpg')):continue
            base='/mission/scenery/'+name
            return dict(state='ready',cache='spatial',
                        image=dict(url=base+'.jpg',width=pic['width'],height=pic['height'],
                                   credit='SWISSIMAGE '+str(pic['mosaic_year'])+' © swisstopo'),
                        canopy=dict(url=base+'.bin',columns=w,rows=h,source='classified',
                                    credit='swissSURFACE3D © swisstopo',year=str(a['year'])),
                        context=dict(photo=base+'-context.jpg',terrain=base+'-context.bin',
                                     side=ctx['side'],size=2*ctx['half_m'],credit=ctx['credit']))
    except (KeyError,ValueError,OSError):
        return


def _key(s,site,frame):
    m=site.get('manifest',{})
    files=[]
    if m.get('geometry')=='lidar':
        crop=hashlib.sha256(repr(('crop1',m.get('crs'),tuple(frame['box']),m.get('origin'))).encode()).hexdigest()
        for f in sorted((s.DATA/'cloud_sources').glob('*')):
            if not (f.name.startswith('swisssurface3d_') or f.stem==crop):continue
            try:
                stat=f.stat()
                files.append((f.name,stat.st_size,stat.st_mtime_ns))
            except OSError:pass
    inputs=(VERSION,frame,site.get('sha256'),m.get('auto_photo'),m.get('cloud_key'),m.get('relief'),files)
    return hashlib.sha256(json.dumps(inputs,sort_keys=True,allow_nan=False).encode()).hexdigest()


def _folder(s,key):
    if not re.fullmatch('[a-f0-9]{64}',key):raise ValueError('无效实景编号')
    return s.DATA/'scenery'/key


def _load(folder):
    try:
        record=json.loads((folder/'index.json').read_bytes())
        if record['version']!=VERSION or record.get('expires',float('inf'))<=time.time():return
        for name,n in record['sizes'].items():
            if name not in FILES or (folder/name).stat().st_size!=n:return
        return record['result']
    except (KeyError,OSError,ValueError):
        return


def _make(s,site,folder):
    base='/api/scenery/'+folder.name+'/'
    out=dict(state='ready',cache='local')
    m=site.get('manifest',{})
    online=m.get('auto_photo') and m.get('crs') and m['crs']!='LOCAL_ENU'
    warnings=[]
    names=[]
    folder.parent.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(prefix='.render-',dir=folder.parent) as tmp:
        stage=Path(tmp)
        def canopy():
            import scenery_canopy
            with _CLOUD:
                return scenery_canopy.build(s,site,stage)
        with ThreadPoolExecutor(1) as workers:
            cloud=workers.submit(canopy)
            if online:
                try:
                    import scenery_imagery
                    image=scenery_imagery.build(s,site,stage)
                    if (stage/'photo.jpg').stat().st_size<100:raise ValueError('影像缺失')
                    out['image']=dict(url=base+'photo.jpg',**{k:image[k] for k in ('credit','width','height')})
                    names.append('photo.jpg')
                    ctx=image.get('context')
                    if ctx and (stage/'context.bin').stat().st_size==2*ctx['side']**2 and (stage/'context.jpg').is_file():
                        out['context']=dict(photo=base+'context.jpg',terrain=base+'context.bin',
                                            side=ctx['side'],size=ctx['size'],credit=ctx.get('credit',''))
                        names.extend(['context.jpg','context.bin'])
                    elif m.get('geometry') in ('lidar','classified'):
                        warnings.append('周边衬景暂缺')
                except Exception:
                    logging.exception('Scenery imagery %s',folder.name[:12])
                    warnings.append('高清影像未完整取得')
            try:
                raw=cloud.result()
                if raw:
                    if (stage/'canopy.bin').stat().st_size!=8*raw['columns']*raw['rows']:
                        raise ValueError('冠层文件尺寸无效')
                    out['canopy']=dict(url=base+'canopy.bin',**{k:raw[k] for k in ('source','credit','columns','rows','quality','measured_cells','vegetated_cells','lower_cells','outside_range_cells') if k in raw})
                    years=sorted({v.split('_')[1] for v in raw.get('tiles',[]) if re.match('swisssurface3d_[0-9]{4}_',v)})
                    if not years:years=sorted({str(x['year']) for x in m.get('sources_las',[]) if x.get('year')})
                    if years:out['canopy']['year']=' / '.join(years)
                    names.append('canopy.bin')
            except Exception:
                logging.exception('Scenery canopy %s',folder.name[:12])
                warnings.append('高密度植被缺失，保留原地物')
        if warnings:out['warning']=' · '.join(warnings)
        record=dict(result=out,version=VERSION,sizes={k:(stage/k).stat().st_size for k in names})
        if warnings:record['expires']=time.time()+900
        # Only publish a complete set. Interrupted downloads never become hits.
        (stage/'index.json').write_text(json.dumps(record,ensure_ascii=False,allow_nan=False),encoding='utf8')
        folder.mkdir(exist_ok=True)
        for k in names+['index.json']:(stage/k).replace(folder/k)
        return out


def _job(s,identifier,folder):
    try:
        site=s.asset(identifier)
        if _key(s,site,_frame(site))!=folder.name:
            return dict(state='failed',warning='原始资料已改变，请重新载入')
        return _make(s,site,folder)
    except Exception:
        logging.exception('Scenery build %s',folder.name[:12])
        return dict(state='failed',warning='实景构建失败，已保留基础地形')
    finally:
        with _LOCK:_PENDING.pop(folder,None)


def start(s,site):
    if site.get('kind')!='terrain':raise ValueError('请选择地形')
    frame=_frame(site)
    bundle=_bundled(s,frame,site.get('manifest',{}))
    if bundle:return bundle
    folder=_folder(s,_key(s,site,frame))
    with _LOCK:
        cached=_load(folder)
        if cached:return cached
        if folder not in _PENDING:
            # The queue keeps only the identifier and expected content key,
            # never dozens of large arrays from rapidly switched surveys.
            _PENDING[folder]=_POOL.submit(_job,s,site['id'],folder)
    return dict(state='building',poll='/api/scenery/'+folder.name+'/state')


def status(s,key):
    folder=_folder(s,key)
    with _LOCK:
        if folder in _PENDING:return dict(state='building')
        return _load(folder) or dict(state='failed',warning='实景缓存失效，请重新载入')


def serve(handler,s,key,name):
    if name=='state':return handler.reply(status(s,key))
    if name not in FILES:raise FileNotFoundError
    folder=_folder(s,key)
    index=json.loads((folder/'index.json').read_bytes())
    if name not in index['sizes']:raise FileNotFoundError
    file=folder/name
    stat=file.stat()
    if stat.st_size!=index['sizes'][name]:raise FileNotFoundError
    tag='"%x-%x"'%(stat.st_mtime_ns,stat.st_size)
    handler.cache_policy='private, no-cache'
    if handler.headers.get('If-None-Match')==tag:
        handler.send_response(304)
        handler.send_header('ETag',tag)
        handler.end_headers()
        return
    with file.open('rb') as stream:
        handler.send_response(200)
        handler.send_header('ETag',tag)
        handler.send_header('Content-Type','image/jpeg' if name.endswith('.jpg') else 'application/octet-stream')
        handler.send_header('Content-Length',str(stat.st_size))
        handler.end_headers()
        shutil.copyfileobj(stream,handler.wfile,256*1024)
