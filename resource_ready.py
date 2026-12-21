"""Versioned derivatives for the library. The source files remain immutable."""
from functools import lru_cache
import hashlib
import json
import re
import time
from pathlib import Path

import numpy as np

from quick_service import connection

VERSION=20


def _stamp(stat):
    return stat.st_dev,stat.st_ino,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns


@lru_cache(maxsize=384)
def _digest(path,stamp):
    # Only successful reads of a stable file are memoized. Replacing a file
    # atomically changes its identity even when its size and mtime match.
    with path.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
        if _stamp(path.stat())!=stamp:
            raise ValueError('校验时文件已变化，请重新载入 '+path.name)
    return digest


def _verify(path, expected):
    digest=_digest(path,_stamp(path.stat()))
    if expected and digest!=expected:
        raise ValueError('文件摘要与资源不一致，请重新导入 '+path.name)
    return digest


def verify_block(path):
    if not re.fullmatch('[a-f0-9]{64}',path.stem):
        raise ValueError('三维数据块标识无效')
    _verify(path,path.stem)


@lru_cache(maxsize=96)
def _verify_cloud(path,stamp,count,expected):
    # Legacy downloaded crops used a coordinate hash for their file name.
    # Their counts and layout are verifiable, but no raw digest was recorded.
    points=None
    try:
        points=np.load(path,mmap_mode='r',allow_pickle=False)
        if (points.ndim!=1 or not len(points) or count is not None and len(points)!=count
                or points.offset+points.nbytes!=stamp[2]
                or not {'x','y','z','cls','intensity','return_no'}.issubset(points.dtype.names or ())):
            raise ValueError
        if expected and hashlib.sha256(memoryview(points).cast('B')).hexdigest()!=expected:
            raise ValueError
        if _stamp(path.stat())!=stamp:raise ValueError
    except (OSError,ValueError,EOFError,AttributeError,TypeError) as error:
        raise ValueError('分类点云原始回波校验失败，请重新导入或重建点云') from error
    finally:
        del points  # Release Windows file mapping before a failed crop is rebuilt.


def verify_cloud(s,meta):
    key=meta['local_cloud']
    if not re.fullmatch('[a-f0-9]{64}',key):
        raise ValueError('点云标识无效')
    path=s.DATA/'cloud_sources'/(key+'.npy')
    expected=meta.get('cloud_payload_sha256') if 'sources_las' in meta or meta.get('parent_asset') else key
    _verify_cloud(path,_stamp(path.stat()),meta.get('crop_count'),expected)


def verify_terrain(s,a):
    """Check inputs of the current scene, independently of archived runs."""
    meta=a.get('manifest') or {}
    try:
        if a.get('path'):
            digest=_verify(Path(a['path']),a.get('sha256') or meta.get('sha256'))
            if meta.get('sha256') and meta['sha256']!=digest:
                raise ValueError('地形清单与源文件摘要不一致，请重新导入当前测区')
        for name in ('bed_key','top_key','relief','cloud_key','visual_key'):
            key=meta.get(name)
            if not key:continue
            if not re.fullmatch('[a-f0-9]{64}',key):
                raise ValueError('地形源数据块标识无效')
            verify_block(s.DATA/'relief'/(key+'.bin'))
        if meta.get('local_cloud'):
            verify_cloud(s,meta)
    except FileNotFoundError as exc:
        raise ValueError('缺少地形源文件或几何数据块，请重新导入当前测区') from exc


def check_ground(site,ground):
    """Reject a stale preview even if its extent still matches the flight surface."""
    preview=site['preview']
    for name,axis in (('x',ground.x_m),('y',ground.y_m),('z',ground.elevation_m)):
        values=np.asarray(preview[name],dtype=float)
        # Legacy surveys stored their preview rounded to 0.1 mm.
        if values.shape!=axis.shape or not np.allclose(values,axis,atol=.0001,rtol=0):
            raise ValueError('正演地质网格与地形预览不一致，请重新导入当前测区')
    meta=site.get('manifest') or {}
    if site.get('provider')=='npz' and meta.get('surface_stored'):
        # The historical rectangular format keeps the originally sampled
        # surface alongside its conservative square-grid envelope.
        original=preview.get('surface')
        with np.load(site['path'],allow_pickle=False) as source:
            if original is None or 'surface_m' not in source:
                raise ValueError('地形清单声明的障碍表面缺失，请重新导入当前测区')
            top=source['surface_m']
        values=np.asarray(original,dtype=float)
        if top.shape!=values.shape:
            from survey import compatible_asset
            raw=dict(site,preview=dict(preview,surface=top.tolist()))
            top=np.asarray(compatible_asset(raw)['preview']['surface'])
        if top.shape!=values.shape or not np.allclose(values,top,atol=.0001,rtol=0):
            raise ValueError('障碍表面与地形预览不一致，请重新导入当前测区')


