"""Explicit numeric backends; all preserve the installed prism equations."""
from collections import OrderedDict
import numpy as np
from numba import njit, prange
from choclo.prism import magnetic_field

@njit(parallel=True,cache=True,fastmath=False)
def ordered_cpu8(points,boxes,magnetization):
    values=np.empty((len(points),len(boxes),3))
    for index in prange(len(points)*len(boxes)):
        i,j=index//len(boxes),index%len(boxes)
        w,e,s,n,bottom,top=boxes[j]
        bx,by,bz=magnetic_field(points[i,0],points[i,1],points[i,2],w,e,s,n,bottom,top,
            magnetization[0],magnetization[1],magnetization[2])
        values[i,j,0]=bx*1e9;values[i,j,1]=by*1e9;values[i,j,2]=bz*1e9
    result=np.zeros((len(points),3))
    for i in range(len(points)):
        for j in range(len(boxes)):
            for k in range(3):result[i,k]+=values[i,j,k]
    return result

_operators=OrderedDict()
_kernel=None
def cuda_float64(points,boxes,magnetization):
    global _kernel
    from numba import cuda
    if _kernel is None:
        from .prism_cuda_equations import magnetic_field as device_field
        @cuda.jit(fastmath=False)
        def values_kernel(p,b,m,v):
            index=cuda.grid(1)
            if index>=len(p)*len(b):return
            i,j=index//len(b),index%len(b)
            bx,by,bz=device_field(p[i,0],p[i,1],p[i,2],b[j,0],b[j,1],b[j,2],b[j,3],b[j,4],b[j,5],m[0],m[1],m[2])
            v[i,j,0]=bx*1e9;v[i,j,1]=by*1e9;v[i,j,2]=bz*1e9
        _kernel=values_kernel
    p=np.asarray(points,dtype=np.float64);b=np.asarray(boxes,dtype=np.float64);m=np.asarray(magnetization,dtype=np.float64)
    if p.ndim!=2 or p.shape[1]!=3 or b.ndim!=2 or b.shape[1]!=6 or m.shape!=(3,) or not np.isfinite(p).all():
        raise ValueError('Finite XYZ points, prism boxes and magnetization required')
    if not len(p) or not len(b):return np.zeros((len(p),3))
    key=(id(b),tuple(m))
    if key not in _operators:_operators[key]=(b,cuda.to_device(np.ascontiguousarray(b)),cuda.to_device(m))
    saved,db,dm=_operators[key]
    assert saved is b
    _operators.move_to_end(key)
    while len(_operators)>8:_operators.popitem(last=False)
    result=[]
    for start in range(0,len(p),4):
        part=np.ascontiguousarray(p[start:start+4]);dp=cuda.to_device(part)
        values=cuda.device_array((len(part),len(b),3),dtype=np.float64)
        count=len(part)*len(b);_kernel[(count+127)//128,128](dp,db,dm,values)
        result.append(values.copy_to_host().sum(axis=1))
    return np.concatenate(result,axis=0)

def get_integrator(backend):
    if backend=='original_cpu':
        from .source_seeking.terrain_response import _integrate_prisms
        return _integrate_prisms
    if backend=='ordered_cpu8':return ordered_cpu8
    if backend=='cuda_float64':return cuda_float64
    raise ValueError('Unsupported prism backend: '+backend)

def unit_field(points,boxes,earth,backend):
    inc,dec=np.deg2rad([earth['inclination_deg'],earth['declination_deg']])
    direction=np.array([np.cos(inc)*np.sin(dec),np.cos(inc)*np.cos(dec),-np.sin(inc)])
    magnetization=float(earth['intensity_nt'])*1e-9/(4e-7*np.pi)*direction
    return get_integrator(backend)(np.atleast_2d(np.asarray(points,float)),np.asarray(boxes,float),magnetization)
