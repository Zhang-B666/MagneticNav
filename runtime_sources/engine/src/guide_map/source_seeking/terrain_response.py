"""Public-DEM-only induced terrain response; no geological truth imports.

The assumed host is a finite, uniformly susceptible layer below the DEM.
Prism integration is exact for each flat-topped column; DEM quadrature and
interpolation errors are measured separately. Susceptibility is dimensionless.
"""
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.interpolate import RegularGridInterpolator
from numba import njit, prange
from choclo.prism import magnetic_field


@njit(parallel=True,cache=True)
def _integrate_prisms(points, boxes, magnetization):
    result=np.zeros((len(points),3))
    for i in prange(len(points)):
        for j in range(len(boxes)):
            w,e,s,n,bottom,top=boxes[j]
            bx,by,bz=magnetic_field(points[i,0],points[i,1],points[i,2],
                w,e,s,n,bottom,top,magnetization[0],magnetization[1],magnetization[2])
            result[i,0]+=bx*1e9;result[i,1]+=by*1e9;result[i,2]+=bz*1e9
    return result


@dataclass
class TerrainResponse:
    interpolator: object
    metadata: dict
    basis_count: int = 1
    ground: object = None

    @classmethod
    def load(cls, path):
        with np.load(path, allow_pickle=False) as data:
            axes = (data['z_m'], data['y_m'], data['x_m'])
            values = data['unit_field_nt']
            metadata = json.loads(str(data['metadata_json']))
            if values.ndim == 4: values=values[...,None,:]
            if values.shape[:3] != tuple(len(a) for a in axes) or values.shape[-1] != 3:
                raise ValueError('Invalid terrain response dimensions')
            if not np.isfinite(values).all():
                raise ValueError('Non-finite terrain response')
            ground = None
            if metadata.get('vertical_coordinate') == 'agl':
                if 'ground_dem_path' in metadata:
                    if metadata.get('coordinate_reference')=='cubic_dem':
                        from ..corridor_coordinates import coordinate_ground
                        ground=coordinate_ground(metadata['ground_dem_path'])
                    else:
                        with np.load(metadata['ground_dem_path'],allow_pickle=False) as dem:
                            ground=RegularGridInterpolator((dem['y_m'],dem['x_m']),dem['elevation_m'],bounds_error=True)
                else:
                    ground=RegularGridInterpolator((data['ground_y_m'],data['ground_x_m']),data['ground_m'],bounds_error=True)
            method=metadata.get('interpolation_method','linear')
            kwargs=dict(method=method,bounds_error=True)
            if method=='cubic':kwargs['solver_args']={'rtol':1e-10,'atol':1e-12}
            return cls(RegularGridInterpolator(axes, values, **kwargs), metadata, values.shape[-2],ground)

    def __call__(self, positions):
        p = np.atleast_2d(positions)
        from collections import OrderedDict
        if not hasattr(self,'_cache'):self._cache=OrderedDict()
        key=np.ascontiguousarray(p,dtype=float).tobytes()
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]
        q=np.asarray(p[:, [2, 1, 0]],float).copy()
        if self.ground is not None: q[:,0]-=self.ground(p[:,[1,0]])
        values=self.interpolator(q);values.setflags(write=False)
        self._cache[key]=values
        while len(self._cache)>128:self._cache.popitem(last=False)
        return values


def _edges(lo, hi, cell_m, core_half_m=130., growth=1.25):
    """Fine central columns, geometrically expanding public peripheral DEM."""
    if cell_m <= 0 or hi <= lo:
        raise ValueError('Invalid terrain quadrature bounds')
    a, b = max(lo, -core_half_m), min(hi, core_half_m)
    center = np.linspace(a, b, max(1, int(np.ceil((b-a)/cell_m)))+1)
    left = [a]; width = cell_m
    while left[-1] > lo:
        left.append(max(lo, left[-1]-width)); width *= growth
    right = [b]; width = cell_m
    while right[-1] < hi:
        right.append(min(hi, right[-1]+width)); width *= growth
    return np.r_[left[:0:-1], center, right[1:]]