def proxy_reason(meta):
    if meta.get('data_kind')=='stereo' or meta.get('geometry')=='stereo':
        return '双目重建包含地表物体，缺少独立裸地。正演按可见表面近似地质面。'
    if meta.get('data_kind')=='mesh' and meta.get('envelope'):
        return '多层模型采用最高包络，缺少独立裸地。正演可能把地物计入地质面。'
    if meta.get('data_kind')=='DSM' and not meta.get('geometry'):
        return '仅有地表高程，裸地及地物高度存在不确定性'
    return ''


def locate_builtin(s, site):
    """Recover survey coordinates from the actual source, never from a place name."""
    if site.get('manifest') or not site.get('builtin') or site['kind']!='terrain':
        return site
    folder=Path(site['path']).parent
    if not all((folder/k).exists() for k in ('geometry.json','download.json','downloaded_3dep_utm.tif')):
        return site
    from scipy.ndimage import map_coordinates
    import rasterio
    from pyproj import Transformer
    from cloud_scene import store_block
    info=json.loads((folder/'geometry.json').read_bytes())
    meta=json.loads((folder/'download.json').read_bytes())
    ox,oy=info['selected']['center_utm_m']
    z0=info['elevation_reference_m']
    crs=meta['crs']
    p=site['preview']
    tif=folder/'downloaded_3dep_utm.tif'
    _verify(tif,info['download_sha256'])
    with rasterio.open(tif) as src:
        if src.crs!=rasterio.crs.CRS.from_string(crs):
            raise ValueError('原始地形投影与测绘记录不一致')
        def pixels(x,y):
            u,v=(~src.transform)*(x+ox,y+oy)
            return v-.5,u-.5
        x,y=np.meshgrid(p['x'],p['y'])
        field=src.read(1)
        z=map_coordinates(field,pixels(x,y),order=1)-z0
        if not np.allclose(z,p['z'],atol=.002,rtol=0):
            raise ValueError('原始地形与工作网格不吻合，未套用坐标')
        step=max(src.res)
        axes=[np.linspace(p[k][0],p[k][-1],round((p[k][-1]-p[k][0])/step)+1) for k in ('x','y')]
        visible=map_coordinates(field,pixels(*np.meshgrid(*axes)),order=1)-z0
    center=Transformer.from_crs(crs,4326,always_xy=True).transform(ox,oy)
    return dict(site,manifest=dict(crs=crs,origin=[ox,oy,z0],center=list(center),data_kind='DTM',
        geometry='survey_ground',source_step_m=step,credit='USGS 3DEP',source_shape=list(visible.shape),
        bed_key=store_block(s,visible.astype('<f4').tobytes()),source_sha256=info['download_sha256'],
        ground_assumption='地面高程 · 地物来自地图',use_landcover=True))


