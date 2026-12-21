"""Offline classified point clouds. Never use canopy height as a visual terrain mesh."""
from contextlib import ExitStack
import hashlib
import json
import sys
import threading
import uuid
import zipfile

import numpy as np
from pyproj import Transformer
from rasterio.warp import transform_bounds
from scipy.ndimage import map_coordinates
from scipy.spatial import cKDTree

import cloud_source
import resource_ready
from map_sources import publish

LOCK=threading.Lock()
DTYPE=np.dtype([('x','<f4'),('y','<f4'),('z','<f4'),('cls','u1'),('intensity','<u2'),('return_no','u1')])

def crop(server,site,progress=lambda stage:None):
    sys.path.insert(0,str(server.ROOT/'geo_vendor'))
    import laspy
    meta=site['manifest']
    crs=meta['crs']
    x,y=[site['preview'][key] for key in ('x','y')]
    bounds=(x[0],y[0],x[-1],y[-1])
    if not (meta.get('geometry')=='lidar' and meta.get('vertical')=='LN02' and max(x[-1]-x[0],y[-1]-y[0])<=1000):
        raise ValueError('请先选择边长 1 千米内的瑞士实测地形')
    key=hashlib.sha256(repr(('crop1',crs,bounds,meta['origin'])).encode()).hexdigest()
    folder=server.DATA/'cloud_sources'
    folder.mkdir(exist_ok=True)
    info=folder/(key+'.json')
    target=folder/(key+'.npy')
    if info.exists() and target.exists():
        try:
            cached=json.loads(info.read_bytes())
            if cached.get('local_cloud')==key:
                resource_ready.verify_cloud(server,cached)
                return np.load(target,mmap_mode='r'),cached
        except (OSError,ValueError,EOFError,KeyError):
            pass  # Incomplete cache. Re-read only this geographic crop.
    progress('核对官方点云分区与校验码')
    entries=cloud_source.catalog(crs,bounds)
    progress('下载并校验 '+str(len(entries))+' 个激光雷达分区')
    paths=cloud_source.download(folder,entries)
    transform=Transformer.from_crs(2056,crs,always_xy=True)
    w,s,e,n=transform_bounds(crs,2056,*bounds)
    chunks=[]
    count=0
    for ix,path in enumerate(paths):
        with ExitStack() as stack:
            source=path
            if path.suffix=='.zip':
                archive=stack.enter_context(zipfile.ZipFile(path))
                files=[v for v in archive.infolist() if v.filename.lower().endswith('.las')]
                if len(files)!=1 or files[0].file_size>3_000_000_000:raise ValueError('点云文件结构异常')
                source=stack.enter_context(archive.open(files[0]))
            reader=stack.enter_context(laspy.open(source,read_evlrs=False))
            count+=reader.header.point_count
            for i,p in enumerate(reader.chunk_iterator(500000)):
                if i%10==0:progress(f'裁剪分区 {ix+1}/{len(paths)} · 已读 {i*50} 万点')
                a,b=np.asarray(p.x),np.asarray(p.y)
                mask=np.flatnonzero((a>=w)&(a<=e)&(b>=s)&(b<=n)&(np.asarray(p.withheld)==0))
                if not mask.size:continue
                X,Y=transform.transform(a[mask],b[mask])
                inside=(X>=x[0])&(X<=x[-1])&(Y>=y[0])&(Y<=y[-1])
                ids=mask[inside]
                q=np.empty(len(ids),dtype=DTYPE)
                q['x'],q['y']=X[inside],Y[inside]
                q['z']=np.asarray(p.z)[ids]-meta['origin'][2]
                q['cls']=np.asarray(p.classification)[ids]
                q['intensity']=np.asarray(p.intensity)[ids]
                q['return_no']=np.asarray(p.return_number)[ids]
                chunks.append(q)
    if not chunks:raise ValueError('选区内无点云')
    arr=np.concatenate(chunks)
    del chunks
    counts={str(int(k)):int(v) for k,v in zip(*np.unique(arr['cls'],return_counts=True))}
    record=dict(sources_las=entries,source_count=count,crop_count=len(arr),class_counts=counts,local_cloud=key,
                cloud_payload_sha256=hashlib.sha256(memoryview(arr).cast('B')).hexdigest())
    tmp=folder/(uuid.uuid4().hex+'.npy')
    np.save(tmp,arr)
    tmp.replace(target)
    info.write_text(json.dumps(record),encoding='utf-8')
    return arr,record

def store_block(server,raw):
    directory=server.DATA/'relief'
    directory.mkdir(exist_ok=True)
    key=hashlib.sha256(raw).hexdigest()
    dest=directory/(key+'.bin')
    if dest.is_file():
        try:
            resource_ready.verify_block(dest)
            return key
        except (ValueError,FileNotFoundError):
            pass
    tmp=directory/(uuid.uuid4().hex+'.tmp')
    try:
        tmp.write_bytes(raw)
        tmp.replace(dest)
    finally:tmp.unlink(missing_ok=True)
    return key


