"""Direct magnetic readings from the same piecewise-constant cells used by SimPEG.

The three source columns store mu0*M in nT.  At each shared corner sum signed
cell coefficients once, then evaluate the six independent tensor components
only once per corner per receiver. No regional field is added here.
"""
import hashlib
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
import zipfile

import numpy as np
from numba import njit
from choclo import prism
from guide_map.models import FieldSample, MagneticFieldVolume
from guide_map.magnetics import MU0


NT_PER_AM = MU0 * 1e9
MAX_COUPLED_CELLS = 512
SIGNS = (-1., 1., 1., -1., 1., -1., -1., 1.)


@njit(cache=True)
def _tensor(x, y, z):
    distance = np.sqrt(x*x + y*y + z*z)
    return (prism.kernel_ee(x, y, z, distance), prism.kernel_en(x, y, z, distance),
            prism.kernel_eu(x, y, z, distance), prism.kernel_nn(x, y, z, distance),
            prism.kernel_nu(x, y, z, distance), prism.kernel_uu(x, y, z, distance))


@njit(cache=True, nogil=True)
def _integral(points, sources):
    values = np.zeros((len(points), 3))
    for i in range(len(points)):
        e, n, u = points[i]
        east = north = up = 0.
        for j in range(len(sources)):
            x, y, z, a, b, c = sources[j]
            xx, xy, xz, yy, yz, zz = _tensor(x-e, y-n, z-u)
            east += xx*a + xy*b + xz*c
            north += xy*a + yy*b + yz*c
            up += xz*a + yz*b + zz*c
        values[i, 0] = east
        values[i, 1] = north
        values[i, 2] = up
    return values


def _geometry(earth):
    mesh = earth.mesh
    nodes = mesh.total_nodes if hasattr(mesh, 'total_nodes') else mesh.nodes
    return nodes, mesh.cell_nodes[earth.active_cells]


def _corners(nodes, indices, magnetic_nt):
    coefficients = np.zeros_like(nodes, dtype=float)
    magnitude = np.zeros_like(coefficients)
    for i, sign in enumerate(SIGNS):
        np.add.at(coefficients, indices[:, i], sign*magnetic_nt)
        np.add.at(magnitude, indices[:, i], np.abs(magnetic_nt))
    # Eight contributions at most. Discard only sums indistinguishable from
    # zero at their local floating-point scale, never by absolute field strength.
    used = np.any(np.abs(coefficients) > 8*np.finfo(float).eps*magnitude,axis=1)
    return np.ascontiguousarray(np.column_stack((nodes[used], coefficients[used]/(4*np.pi))))


def integrate(points, sources):
    points = np.ascontiguousarray(points, dtype=float).reshape(-1,3)
    values = _integral(points, sources)
    singular = ~np.isfinite(values).all(axis=1)
    if singular.any():
        offsets = np.array(list(np.ndindex(2,2,2))) * .02 - .01
        shifted = points[singular,None,:] + offsets
        values[singular] = _integral(shifted.reshape(-1,3),sources).reshape(-1,8,3).mean(axis=1)
        if not np.isfinite(values).all():
            raise ValueError('棱柱磁场计算出现非有限值，请检查磁体、岩层或接收点位置')
    return values