def validate_response_basis(response, positions):
    """Public response identifiability diagnostic; not a posterior success claim."""
    values=response(positions)
    matrix=values.transpose(0,2,1).reshape(-1,response.basis_count)
    norms=np.linalg.norm(matrix,axis=0)
    if np.any(norms<=1e-12):raise ValueError('Zero terrain basis')
    singular=np.linalg.svd(matrix/norms,compute_uv=False)
    rank=int(np.linalg.matrix_rank(matrix/norms))
    if rank<response.basis_count:raise ValueError('Numerically dependent terrain bases')
    return dict(rank=rank,normalized_condition=float(singular[0]/singular[-1]),
                sampled_geometry_only=True)


def public_prisms(dem_path, thickness_m=120., column_m=6.):
    if thickness_m <= 0:
        raise ValueError('Host thickness must be positive')
    with np.load(dem_path, allow_pickle=False) as data:
        x = data['x_m'] if 'x_m' in data else data['x']
        y = data['y_m'] if 'y_m' in data else data['y']
        h = data['elevation_m'] if 'elevation_m' in data else data['elevation']
    ground = RegularGridInterpolator((y, x), h, bounds_error=True)
    xe, ye = _edges(x[0], x[-1], column_m), _edges(y[0], y[-1], column_m)
    west, south = np.meshgrid(xe[:-1], ye[:-1])
    east, north = np.meshgrid(xe[1:], ye[1:])
    top = ground(np.c_[((south+north)/2).ravel(), ((west+east)/2).ravel()])
    prisms = np.c_[west.ravel(), east.ravel(), south.ravel(), north.ravel(), top-thickness_m, top]
    return prisms


def unit_field(positions, prisms, earth):
    """Exact rectangular-prism response at chi=1, nT (prescribed induction)."""
    inc, dec = np.deg2rad([earth['inclination_deg'], earth['declination_deg']])
    direction = np.array([np.cos(inc)*np.sin(dec), np.cos(inc)*np.cos(dec), -np.sin(inc)])
    magnetization = float(earth['intensity_nt'])*1e-9/(4e-7*np.pi)*direction
    return _integrate_prisms(np.asarray(positions, float), np.asarray(prisms, float), magnetization)


def prepare_response(dem_path, output_path, earth, x_m, y_m, z_m,
                     thickness_m=120., column_m=6., check_count=24):
    """Prepare template and reproducible independent off-grid accuracy checks.

    Only DEM and public main-field parameters are accepted, never a scenario
    geological configuration. Error is reported per unit susceptibility;
    multiply by the admitted susceptibility bound for an absolute nT budget.
    """
    x,y,z = (np.asarray(a,float) for a in (x_m,y_m,z_m))
    zz,yy,xx = np.meshgrid(z,y,x,indexing='ij')
    points = np.c_[xx.ravel(),yy.ravel(),zz.ravel()]
    prisms = public_prisms(dem_path, thickness_m, column_m)
    values = unit_field(points, prisms, earth).reshape(len(z),len(y),len(x),3)
    metadata = dict(model='finite_uniform_induced_host',thickness_m=float(thickness_m),
        central_column_m=float(column_m),peripheral_growth=1.25,prism_count=len(prisms),
        unit='nT per SI susceptibility',earth=dict(earth),
        dem_sha256=hashlib.sha256(Path(dem_path).read_bytes()).hexdigest(),
        assumptions=['known induced direction','uniform susceptibility','finite public DEM footprint',
                     'constant thickness below surface','no remanence or self-demagnetization'])
    if check_count:
        rng=np.random.default_rng(82731)
        check=np.column_stack([rng.uniform(a[0],a[-1],check_count) for a in (x,y,z)])
        direct=unit_field(check,prisms,earth)
        fine=unit_field(check,public_prisms(dem_path,thickness_m,column_m/2),earth)
        interpolated=RegularGridInterpolator((z,y,x),values)(check[:,[2,1,0]])
        metadata['accuracy_check']=dict(count=int(check_count),seed=82731,
            interpolation_max_vector_nt_per_chi=float(np.linalg.norm(interpolated-direct,axis=1).max()),
            quadrature_max_vector_nt_per_chi=float(np.linalg.norm(direct-fine,axis=1).max()),
            note='Sampled diagnostic, not a uniform error guarantee or host-model validation.')
    output_path=Path(output_path);output_path.parent.mkdir(parents=True,exist_ok=True)
    np.savez_compressed(output_path,x_m=x,y_m=y,z_m=z,unit_field_nt=values,metadata_json=json.dumps(metadata))
    return metadata