def build(server,site,progress=lambda stage:None):
    if not LOCK.acquire(False):raise ValueError('已有点云在重建，请稍后再试')
    try:
        return reconstruct(server,site,progress)
    finally:
        LOCK.release()


def reconstruct(server,site,progress):
    resource_ready.verify_terrain(server,site)
    points,info=crop(server,site,progress)
    source=site['manifest']
    w,s=[site['preview'][k][0] for k in ('x','y')]
    e,n=[site['preview'][k][-1] for k in ('x','y')]
    rows=cols=257
    gx,gy=np.linspace(w,e,cols),np.linspace(s,n,rows)
    progress('用分类地面点拟合裸地，检查缺测区')
    bare=points[points['cls']==2]
    if len(bare)<200:raise ValueError('地面点不足，不能建立地质基准')
    tree=cKDTree(np.c_[bare['x'],bare['y']])
    # The 2023 DTM supplies ground only in areas with no nearby terrain returns.
    shape=source['render_shape']
    dtm=np.memmap(server.DATA/'relief'/(source['relief']+'.bin'),dtype='<f4',mode='r',shape=tuple(shape))
    def sample(arr,x,y):
        return map_coordinates(arr,[(y-s)/(n-s)*(arr.shape[0]-1),(x-w)/(e-w)*(arr.shape[1]-1)],order=1,mode='nearest')
    residual=bare['z']-sample(dtm,bare['x'],bare['y'])
    xx,yy=np.meshgrid(gx,gy)
    distances,index=tree.query(np.stack([xx,yy],axis=-1),k=9,workers=3)
    nearest=distances[:,:,0]
    delta=np.median(residual[index],axis=2)
    delta[nearest>3]=0
    z=sample(dtm,xx,yy)+delta
    info.update(ground_fallback_cells=int((nearest>3).sum()),ground_cells=int(z.size),
                median_ground_difference_m=float(np.median(abs(residual))))
    del tree,bare,index,distances
    roof=separate(server,points,z,gx,gy,info,progress)
    info.update(parent_asset=site['id'],credit='swissSURFACE3D + swissALTI3D © swisstopo')
    meta={k:source[k] for k in ('origin','vertical','center','crs','data_kind','source_step_m')}
    meta.update(info,auto_photo=True,ground_assumption='分类地面点校正裸地，地物点独立显示',dtm_urls=[u for u in source['source_urls'] if 'swissalti3d' in u])
    lon,lat=meta['center']
    progress('保存本地三维场景')
    return publish(server,f'分类点云 · {lat:.5f}, {lon:.5f}',dict(x_m=gx,y_m=gy,elevation_m=z,surface_m=roof),meta)

def pack_points(view,height,bounds):
    w,s,zmin,e,n,zmax=bounds
    color='rgb' in view.dtype.names
    packed=np.empty((len(view),8 if color else 5),dtype='<u2')
    if color:packed[:,5:8]=view['rgb']
    for i,(key,low,high) in enumerate((('x',w,e),('y',s,n),('z',zmin,zmax))):
        packed[:,i]=np.rint((view[key]-low)*65535/max(high-low,.0001)).clip(0,65535)
    intensity=np.rint(255*np.log1p(view['intensity'].astype(float))/np.log(601)).clip(0,255)
    packed[:,3]=view['cls'].astype('uint16')+(intensity.astype('uint16')<<8)
    packed[:,4]=np.rint(height*100+32768).clip(0,65535)
    return packed


def detail(server,identifier,col,row):
    """Return original echoes around the focus in a 3-by-3 tile window."""
    import re
    site=server.asset(identifier)
    resource_ready.verify_terrain(server,site)
    meta=site['manifest']
    key=meta.get('local_cloud','')
    if meta.get('geometry')!='classified' or not re.fullmatch('[0-9a-f]{64}',key):
        raise ValueError('无可用原始点云')
    if not (0<=col<10 and 0<=row<10):raise ValueError('无效分区')
    points=np.load(server.DATA/'cloud_sources'/(key+'.npy'),mmap_mode='r')
    w,s,lo,e,n,hi=meta['point_bounds']
    x=w+col*(e-w)/12
    y=s+row*(n-s)/12
    keep=(points['x']>=x)&(points['x']<=x+(e-w)/4)&(points['y']>=y)&(points['y']<=y+(n-s)/4)
    view=points[keep&~np.isin(points['cls'],[7,18])]
    if len(view)>2200000:view=view[::int(np.ceil(len(view)/2200000))]
    with np.load(site['path']) as data:
        z=data['elevation_m']
    height=view['z']-map_coordinates(z,[(view['y']-s)/(n-s)*(z.shape[0]-1),(view['x']-w)/(e-w)*(z.shape[1]-1)],order=1,mode='nearest')
    return pack_points(view,height,(w,s,lo,e,n,hi)).tobytes()