def grid_values(points, sources, direction, update=None, stage='已正演网格点'):
    """Apply the prism operator in bounded, independently cancellable receiver batches."""
    points = np.ascontiguousarray(points,dtype=float).reshape(-1,3)
    result = np.empty((len(points),4))
    if update:update('准备棱柱积分核')
    # Compile the kernel once outside worker threads. Bound work in flight to
    # one small batch per thread, even for the largest supported grid.
    result[:1,:3] = _integral(points[:1],sources)
    batch = max(16,min(1024,1_500_000//max(1,len(sources))))
    workers = min(8,max(1,(os.cpu_count() or 2)//2))
    done = 1
    if update:update(stage,done,len(points))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix='magnetic') as pool:
        for first in range(1,len(points),batch*workers):
            tasks = {pool.submit(_integral,points[i:i+batch],sources):i
                     for i in range(first,min(first+batch*workers,len(points)),batch)}
            for task in as_completed(tasks):
                start = tasks[task]
                values = task.result()
                result[start:start+len(values),:3] = values
                done += len(values)
                if update:update(stage,done,len(points))
    result[:,3] = np.einsum('ij,j->i',result[:,:3],direction)
    return result


@njit(cache=True, nogil=True)
def _interaction(centres, corners):
    """Collocate demagnetizing H at cell centres; rows and columns are in ENU triples."""
    n = len(centres)
    matrix = np.zeros((3*n, 3*n))
    for i in range(n):
        for j in range(n):
            a = b = c = d = e = f = 0.
            for k in range(8):
                x, y, z = corners[j,k] - centres[i]
                xx, xy, xz, yy, yz, zz = _tensor(x,y,z)
                s = SIGNS[k] / (4*np.pi)
                a += s*xx
                b += s*xy
                c += s*xz
                d += s*yy
                e += s*yz
                f += s*zz
            r,t = 3*i,3*j
            matrix[r,t] = a
            matrix[r,t+1] = matrix[r+1,t] = b
            matrix[r,t+2] = matrix[r+2,t] = c
            matrix[r+1,t+1] = d
            matrix[r+1,t+2] = matrix[r+2,t+1] = e
            matrix[r+2,t+2] = f
    return matrix


def magnetize(earth, induced_nt, mode):
    if mode not in ('linear', 'ore_cells'):
        raise ValueError('磁化模式仅支持线性叠加或磁体单元耦合')
    nodes, cells = _geometry(earth)
    ore = earth.body_id > 0
    n = int(ore.sum())
    magnetic_nt = induced_nt + NT_PER_AM*earth.remanent_magnetization_enu_am
    info = dict(mode=mode, ore_cells=n, residual_am=None, max_correction_am=None)
    if mode == 'ore_cells' and n:
        if n > MAX_COUPLED_CELLS:
            raise ValueError(f'磁体占用 {n} 个单元，超过耦合求解的 {MAX_COUPLED_CELLS} 个上限。请缩小磁体范围或选择线性叠加。')
        corners = nodes[cells[ore]]
        centres = corners.mean(axis=1)
        host = _corners(nodes,cells[~ore],magnetic_nt[~ore])
        host_field = integrate(centres,host)
        # The Hessian of the prism potential gives mu0*H, including the
        # negative self term inside a source cell. Do not add mu0*M locally.
        tensor = _interaction(centres,corners)
        trace = np.diag(tensor).reshape(-1,3).sum(axis=1)
        if not np.isfinite(tensor).all() or not np.allclose(trace,-1.,atol=1.e-10,rtol=0):
            raise ValueError('自退磁张量无效，请检查地下单元几何')
        chi = earth.susceptibility_si[ore,None]
        rhs = magnetic_nt[ore] + chi*host_field
        lhs = -np.repeat(chi,3,axis=0)*tensor
        lhs.flat[::3*n+1] += 1.
        try:
            solved = np.linalg.solve(lhs,rhs.ravel()).reshape(-1,3)
        except np.linalg.LinAlgError as error:
            raise ValueError('磁体耦合方程无法求解，请检查磁化率与几何') from error
        residual = np.linalg.norm((lhs@solved.ravel()).reshape(-1,3)-rhs,axis=1).max()
        if not np.isfinite(residual) or residual > 1.e-9*max(1.,float(np.max(np.abs(rhs)))):
            raise ValueError('磁体耦合方程残差过大，未采用该解')
        info.update(residual_am=float(residual/NT_PER_AM),
                    max_correction_am=float(np.linalg.norm(solved-magnetic_nt[ore],axis=1).max()/NT_PER_AM))
        magnetic_nt[ore] = solved
    sources = _corners(nodes,cells,magnetic_nt)
    return magnetic_nt, sources, info


def _digest(a):
    return hashlib.sha256(a.tobytes()).hexdigest()


class PrismVolume(MagneticFieldVolume):
    """Extend the engine's public field contract and persist all inputs in one archive."""

    def bind(self,sources):
        if sources.ndim != 2 or sources.shape[1] != 6 or not np.isfinite(sources).all():
            raise ValueError('磁场棱柱系数格式错误')
        self._sources = np.ascontiguousarray(sources,dtype=float)
        self._direction = self.background_field_world_nt/np.linalg.norm(self.background_field_world_nt)
        self._low = np.array([self.x_m[0],self.y_m[0],self.z_m[0]])
        self._high = np.array([self.x_m[-1],self.y_m[-1],self.z_m[-1]])
        self._slice = None
        self.metadata.update(sampler='prism_direct', corner_count=len(sources),
                             source_digest=_digest(self._sources))
        return self

    def save_npz(self,path):
        if not hasattr(self,'_sources'):
            return super().save_npz(path)
        items = {'prism_sources': self._sources}
        if self._slice is not None:
            altitude, _, values = self._slice
            items['prism_slice'] = values
            self.metadata['prism_slice'] = dict(height=altitude,digest=_digest(values))
        super().save_npz(path)
        with zipfile.ZipFile(path,'a',compression=zipfile.ZIP_DEFLATED) as archive:
            for name, array in items.items():
                with archive.open(name+'.npy','w') as stream:
                    np.lib.format.write_array(stream,array,allow_pickle=False)

    @classmethod
    def load_npz(cls,path,metadata=None):
        volume = super().load_npz(path,metadata)
        if volume.metadata.get('sampler') != 'prism_direct':
            return volume
        with np.load(Path(path),allow_pickle=False) as data:
            sources = data['prism_sources']
            ref = volume.metadata.get('prism_slice')
            if ref:
                values = data['prism_slice']
                if _digest(values) != ref['digest'] or values.shape != (len(volume.y_m),len(volume.x_m),3):
                    raise ValueError('解析切片校验失败')
        if _digest(sources) != volume.metadata.get('source_digest'):
            raise ValueError('磁场棱柱系数校验失败')
        volume.bind(sources)
        if ref:
            volume._slice = (ref['height'],volume._positions(ref['height']),values)
        return volume

    def sample_world(self,position_enu_m):
        if not hasattr(self,'_sources'):
            return super().sample_world(position_enu_m)
        p = np.asarray(position_enu_m,dtype=float)
        if not np.all((self._low <= p) & (p <= self._high)):
            return FieldSample(p,np.full(3,np.nan),np.nan,False,'OUT_OF_FIELD')
        field = integrate(p,self._sources)[0]
        return FieldSample(p,field,float(field@self._direction),True)

    def _positions(self,altitude_m):
        xx,yy = np.meshgrid(self.x_m,self.y_m)
        return np.stack((xx,yy,np.full_like(xx,altitude_m)),axis=-1)

    def prepare_slice(self,altitude_m,update=None):
        points = self._positions(altitude_m)
        values = grid_values(points,self._sources,self._direction,update,'计算探头参考切片')
        if not np.isfinite(values).all():
            raise ValueError('解析切片出现非有限值，请检查切片高程')
        self._slice = (altitude_m,points,np.ascontiguousarray(values[:,:3]).reshape(points.shape))

    def horizontal_slice(self,altitude_m,component='tmi'):
        if not hasattr(self,'_sources'):
            return super().horizontal_slice(altitude_m,component)
        if not self.z_m[0] <= altitude_m <= self.z_m[-1]:
            raise ValueError('切片高程超出正演范围')
        if self._slice is None or self._slice[0] != altitude_m:
            self.prepare_slice(altitude_m)
        _,points,field = self._slice
        if component == 'tmi_total':
            return np.linalg.norm(self.background_field_at(points)+field,axis=2)
        if component == 'tmi':
            return field@self._direction
        return field[:,:,[ 'bx','by','bz' ].index(component)]
