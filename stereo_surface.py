"""Local down-looking, rectified stereo pairs with known metric baseline."""
import base64
import hashlib
import io
import sys
import threading
import numpy as np
from PIL import Image
from scipy.spatial import cKDTree
from map_sources import publish

LOCK=threading.Lock()


def build(server,body):
    if not LOCK.acquire(False):
        raise ValueError('已有双目任务正在重建')
    try:
        return reconstruct(server,body)
    finally:
        LOCK.release()


def reconstruct(server,body):
    vendor=str(server.ROOT/'geo_vendor')
    if vendor not in sys.path:sys.path.insert(0,vendor)
    import cv2
    focal=server.finite(body['focal'],'校正后焦距',10,100000)
    baseline=server.finite(body['baseline'],'基线长度',.01,2000)
    photos=[]
    hashes=[]
    for name in ('left','right'):
        raw=base64.b64decode(body[name]['data'],validate=True)
        with Image.open(io.BytesIO(raw)) as im:
            if im.format not in ('JPEG','PNG') or im.width*im.height>20000000 or min(im.size)<160:
                raise ValueError('请选择 160 像素以上、2000 万像素以内的 JPG 或 PNG')
            if photos and im.size!=size:
                raise ValueError('左右影像尺寸必须一致')
            size=im.size
            scale=min(1.,1600/im.width,1600/im.height)
            photos.append(np.asarray(im.convert('RGB').resize(tuple(round(v*scale) for v in size))))
            hashes.append(hashlib.sha256(raw).hexdigest())
    if hashes[0]==hashes[1]:
        raise ValueError('两幅图完全相同，无法计算视差')
    a,b=[cv2.cvtColor(pic,cv2.COLOR_RGB2GRAY) for pic in photos]
    h,w=a.shape
    n=min(256,w//48*16)
    if n<16 or h<80:raise ValueError('影像长宽比过大')
    def match(first,second):
        matcher=cv2.StereoSGBM_create(minDisparity=0,numDisparities=n,blockSize=5,
            P1=200,P2=800,disp12MaxDiff=1,uniquenessRatio=12,speckleWindowSize=80,
            speckleRange=2,mode=cv2.STEREO_SGBM_MODE_SGBM_3WAY)
        return matcher.compute(first,second).astype(float)/16
    d=match(a,b)
    rev=match(np.fliplr(b),np.fliplr(a))[:,::-1]
    v,u=np.indices(d.shape)
    valid=(d>=2)&(d<n-1)&(np.abs(d-rev[v,np.clip(np.rint(u-d).astype(int),0,w-1)])<=1)
    if valid.mean()<.16:raise ValueError('可靠匹配不足 16%，请检查左右顺序、水平校正、重叠与纹理')
    v,u=v[valid],u[valid]
    distance=baseline*focal*scale/d[valid]
    x=(u-(w-1)/2)*distance/(focal*scale)
    y=((h-1)/2-v)*distance/(focal*scale)
    # Trim border occlusions. Reject large holes rather than extrapolate them.
    xmin,xmax=np.quantile(x,[.07,.93])
    ymin,ymax=np.quantile(y,[.07,.93])
    width,height=xmax-xmin,ymax-ymin
    if min(width,height)<1 or max(width,height)>5000:
        raise ValueError('重建范围不在 1–5000 米，请核对焦距与基线')
    cols,rows=[max(3,round(257*s/max(width,height))) for s in (width,height)]
    east,north=np.linspace(xmin,xmax,cols),np.linspace(ymin,ymax,rows)
    tree=cKDTree(np.c_[x,y])
    dist,index=tree.query(np.stack(np.meshgrid(east,north),axis=-1),k=5)
    if dist[:,:,0].max()>.04*min(width,height):
        raise ValueError('重建存在大面积空洞，请提供覆盖更完整的正射双目影像')
    z=-np.median(distance[index],axis=2)
    origin=float(np.median(z))
    rgb=photos[0][v[index[:,:,0]],u[index[:,:,0]]][::-1]
    metadata=dict(data_kind='stereo',geometry='stereo',credit='本地双目 · OpenCV StereoSGBM',
        vertical='相对中位面',origin=[float((xmin+xmax)/2),float((ymin+ymax)/2),origin],
        focal_px=focal,baseline_m=baseline,image_hashes=hashes,match_fraction=float(valid.mean()),
        max_fill_m=float(dist[:,:,0].max()),samples=int(valid.sum()))
    return publish(server,'双目重建 · '+hashes[0][:8],
        dict(x_m=east-east.mean(),y_m=north-north.mean(),elevation_m=z-origin,texture_rgb=rgb),metadata)
