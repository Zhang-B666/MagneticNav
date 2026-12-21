"""Fixed-physics local field tiles. Public and simulator roles are disjoint.

No extrapolation, silent tolerance adjustment, or whole-volume preparation.
Acceptance is sampled, not a uniform error bound. Failed tiles are never used.
"""
import hashlib
import json
from pathlib import Path
from time import perf_counter
import numpy as np
from scipy.interpolate import RegularGridInterpolator
from scipy.linalg import null_space
from scipy.stats import qmc
from functools import lru_cache
from collections import OrderedDict
from .source_seeking.terrain_response import unit_field


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def errors(a, b):
    d = (a-b).reshape(-1, 4, 3)
    return dict(vector_nt=float(np.linalg.norm(d, axis=-1).max()),
                difference_nt=float(np.linalg.norm(d[:, 1:]-d[:, :1], axis=-1).max()))


def within(error, vector, difference):
    return error['vector_nt'] <= vector and error['difference_nt'] <= difference


def semantic_tile_key(direct, bounds, coefficient_bound, size, vector, difference):
    """Content identity, separate from the complete experiment source hash.

    Bump this numerical schema whenever physics/fit/validation semantics change.
    Moving a DEM file or editing unrelated telemetry is not a physical change.
    """
    spec={k:v for k,v in direct.spec.items() if k!='dem_path'}
    identity=dict(schema='finite_prism_local_tile_v2',direct_type=type(direct).__name__,
        spec=spec,bounds=np.asarray(bounds,float).tolist(),coefficient_bound=float(coefficient_bound),
        size=float(size),vector_budget=float(vector),difference_budget=float(difference),
        prism_geometry='column_boxes_core132_initial0.75_growth1.05_v1')
    return hashlib.sha256(json.dumps(identity,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def column_boxes(dem_path, half, cell, core=132., initial=.75, growth=1.05,
                 top_depth=0., bottom_depth=120., split_all=False, peripheral_split=False, refinements=0):
    """Same finite uniform-layer geometry as the public response audits."""
    with np.load(dem_path, allow_pickle=False) as data:
        ground = RegularGridInterpolator((data['y_m'], data['x_m']), data['elevation_m'], bounds_error=True)
    outer = [core]; width = initial
    while outer[-1] < half:
        outer.append(min(half, outer[-1]+width)); width *= growth
    if peripheral_split: outer=np.sort(np.r_[outer, (np.asarray(outer[:-1])+outer[1:])/2]).tolist()
    edges = np.r_[-np.asarray(outer[:0:-1]), np.linspace(-core, core, int(round(2*core/cell))+1), outer[1:]]
    if split_all: edges = np.sort(np.r_[edges, (edges[:-1]+edges[1:])/2])
    for _ in range(int(refinements)):
        edges=np.sort(np.r_[edges,(edges[:-1]+edges[1:])/2])
    w, s = np.meshgrid(edges[:-1], edges[:-1]); e, n = np.meshgrid(edges[1:], edges[1:])
    top = ground(np.c_[((s+n)/2).ravel(), ((w+e)/2).ravel()])
    return np.c_[w.ravel(), e.ravel(), s.ravel(), n.ravel(), top-bottom_depth, top-top_depth]


class PublicPrismField:
    """Accept only an explicit public allowlist, never scenario/geological truth."""
    basis_count = 1
    def __init__(self, spec, *, numeric_backend='original_cpu'):
        allowed = {'role', 'dem_path', 'dem_sha256', 'earth', 'half_extent_m', 'cell_m', 'chi_upper', 'bounds_m', 'peripheral_split', 'vertical_coordinate', 'quadrature_refinements', 'top_depth_m', 'bottom_depth_m'}
        if set(spec)-allowed or spec.get('role') != 'public':
            raise ValueError('Public field specification contains non-public inputs')
        if sha(spec['dem_path']) != spec['dem_sha256']: raise ValueError('Public DEM changed')
        top_depth=float(spec.get('top_depth_m',0.));bottom_depth=float(spec.get('bottom_depth_m',120.))
        if not np.isfinite([top_depth,bottom_depth]).all() or not 0<=top_depth<bottom_depth:
            raise ValueError('Invalid public layer depths')
        self.spec = dict(spec)
        self.numeric_backend = numeric_backend
        self.metadata = dict(earth=spec['earth'], model='finite_uniform_induced_host',
                             dem_sha256=spec['dem_sha256'], sampled_not_uniform_guarantee=True)
        self.boxes = column_boxes(spec['dem_path'], spec['half_extent_m'], spec['cell_m'],
                                  peripheral_split=spec.get('peripheral_split',False),
                                  refinements=spec.get('quadrature_refinements',0),
                                  top_depth=top_depth,bottom_depth=bottom_depth)
    def __call__(self, points):
        if self.numeric_backend=='original_cpu':return unit_field(points, self.boxes, self.spec['earth'])
        from .prism_backend import unit_field as selected_unit_field
        return selected_unit_field(points,self.boxes,self.spec['earth'],self.numeric_backend)


class AcceptedTiles:
    """World-coordinate cubic local tiles with independently checked halo.

    Boundary error is measured, not called an exact continuous field. Fixed
    keys and immutable accepted data ensure query order cannot alter values.
    """
    def __init__(self, direct, root, bounds, coefficient_bound=1., size=20.,
                 vector_budget=.005, difference_budget=.002, max_tile_s=15.):
        self.direct=direct; self.root=Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.bounds=np.asarray(bounds, float); self.coefficient_bound=float(coefficient_bound)
        self.size=float(size); self.vector_budget=vector_budget; self.difference_budget=difference_budget
        self.max_tile_s=max_tile_s; self.cache={}; self.records=[]; self.wait_s=0.
        # Geometry-only values do not depend on source/background particles.
        # Optimizers repeatedly request identical measured positions. Bound
        # both keys and values; never round coordinates or cache failed queries.
        self.query_cache=OrderedDict();self.query_cache_bytes=0
        self.query_cache_limit=32*1024*1024
        self.query_cache_hits=0;self.query_cache_misses=0
        self.ground=None
        if direct.spec.get('vertical_coordinate')=='agl':
            from .corridor_coordinates import coordinate_ground
            self.ground=coordinate_ground(direct.spec['dem_path'])
        self.key=semantic_tile_key(direct,bounds,coefficient_bound,size,vector_budget,difference_budget)

    def _build(self, index):
        start=perf_counter(); origin=np.asarray(index)*self.size
        folder=self.root/self.key/('_'.join(map(str, index))); folder.mkdir(parents=True, exist_ok=True)
        accepted=folder/'accepted.json'; path=folder/'values.npz'
        if accepted.exists():
            report=json.loads(accepted.read_text(encoding='utf-8'))
            if report['key'] != self.key or sha(path) != report['sha256']: raise ValueError('Derived tile changed')
            with np.load(path, allow_pickle=False) as data:
                axes=[data[k] for k in ('x', 'y', 'z')]; values=data['values']
            out=RegularGridInterpolator(tuple(axes), values, method='cubic', bounds_error=True,
                                        solver_args={'rtol':1e-11, 'atol':1e-12})
            self.records.append(dict(report, reused=True)); return out
        # Fixed public probes: random rotations plus corners, faces and center.
        from scipy.spatial.transform import Rotation
        rng=np.random.default_rng(71317)
        centers=origin+rng.uniform(0, self.size, (8,3))
        centers=np.vstack((centers, origin+self.size*np.array([[0,0,0],[1,0,1],[0,1,1],[1,1,0],[.5,.5,.5]])))
        offsets=np.concatenate((np.zeros((len(centers),1,3)), .5*Rotation.random(len(centers), random_state=rng).as_matrix()), axis=1)
        probes=(centers[:,None,:]+offsets).reshape(-1,3)
        # Rotate probes in WORLD coordinates, then transform to the common
        # coordinate reference; physical terrain geometry is never smoothed.
        world=self._world(centers)
        world=(world[:,None,:]+offsets).reshape(-1,3)
        probes=self._coordinates(world)
        exact=self.direct(world)
        trials=[]
        for count in (4,5,7):
            halo=min(2.,self.size/10.)
            axes=[np.linspace(v-halo, v+self.size+halo, count) for v in origin]
            x,y,z=np.meshgrid(*axes, indexing='ij'); points=np.c_[x.ravel(),y.ravel(),z.ravel()]
            values=self.direct(self._world(points)).reshape(count,count,count,3)
            out=RegularGridInterpolator(tuple(axes), values, method='cubic', bounds_error=True,
                                        solver_args={'rtol':1e-11,'atol':1e-12})
            error=errors(out(probes)*self.coefficient_bound, exact*self.coefficient_bound)
            elapsed=perf_counter()-start; trials.append(dict(nodes=count**3,error=error,elapsed_s=elapsed))
            if elapsed > self.max_tile_s:
                report=dict(status='cost_failed',key=self.key,index=list(index),trials=trials,wall_s=elapsed)
                (folder/'failure.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
                raise TimeoutError('Numerical tile cost budget exceeded: '+str(folder))
            if within(error,self.vector_budget,self.difference_budget):
                np.savez_compressed(path,x=axes[0],y=axes[1],z=axes[2],values=values)
                report=dict(status='passed',key=self.key,index=list(index),trials=trials,
                            sha256=sha(path),wall_s=perf_counter()-start,sampled_not_uniform_guarantee=True)
                accepted.write_text(json.dumps(report,indent=2),encoding='utf-8')
                self.records.append(report); return out
        report=dict(status='accuracy_failed',key=self.key,index=list(index),trials=trials)
        (folder/'failure.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
        raise ValueError('Tile interpolation did not meet vector/difference budgets')

    def _coordinates(self,points):
        p=np.asarray(points,float).copy()
        if self.ground is not None:p[:,2]-=self.ground(p[:,[1,0]])
        return p

    def _world(self,points):
        p=np.asarray(points,float).copy()
        if self.ground is not None:p[:,2]+=self.ground(p[:,[1,0]])
        return p

    def __call__(self, points):
        p=np.atleast_2d(np.asarray(points,float))
        if not np.isfinite(p).all() or np.any(p<self.bounds[:,0]) or np.any(p>self.bounds[:,1]):
            raise ValueError('Query outside accepted physical corridor; no extrapolation')
        p=self._coordinates(p)
        indices=np.floor(p/self.size).astype(int); output=np.empty((len(p),3))
        for row in np.unique(indices,axis=0):
            index=tuple(map(int,row)); mask=np.all(indices==row,axis=1)
            if index not in self.cache:
                begin=perf_counter()
                try:self.cache[index]=self._build(index)
                finally:self.wait_s+=perf_counter()-begin
            output[mask]=self.cache[index](p[mask])
        return output


@lru_cache(maxsize=16)
def _harmonic_level(level):
    powers=[(a,b,level-a-b) for a in range(level+1) for b in range(level-a+1)]
    lower=[(a,b,level-2-a-b) for a in range(max(0,level-1)) for b in range(level-1-a)]
    lap=np.zeros((len(lower),len(powers)))
    for j,power in enumerate(powers):
        for axis in range(3):
            if power[axis]>=2:
                reduced=list(power);reduced[axis]-=2
                lap[lower.index(tuple(reduced)),j]+=power[axis]*(power[axis]-1)
    return powers, null_space(lap) if len(lower) else np.eye(len(powers))


def harmonic_basis(points,degree=5):
    """Gradient of harmonic scalar polynomials; curl/divergence exactly zero.

    Outside the fixed magnetized prisms B=-grad potential. Local fit uses that
    physical constraint; it does not change the underlying prism model.
    """
    p=np.atleast_2d(points);columns=[]
    for level in range(1,degree+1):
        powers,transform=_harmonic_level(level)
        gradients=np.zeros((len(p),3,len(powers)))
        for j,power in enumerate(powers):
            for axis in range(3):
                if power[axis]:
                    reduced=np.asarray(power).copy();reduced[axis]-=1
                    gradients[:,axis,j]=power[axis]*np.prod(p**reduced,axis=1)
        columns.append(gradients@transform)
    return np.concatenate(columns,axis=-1)


@lru_cache(maxsize=4)
def harmonic_fit_workspace(degree):
    """Original deterministic nodes/operator, reused without changing lstsq."""
    unit=qmc.Sobol(3,scramble=True,seed=28317).random_base2(5)[:24]*2-1
    corners=np.array([[a,b,c] for a in (-1.,1.) for b in (-1.,1.) for c in (-1.,1.)])
    fitting=np.r_[unit,corners]
    matrix=harmonic_basis(fitting,degree).reshape(-1,degree*(degree+2))
    fitting.setflags(write=False);matrix.setflags(write=False)
    return fitting,matrix


class TileAccuracyError(ValueError):pass


class TileSurfaceError(ValueError):pass


class RefinedTileCostError(ValueError):
    """Accepted atomic responses exceeded the cumulative call-time guard.

    Distinct from accuracy, atomic-build cost, and physical-domain failures.
    A speculative forecast may censor this call, but a real observation or
    first-stage candidate evaluation must never silently ignore it.
    """


class AcceptedHarmonicTiles(AcceptedTiles):
    """Smaller world tiles, physically constrained local approximation.

    The independent accuracy and cost gates remain identical. Overlap blend
    gives a continuous query field; coefficient/acceptance files are immutable.
    """
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.ground=None  # harmonicity is in world coordinates, never warped AGL
        self.degree=7
        self.coefficient_count=self.degree*(self.degree+2)
        self.children={}
        self.preparation_mode=False
        self.key=hashlib.sha256((self.key+'world_harmonic_degree7_overlap_v1').encode()).hexdigest()
        self.halo=self.size/10.
        direct=self.direct;size=self.size
        vector_budget=self.vector_budget;difference_budget=self.difference_budget
        self.legacy_keys=[]
        # Only bridge the explicitly archived release09 implementation, with
        # its original acceptance scaling; never trust arbitrary legacy keys.
        if (direct.spec.get('role') in ('public','simulator') and
            self.coefficient_bound==direct.spec.get('chi_upper',1.)):
            primitive=json.dumps(direct.spec,sort_keys=True,ensure_ascii=False)
            published='2a8f3da2a5ac62dfee5577163c74622189d4792317e280010a9b07cf7b5a33b9'
            old=hashlib.sha256((primitive+published+str((size,vector_budget,difference_budget))).encode()).hexdigest()
            self.legacy_keys=[hashlib.sha256((old+'world_harmonic_degree7_overlap_v1').encode()).hexdigest()]
        if direct.spec.get('dem_path'):
            with np.load(direct.spec['dem_path'],allow_pickle=False) as dem:
                self.dem_x=dem['x_m'];self.dem_y=dem['y_m'];self.dem_h=dem['elevation_m']
            for value in (self.dem_x,self.dem_y,self.dem_h):value.setflags(write=False)

    def _build(self,index):
        start=perf_counter();origin=np.asarray(index)*self.size;center=origin+self.size/2
        scale=self.size/2+self.halo
        folder=self.root/self.key/('_'.join(map(str,index)));folder.mkdir(parents=True,exist_ok=True)
        path=folder/'coefficients.npz';accepted=folder/'accepted.json'
        expected_key=self.key
        if not accepted.exists():
            for key in self.legacy_keys:
                historical=self.root/key/('_'.join(map(str,index)))
                if (historical/'accepted.json').exists():
                    path=historical/'coefficients.npz';accepted=historical/'accepted.json'
                    expected_key=key;break
        if accepted.exists():
            report=json.loads(accepted.read_text(encoding='utf-8'))
            if (report['key']!=expected_key or report.get('status')!='passed' or
                report.get('degree')!=self.degree or report.get('index')!=list(index) or
                not within(report['error'],self.vector_budget,self.difference_budget) or
                sha(path)!=report['sha256']):raise ValueError('Derived harmonic tile changed')
            with np.load(path,allow_pickle=False) as f:coef=f['coefficients']
            if coef.shape!=(self.coefficient_count,) or not np.isfinite(coef).all():raise ValueError('Invalid harmonic coefficients')
            self.records.append(dict(report,reused=True,cache_identity=self.key,
                accepted_path=str(accepted),load_s=perf_counter()-start,legacy_bridge=expected_key!=self.key))
            return lambda p:np.einsum('nck,k->nc',harmonic_basis((p-center)/scale,self.degree),coef)
        # 32 deterministic fitting points, 96 vector equations for63 harmonic
        # coefficients. QR rank/conditioning and disjoint validation are kept.
        fitting,matrix=harmonic_fit_workspace(self.degree);q=center+scale*fitting
        # An exterior harmonic approximation is not valid within the host.
        x,y,h=self.dem_x,self.dem_y,self.dem_h
        ix=np.flatnonzero((x>=origin[0]-self.halo)&(x<=origin[0]+self.size+self.halo))
        iy=np.flatnonzero((y>=origin[1]-self.halo)&(y<=origin[1]+self.size+self.halo))
        if not len(ix) or not len(iy):raise ValueError('Unbounded exterior tile')
        top=float(h[max(0,iy[0]-1):iy[-1]+2,max(0,ix[0]-1):ix[-1]+2].max())
        if top>=origin[2]-self.halo:raise TileSurfaceError('Tile crosses physical host surface')
        fit_begin=perf_counter()
        coef,residual,rank,singular=np.linalg.lstsq(matrix,self.direct(q).ravel(),rcond=None)
        fit_s=perf_counter()-fit_begin
        if rank!=self.coefficient_count:raise ValueError('Harmonic tile fit rank deficient')
        def predict(p):return np.einsum('nck,k->nc',harmonic_basis((p-center)/scale,self.degree),coef)
        rng=np.random.default_rng(72517)
        centers=origin+np.r_[rng.uniform(0,self.size,(3,3)),[[0.,0.,0.],[self.size,self.size,self.size]]]
        from scipy.spatial.transform import Rotation
        off=np.concatenate((np.zeros((len(centers),1,3)),.5*Rotation.random(len(centers),random_state=rng).as_matrix()),axis=1)
        probes=(centers[:,None,:]+off).reshape(-1,3)
        validation_begin=perf_counter()
        error=errors(predict(probes)*self.coefficient_bound,self.direct(probes)*self.coefficient_bound)
        import numba
        report=dict(key=self.key,index=list(index),error=error,wall_s=perf_counter()-start,
            fitting_points=len(q),independent_probes=len(probes),rank=int(rank),
            degree=self.degree,fit_s=fit_s,validation_s=perf_counter()-validation_begin,
            numba_threads=numba.get_num_threads(),
            condition=float(singular[0]/singular[-1]),sampled_not_uniform_guarantee=True,
            physical_constraint='exterior curl-free divergence-free vector polynomial')
        if not within(error,self.vector_budget,self.difference_budget):
            report['status']='accuracy_failed'
        elif report['wall_s']>self.max_tile_s:report['status']='cost_failed'
        else:report['status']='passed'
        if report['status']!='passed':
            (folder/'failure.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
            if report['status']=='accuracy_failed':raise TileAccuracyError('Harmonic tile failed: '+str(folder))
            raise ValueError('Harmonic tile cost failed: '+str(folder))
        np.savez_compressed(path,coefficients=coef)
        report['sha256']=sha(path);accepted.write_text(json.dumps(report,indent=2),encoding='utf-8')
        self.records.append(report);return predict

    def __call__(self,points):
        from itertools import product
        p=np.atleast_2d(np.asarray(points,float))
        if not np.isfinite(p).all() or np.any(p<self.bounds[:,0]) or np.any(p>self.bounds[:,1]):
            raise ValueError('Query outside physical corridor')
        query_key=(p.shape,np.ascontiguousarray(p).tobytes())
        if query_key in self.query_cache:
            self.query_cache_hits+=1;self.query_cache.move_to_end(query_key)
            return self.query_cache[query_key]
        self.query_cache_misses+=1
        output=np.zeros((len(p),3));batches={}
        for j,point in enumerate(p):
            cell=np.floor(point/self.size).astype(int);fraction=point/self.size-cell
            choices=[]
            for axis in range(3):
                distance=min(fraction[axis],1-fraction[axis])*self.size
                if distance<self.halo:
                    neighbor=cell[axis]+(-1 if fraction[axis]<.5 else 1)
                    t=distance/self.halo;smooth=t*t*(3-2*t)
                    choices.append([(int(cell[axis]),.5+.5*smooth),(int(neighbor),.5-.5*smooth)])
                else:choices.append([(int(cell[axis]),1.)])
            for combination in product(*choices):
                index=tuple(v[0] for v in combination);weight=np.prod([v[1] for v in combination])
                batches.setdefault(index,[]).append((j,weight))
        for index,rows in batches.items():
                if index not in self.cache:
                    begin=perf_counter()
                    try:
                        try:self.cache[index]=self._build(index)
                        except (TileAccuracyError,TileSurfaceError) as exc:
                            if self.size<=2.:raise
                            child_size=self.size/2
                            child=self.children.get(child_size)
                            if child is None:
                                child=AcceptedHarmonicTiles(self.direct,self.root,self.bounds,
                                    coefficient_bound=self.coefficient_bound,size=child_size,
                                    vector_budget=self.vector_budget,difference_budget=self.difference_budget,
                                    max_tile_s=self.max_tile_s)
                                self.children[child_size]=child
                            child.preparation_mode=self.preparation_mode
                            # Fixed nested partition, no tolerance relaxation or
                            # query-driven fitted physics. Each child validates.
                            def refined(p,child=child,parent=self):
                                started=perf_counter();previous_wait=child.wait_s;previous_records=len(child.records)
                                try:value=child(p)
                                finally:
                                    parent.wait_s+=child.wait_s-previous_wait
                                    parent.records.extend(dict(r,refined_from_size_m=parent.size) for r in child.records[previous_records:])
                                if not parent.preparation_mode and perf_counter()-started>self.max_tile_s:
                                    raise RefinedTileCostError('Refined tile cost budget exceeded')
                                return value
                            self.cache[index]=refined
                            self.records.append(dict(index=list(index),status='refined',reason=str(exc),child_size_m=self.size/2))
                    finally:self.wait_s+=perf_counter()-begin
                ids=np.array([r[0] for r in rows]);weights=np.array([r[1] for r in rows])
                output[ids]+=weights[:,None]*self.cache[index](p[ids])
        output.setflags(write=False)
        size=len(query_key[1])+output.nbytes
        if size<=self.query_cache_limit:
            self.query_cache[query_key]=output;self.query_cache_bytes+=size
            while len(self.query_cache)>128 or self.query_cache_bytes>self.query_cache_limit:
                old_key,old_value=self.query_cache.popitem(last=False)
                self.query_cache_bytes-=len(old_key[1])+old_value.nbytes
        return output

    def prepare_public(self,points):
        """Offline bootstrap only: atomic builds still have the 15s gate.

        A refined call may prepare several accepted atomic blocks; its total
        cold preparation time is recorded, not claimed as online query time.
        Ordinary calls retain the original cumulative refined-call gate.
        """
        if self.direct.spec.get('role')!='public':raise ValueError('Public bootstrap only')
        def mode(provider,value):
            provider.preparation_mode=value
            for child in provider.children.values():mode(child,value)
        mode(self,True)
        try:return self(points)
        finally:mode(self,False)


class SimulatorPrismHost:
    """Simulator-only layered host. Never instantiate from a planner module."""
    def __init__(self,spec, *, numeric_backend='original_cpu'):
        if spec.get('role')!='simulator':raise ValueError('Simulator role required')
        if sha(spec['dem_path'])!=spec['dem_sha256']:raise ValueError('Simulator DEM changed')
        self.spec=dict(spec);self.boxes=[];self.numeric_backend=numeric_backend
        for layer in spec['layers']:
            boxes=column_boxes(spec['dem_path'],spec['half_extent_m'],spec['cell_m'],
                core=120.,initial=spec['cell_m'],growth=1.0723805294763609,
                top_depth=layer['top_depth_m'],bottom_depth=layer['bottom_depth_m'],
                refinements=spec.get('quadrature_refinements',0))
            self.boxes.append((boxes,layer['susceptibility_si']))
    def __call__(self,points):
        if self.numeric_backend=='original_cpu':return sum(unit_field(points,b,self.spec['earth'])*coefficient for b,coefficient in self.boxes)
        from .prism_backend import unit_field as selected_unit_field
        return sum(selected_unit_field(points,b,self.spec['earth'],self.numeric_backend)*coefficient for b,coefficient in self.boxes)


class SimulatorField:
    def __init__(self,spec,cache_root, *, numeric_backend='original_cpu', source_backend=None):
        self.spec=spec
        self.numeric_backend=numeric_backend;self.source_backend=source_backend or numeric_backend
        self.prepared_source={}
        host_spec=spec.get('host_cache_identity_spec',spec)
        if host_spec is not spec:
            # Same host operator, even though the source switch changes the
            # enclosing experiment specification. Never reuse different host
            # physics under a positive-case key.
            keys=('role','dem_path','dem_sha256','earth','half_extent_m','cell_m',
                  'bounds_m','layers','quadrature_refinements','main_gradient_nt_per_m')
            if any(host_spec.get(k)!=spec.get(k) for k in keys):
                raise ValueError('Simulator host cache identity has different physics')
        self.host=SimulatorPrismHost(host_spec,numeric_backend=numeric_backend)
        self.source_correction=[]
        if spec.get('source_correction_path'):
            path=spec['source_correction_path']
            if sha(path)!=spec['source_correction_sha256']:raise ValueError('Simulator source correction changed')
            with np.load(path,allow_pickle=False) as data:
                for i,c in enumerate(data['coefficients']):
                    self.source_correction.append((data[f'boxes_{i}'],float(c)))
        self.tiles=AcceptedHarmonicTiles(self.host,cache_root,spec['bounds_m'],size=8.)
        earth=spec['earth'];inc,dec=np.deg2rad([earth['inclination_deg'],earth['declination_deg']])
        self.direction=np.array([np.cos(inc)*np.sin(dec),np.cos(inc)*np.cos(dec),-np.sin(inc)])
        self.background_field_world_nt=earth['intensity_nt']*self.direction
        self.background_intensity_gradient_nt_per_m=np.asarray(spec['main_gradient_nt_per_m'])
    def source(self,points):
        # Implements: REQ-ABS-005. Only the simulator may know source presence.
        # Removing a body restores the host; do not retain displaced-host source
        # corrections as a spurious anomaly in the negative control.
        if self.spec.get('source_present',True) is False:
            if self.spec.get('source_correction_path'):
                raise ValueError('Absent source cannot retain displaced-host correction')
            return np.zeros((len(np.atleast_2d(points)),3))
        r=np.atleast_2d(points)-self.spec['source_center_m'];distance=np.linalg.norm(r,axis=1)
        if np.any(distance<=self.spec['source_radius_m']):raise ValueError('Outside-sphere model queried inside source')
        unit=r/distance[:,None];moment=np.asarray(self.spec['contrast_moment_am2'])
        field=100*(3*unit*(unit@moment)[:,None]-moment)/distance[:,None]**3
        if self.source_correction:
            if self.source_backend=='original_cpu':
                from .simulator_source import correction_field
                field+=correction_field(points,self.source_correction,self.spec['earth'])
            else:
                from .prism_backend import unit_field as selected_unit_field
                field+=sum((selected_unit_field(points,boxes,self.spec['earth'],self.source_backend)*chi
                    for boxes,chi in self.source_correction),np.zeros((len(np.atleast_2d(points)),3)))
        return field
    def prepare_samples(self,points):
        """Batch only the current simultaneous hardware probes, never future poses."""
        p=np.asarray(points,float);values=self.source(p)
        self.prepared_source={row.tobytes():value for row,value in zip(p,values)}
    def background_field_at(self,points):
        intensity=self.background_intensity_at(points)
        return intensity[...,None]*self.direction
    def background_intensity_at(self,points):
        p=np.asarray(points);return np.linalg.norm(self.background_field_world_nt)+p@self.background_intensity_gradient_nt_per_m
    def sample_world(self,position):
        from .models import FieldSample
        p=np.asarray(position,float);source=self.prepared_source.pop(p.tobytes(),None)
        field=self.tiles(p)[0]+(self.source(p)[0] if source is None else source)
        return FieldSample(p,field,float(field@self.direction),True)


def load_public_provider(spec_path,cache_root, *, numeric_backend='original_cpu'):
    spec=json.loads(Path(spec_path).read_text(encoding='utf-8'))
    if 'public_layer_edges_m' in spec:
        edges=np.asarray(spec['public_layer_edges_m'],float)
        if edges.shape!=(4,) or not np.isfinite(edges).all() or edges[0]!=0 or np.any(np.diff(edges)<=0):
            raise ValueError('Three ordered public layers required')
        base={k:v for k,v in spec.items() if k!='public_layer_edges_m'}
        if 'top_depth_m' in base or 'bottom_depth_m' in base:raise ValueError('Conflicting public layer specification')
        providers=[]
        for top,bottom in zip(edges[:-1],edges[1:]):
            layer=dict(base,top_depth_m=float(top),bottom_depth_m=float(bottom))
            direct=PublicPrismField(layer,numeric_backend=numeric_backend)
            providers.append(AcceptedHarmonicTiles(direct,cache_root,spec['bounds_m'],
                coefficient_bound=spec['chi_upper'],size=8.,vector_budget=.005/3,difference_budget=.002/3))
        class LayerResponse:
            basis_count=3
            metadata=dict(earth=spec['earth'],model='public_equal_depth_induced_layers_v1',
                public_layer_edges_m=edges.tolist(),dem_sha256=spec['dem_sha256'],
                sampled_not_uniform_guarantee=True)
            def __call__(self,positions):return np.stack([p(positions) for p in providers],axis=1)
            def prepare_public(self,positions):return np.stack([p.prepare_public(positions) for p in providers],axis=1)
            def diagnostics(self):return dict(wait_s=sum(p.wait_s for p in providers),
                tiles=[dict(r,basis=i) for i,p in enumerate(providers) for r in p.records],
                query_cache_hits=sum(p.query_cache_hits for p in providers),
                query_cache_misses=sum(p.query_cache_misses for p in providers),
                query_cache_bytes=sum(p.query_cache_bytes for p in providers),
                tile_count=sum(len(p.cache) for p in providers),
                cache_identity=[p.key for p in providers],public_layer_edges_m=edges.tolist())
        return LayerResponse()
    direct=PublicPrismField(spec,numeric_backend=numeric_backend)
    tiles=AcceptedHarmonicTiles(direct,cache_root,spec['bounds_m'],coefficient_bound=spec['chi_upper'],size=8.)
    class Response:
        basis_count=1
        metadata=direct.metadata
        def __call__(self,positions):return tiles(positions)[:,None,:]
        def prepare_public(self,positions):return tiles.prepare_public(positions)[:,None,:]
        def diagnostics(self):return dict(wait_s=tiles.wait_s,tiles=tiles.records,
            query_cache_hits=tiles.query_cache_hits,query_cache_misses=tiles.query_cache_misses,
            query_cache_bytes=tiles.query_cache_bytes,tile_count=len(tiles.cache),
            reused_tiles=sum(bool(r.get('reused')) for r in tiles.records),cache_identity=tiles.key)
    return Response()