def separate(server,points,z,gx,gy,info,progress):
    progress('建立独立飞行障碍网格')
    rows,cols=z.shape
    w,s,e,n=map(float,(gx[0],gy[0],gx[-1],gy[-1]))
    def sample(arr,x,y):
        return map_coordinates(arr,[(y-s)/(n-s)*(arr.shape[0]-1),(x-w)/(e-w)*(arr.shape[1]-1)],order=1,mode='nearest')
    roof=z.copy()
    # Elevate all four vertices of the cell. Linear triangles and bilinear
    # interpolation cannot dip below any accepted return inside that cell.
    accepted=~np.isin(points['cls'],[7,18])
    if not accepted.any():raise ValueError('选区点云只包含噪声，请调整裁剪范围')
    q=points[accepted]
    for start in range(0,len(q),500000):
        block=q[start:start+500000]
        i=np.clip(((block['x'].astype(float)-w)/(e-w)*(cols-1)).astype(int),0,cols-2)
        j=np.clip(((block['y'].astype(float)-s)/(n-s)*(rows-1)).astype(int),0,rows-2)
        for a,b in ((0,0),(1,0),(0,1),(1,1)):
            np.maximum.at(roof,(j+a,i+b),block['z']+.01)
    below=0
    for start in range(0,len(q),500000):
        block=q[start:start+500000]
        below+=int((sample(roof,block['x'].astype(float),block['y'].astype(float))<block['z']-.001).sum())
    if below:raise ValueError('障碍包络检查未通过')
    info.update(checked_returns=len(q),above_envelope=below)
    del q
    progress('三维体素抽稀，保留独立回波')
    # Retain a real measured return in each occupied voxel, never a centroid.
    chosen=points[accepted]
    spacing=max(.28,min(.9,max(e-w,n-s)/800))
    while True:
        code=np.floor((chosen['x']-w)/spacing).astype('int64')
        code=(code<<16)+np.floor((chosen['y']-s)/spacing).astype('int64')
        code=(code<<20)+np.floor((chosen['z']-chosen['z'].min())/spacing).astype('int64')
        _,ids=np.unique(code,return_index=True)
        if len(ids)<=1800000:break
        spacing*=1.25
    del code
    view=chosen[ids]
    # Stable spatially mixed prefixes allow progressive point budgets.
    view=view[np.random.default_rng(17).permutation(len(view))]
    height=view['z']-sample(z,view['x'],view['y'])
    zmin,zmax=float(chosen['z'].min()),float(chosen['z'].max())
    packed=pack_points(view,height,(w,s,zmin,e,n,zmax))
    info.update(cloud_key=store_block(server,packed.tobytes()),point_count=len(view),spacing_m=spacing,
                point_bounds=[w,s,zmin,e,n,zmax],geometry='classified',
                cloud_format='xyz16-class8-intensity8-agl16-rgb16/v2' if info.get('rgb_max') else 'xyz16-class8-intensity8-agl16/v1')
    return roof


def local(server,cloud,X,Y,Z,z,x,y,frame):
    keep=(X>=x[0])&(X<=x[-1])&(Y>=y[0])&(Y<=y[-1])&(np.asarray(cloud.withheld)==0)
    colored=all(k in cloud.point_format.dimension_names for k in ('red','green','blue'))
    dtype=np.dtype(DTYPE.descr+[('rgb','<u2',(3,))]) if colored else DTYPE
    points=np.empty(int(keep.sum()),dtype=dtype)
    if not len(points):raise ValueError('裁剪区没有有效回波')
    if colored:
        for channel,key in enumerate(('red','green','blue')):
            points['rgb'][:,channel]=np.asarray(cloud[key])[keep]
        frame['rgb_max']=255 if points['rgb'].max()<=255 else 65535
    for key,a in zip(DTYPE.names,(X,Y,Z,cloud.classification,cloud.intensity,cloud.return_number)):
        points[key]=np.asarray(a)[keep]
    key=hashlib.sha256(memoryview(points).cast('B')).hexdigest()
    folder=server.DATA/'cloud_sources'
    folder.mkdir(exist_ok=True)
    path=folder/(key+'.npy')
    try:
        resource_ready.verify_cloud(server,dict(local_cloud=key,crop_count=len(points)))
    except (ValueError,FileNotFoundError):
        tmp=folder/(uuid.uuid4().hex+'.npy')
        np.save(tmp,points)
        tmp.replace(path)
    counts={str(int(k)):int(v) for k,v in zip(*np.unique(points['cls'],return_counts=True))}
    frame.update(local_cloud=key,source_count=len(X),crop_count=len(points),class_counts=counts,credit='本地分类点云')
    return separate(server,points,z,x,y,frame,lambda stage:None)