def _fingerprint(a):
    payload={k:a.get(k) for k in ('id','sha256','manifest','info','drone','protocol','validated')}
    return hashlib.sha256(json.dumps(payload,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def metadata(s):
    with connection(s.QUICK.path) as db:
        db.execute('''CREATE TABLE IF NOT EXISTS asset_builds(
            id TEXT PRIMARY KEY, source TEXT NOT NULL, info TEXT NOT NULL)''')
        return {r[0]:(r[1],json.loads(r[2])) for r in db.execute('SELECT id,source,info FROM asset_builds')}


def summary(a):
    # Only the selected site needs a full height grid. Keep exact extent for matching.
    item={k:v for k,v in a.items() if k not in ('preview','path')}
    if a['kind']=='terrain':
        p=a['preview']
        item['preview']={k:[p[k][0],p[k][-1]] for k in ('x','y')}
        item['grid_shape']=[len(p['y']),len(p['x'])]
    return item


def catalog(s,assets):
    import world_builder
    built=metadata(s)
    result=[]
    for a in assets:
        value=summary(a)
        key,record=built.get(a['id'],(None,None))
        if (key==_fingerprint(a) and record and record.get('version')==VERSION
                and (a['kind']!='terrain' or record.get('builder')==world_builder.VERSION)):
            try:
                if a['kind']=='terrain':
                    verify_terrain(s,a)
                    if proxy_reason(a.get('manifest') or {}) and record.get('ground')!='surface_proxy':
                        record=None
                if record:value['ready']=record
            except (OSError,ValueError,KeyError,TypeError) as error:
                value['source_error']=str(error)
        result.append(value)
    return result


def save(s,a,info):
    key=_fingerprint(a)
    with connection(s.QUICK.path) as db:
        row=db.execute("SELECT info FROM asset_builds WHERE id=? AND source=?", (a['id'],key)).fetchone()
        if row:
            old=json.loads(row[0])
            if old==dict(info,checked_at=old.get('checked_at')):return old
        db.execute('''INSERT INTO asset_builds(id,source,info) VALUES(?,?,?)
          ON CONFLICT(id) DO UPDATE SET source=excluded.source,info=excluded.info''',
          (a['id'],key,json.dumps(info,ensure_ascii=False,allow_nan=False)))
    return info


def describe(a,world=None):
    import world_builder
    rec=dict(version=VERSION,checked_at=int(time.time()))
    if a['kind']=='terrain':
        guard=world['guard']
        if guard['revision']!=world['revision']:
            raise ValueError('碰撞与显示版本不一致')
        q=world['quality']
        rec.update(revision=guard['revision'],builder=world_builder.VERSION,counts=guard['counts'],
            shape=world['shape'],ground=q['ground'],geometry=q['geometry'],spacing=world['spacing'],
            attribution=world.get('warning',''),warnings=q.get('warnings',[]),osm=world['osm'],
            water=len(world.get('waterPolygons',[])),roads=len(world.get('roadPaths',[])),
            trees=q.get('treeSources',{}),buildings=q.get('heightSources',{}))
    elif a['kind']=='vehicle':
        info=a.get('info') or {}
        rec['model']='rigid' if info.get('dynamics') else 'assembly' if info.get('assembly') else 'base'
        rec['sensor']=(info.get('assembly') or {}).get('instrument_name','')
        rec['missing']=[]
        if info.get('assembly') and not info.get('dynamics'):
            if not info['assembly'].get('body_kg'):rec['missing'].append('机身质量')
            rec['missing'].append('动力参数')
    elif a['kind']=='planner':
        rec['validated']=bool(a.get('validated'))
    return rec


def rebuild(s,*,online):
    import world_builder,world_collision,studio_config
    metadata(s)
    rows=[]
    for a in s.library_assets():
        path=Path(a['path']) if a.get('path') else None
        if path is not None:_verify(path,a.get('sha256'))
        if a['kind']=='terrain':
            world=world_builder.build(s,a,online=online and not a.get('deleted_at'))
            world['guard']=world_collision.preview(s,a,world)
            upper=np.asarray(world['guard']['surface'])
            if not np.isfinite(upper).all() or np.min(upper-a['preview']['z'])<-.001:
                raise ValueError('飞行保护层不完整')
            if world_builder.build(s,a,False)['revision']!=world['revision']:
                raise ValueError('复用时版本发生变化')
            record=describe(a,world)
        else:
            record=describe(a)
            if a['kind']=='vehicle':
                info=a.get('info') or {}
                if info.get('assembly'):studio_config.assembly(info['assembly'],s.finite,s.vector)
                if info.get('dynamics'):s.vehicle_physics(info)
        save(s,a,record)
        rows.append(dict(id=a['id'],name=a['name'],kind=a['kind'],deleted=bool(a.get('deleted_at')),**record))
        print(a['id'],record.get('counts',record.get('model')),record.get('revision','')[:10],record.get('attribution',''),flush=True)
    return rows


if __name__=='__main__':
    import argparse,os
    parser=argparse.ArgumentParser(description='校验当前资源并重建派生索引')
    parser.add_argument('--workspace',required=True,type=Path)
    parser.add_argument('--online',action='store_true')
    parser.add_argument('--report',type=Path)
    args=parser.parse_args()
    if not (args.workspace/'catalog.sqlite3').is_file():parser.error('请选择已有的工作区')
    os.environ['AEROMAG_WORKSPACE']=str(args.workspace.resolve())
    import server
    from types import SimpleNamespace
    server.QUICK=SimpleNamespace(path=server.DATA/'catalog.sqlite3')
    server.seed_physics_example()
    table=rebuild(server,online=args.online)
    if args.report:args.report.write_text(json.dumps(table,ensure_ascii=False,indent=2),'utf8')
