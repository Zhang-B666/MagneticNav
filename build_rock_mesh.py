"""Extract a cropped, unlit GLB survey with measured vertex colours.

Use --detail-only to leave an existing overview untouched. Near views use
the same planar triangles with an extra colour sample per shared edge.
"""
import argparse,hashlib,io,json,struct
from pathlib import Path
import numpy as np
from PIL import Image
from scipy.ndimage import map_coordinates

def sample(image,uv):
    """Bilinear sampling at pixel centres, in the camera's sRGB space."""
    h,w=image.shape[:2]
    xy=np.clip(uv*[w,h]-.5,0,[w-1,h-1])
    i=xy.astype(np.int32)
    u,v=i.T
    j,k=np.minimum(u+1,w-1),np.minimum(v+1,h-1)
    a,b=(xy-i).T[:,:,None]
    return np.rint((image[v,u]*(1-a)+image[v,j]*a)*(1-b)+
                   (image[k,u]*(1-a)+image[k,j]*a)*b).astype('u1')

def blocks(triangles,xyz):
    # Spatial order lets the viewer cull off-camera geometry in close-ups.
    centers=xyz[triangles].mean(axis=1)[:,:2]
    cell=np.floor((centers-centers.min(axis=0))/20).astype('i4')
    key=cell[:,0]*(cell[:,1].max()+1)+cell[:,1]
    order=np.argsort(key,kind='stable').astype('<u4')
    starts=np.flatnonzero(np.diff(key[order]))+1
    headers=[]
    for group in np.split(order,starts):
        bounds=xyz[triangles[group].ravel()]
        headers.append(struct.pack('<I6f',len(group),*bounds.min(axis=0),*bounds.max(axis=0)))
    return len(headers),b''.join(headers)+order.tobytes()

def build(source,output,extent,detail_only):
    with source.open('rb') as f:
        xyz,idx,colors,edges,near=extract(f,extent)
    count=len(xyz)
    terrain=output.with_name('terrain.npz')
    if terrain.exists():
        with np.load(terrain) as grid:
            x,y=grid['x_m'],grid['y_m']
            v=xyz[(xyz[:,0]>=x[0])&(xyz[:,0]<=x[-1])&(xyz[:,1]>=y[0])&(xyz[:,1]<=y[-1])]
            if len(v) and 'surface_m' in grid:
                position=[np.interp(v[:,1],y,np.arange(len(y))),np.interp(v[:,0],x,np.arange(len(x)))]
                clearance=map_coordinates(grid['surface_m'],position,order=1)-v[:,2]
                print('above unpadded guard',int((clearance<0).sum()),'max',-clearance.min())
    base=(struct.pack('<II',count,idx.size)+xyz.astype('<f4').tobytes()+
          idx.astype('<u4').tobytes()+colors.tobytes())
    if detail_only:
        if output.read_bytes()!=base:
            raise ValueError('原始网格与摄影档案不匹配，未生成近景')
    else:
        output.write_bytes(base)
    groups,table=blocks(idx,xyz)
    body=table+edges.astype('<u4').tobytes()+near.tobytes()
    header=struct.pack('<4sIIII32s32s',b'MID1',count,len(idx),len(near),groups,
                       hashlib.sha256(base).digest(),hashlib.sha256(body).digest())
    target=output.with_name(output.stem+'-detail.bin')
    target.write_bytes(header+body)
    print(target,len(header)+len(body),'bytes,',len(idx),'faces,',len(near),'measured colours,',groups,'groups')

def extract(f,extent):
    if f.read(8)!=b'glTF\x02\x00\x00\x00':raise ValueError('需要二进制 glTF 2.0 数据')
    f.seek(12)
    n=int.from_bytes(f.read(4),'little')
    f.read(4)
    d=json.loads(f.read(n))
    f.read(8)
    start=f.tell()
    if len(d['meshes'])!=1:raise ValueError('请提供单个已配准网格')
    def data(i):
        q=d['bufferViews'][i]
        f.seek(start+q.get('byteOffset',0))
        return f.read(q['byteLength'])
    def array(i):
        q=d['accessors'][i]
        dtype=np.dtype({5121:'u1',5123:'<u2',5125:'<u4',5126:'<f4'}[q['componentType']])
        size={'SCALAR':1,'VEC2':2,'VEC3':3}[q['type']]
        stride=d['bufferViews'][q['bufferView']].get('byteStride',size*dtype.itemsize)
        return np.ndarray((q['count'],size),dtype,data(q['bufferView']),offset=q.get('byteOffset',0),
                          strides=(stride,dtype.itemsize))
    points=[];colors=[];faces=[];resampled=[];edges=[];midpoints=[]
    count=mid=0
    for p in d['meshes'][0]['primitives']:
        if p.get('mode',4)!=4:raise ValueError('仅支持三角面网格')
        attrs=p['attributes']
        pos=array(attrs['POSITION']).reshape(-1,3)[:,[0,2,1]].copy()
        pos[:,1]*=-1
        indices=array(p['indices']).reshape(-1,3)
        keep=(abs(pos[:,:2])<=extent).all(axis=1)
        indices=indices[keep[indices].all(axis=1)]
        if not len(indices):continue
        ids,inv=np.unique(indices.ravel(),return_inverse=True)
        part=pos[ids]
        source_uv=array(attrs['TEXCOORD_0'])
        uv=source_uv[ids].astype(float)
        if source_uv.dtype.kind=='u':uv/=np.iinfo(source_uv.dtype).max
        if not np.isfinite(uv).all() or uv.min()<0 or uv.max()>1:raise ValueError('需要图集范围内的测量坐标')
        tris=inv.reshape(-1,3)
        pairs=np.stack([tris,np.roll(tris,-1,axis=1)],axis=2).reshape(-1,2)
        pairs.sort(axis=1)
        # Keep distinct UV seams. Shared edges inside a UV chart only need one sample.
        ends,ref=np.unique(pairs,axis=0,return_inverse=True)
        edges.append(ref.ravel()+mid)
        mid+=len(ends)
        tex=d['materials'][p['material']]['pbrMetallicRoughness']['baseColorTexture']['index']
        pic=d['images'][d['textures'][tex]['source']]
        with Image.open(io.BytesIO(data(pic['bufferView']))) as im:
            rgb=np.asarray(im.convert('RGB'))
            u,v=np.rint(uv*[im.width-1,im.height-1]).astype(int).T
            colors.append(rgb[v,u])
            resampled.append(sample(rgb,uv))
            midpoints.append(sample(rgb,uv[ends].mean(axis=1)))
            del rgb
        faces.append(tris+count)
        count+=len(part)
        points.append(part)
    if not points:raise ValueError('测区内没有完整的三角面')
    return tuple(np.concatenate(a) for a in (points,faces,colors,edges,resampled+midpoints))

if __name__=='__main__':
    base=Path(__file__).resolve().parent/'dist/outcrop'
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source',type=Path,default=base/'Piz.glb')
    cli.add_argument('--output',type=Path,default=base/'rock.bin')
    cli.add_argument('--extent',type=float,default=97,help='Half-width in local metres, including border')
    cli.add_argument('--detail-only',action='store_true')
    args=cli.parse_args()
    build(args.source,args.output,args.extent,args.detail_only)
