"""Run the paper's sparse mapper, anytime optimizer and hard gate on workbench data."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from time import monotonic
import json
import os
import sys
import traceback

sys.path.insert(0, os.environ.get("AEROMAG_FC_IPP_ROOT", "F:/SGP-too/sgp-tools"))
import numpy as np
from sgptools.terrain.anytime_continuous_sgp import ContinuousPlannerSpec
from sgptools.terrain.hierarchical_continuous_aipp import HierarchicalContinuousAIPP, HierarchicalPlannerSpec
from sgptools.terrain.online_sparse_mapper import SparseMapperSpec
from sgptools.terrain.platform import MagneticPreprocessor, MagneticPreprocessorConfig, MissionContext, ObservationBatch, PlanRequest
from sgptools.terrain.regional_sparse_map import RegionalSparseMap, RegionalSparseMapSpec
from sgptools.terrain.terrain_map import RasterTerrainMap
from sgptools.terrain.terrain_transform import TerrainAwareIPPTransform

PRINT_LOCK = Lock()


def emit(kind, **data):
    with PRINT_LOCK:
        print("FC_IPP " + json.dumps(dict(kind=kind, **data), allow_nan=False), flush=True)


def initial_path(transform, home, polygon):
    """Initialize from terrain and available room, including launches on either centreline."""
    start = np.asarray(home[:2], dtype=float)
    lo, hi = polygon.min(axis=0), polygon.max(axis=0)
    inset = np.minimum(2., .1 * (hi-lo))
    corners = np.clip(polygon, lo+inset, hi-inset)
    # Keep room for the optimizer and for slope-limited vertical motion.
    reach = .9 * transform.distance_budget * np.cos(transform.max_climb_angle)
    over_ground = home[2] - float(transform.terrain.height_numpy(*start))
    target = transform.clearance_min + 4.
    choices = []
    for corner in corners:
        delta = corner-start
        available = np.linalg.norm(delta)
        length = min(available, reach, max(40., .48*np.linalg.norm(hi-lo)))
        segments = min(5, int(length / transform.min_waypoint_separation))
        if segments < 2:
            continue
        xy = np.linspace(start, start + delta*(length/available), segments+1)
        q = np.column_stack((xy, np.full(len(xy), target)))
        # Webots ends spin-up with a finite altitude tolerance. The measured
        # position stays intact. An explicit climb command joins the first leg.
        q[0,2] = np.clip(over_ground, transform.clearance_min, transform.clearance_max)
        _, world = transform.flight_path(q, samples_per_segment=14)
        climb = np.maximum(np.diff(world[:,2]),0).sum() + max(0., world[0,2]-home[2])
        choices.append(((segments, length-climb), q))
    if not choices:
        raise ValueError("FC-IPP 从起点到测区内部不足两段 8 米测线，请扩大测区或调整起点")
    return max(choices, key=lambda entry: entry[0])[1]


class Solver:
    def __init__(self, data):
        dem = np.load(data["dem"])
        x, y, z = (dem[key] for key in ("x", "y", "z"))
        for axis in (x, y):
            if not np.allclose(np.diff(axis), np.diff(axis)[0]):
                raise ValueError("FC-IPP requires a uniform DEM grid")
        self.dem = RasterTerrainMap((x[0], x[-1], y[0], y[-1]), z[::-1])
        x0, x1, y0, y1, self.zmin, self.zmax = data["bounds"]
        x0, x1 = max(x0, x[0]), min(x1, x[-1])
        y0, y1 = max(y0, y[0]), min(y1, y[-1])
        self.polygon = np.array([[x0,y0],[x1,y0],[x1,y1],[x0,y1]])
        ix, iy, iz = data["position"]
        self.home = [ix,iy,iz]
        self.speed = data["speed"]
        clearance = data["clearance"]
        if not 2 <= clearance <= 76:
            raise ValueError("FC-IPP 目标净空需在 2–76 米之间")
        reference = clearance + 4.
        self.transform = TerrainAwareIPPTransform(
            self.dem, sensing_sampling_rate=3, terrain_samples_per_segment=18, distance_budget=460,
            clearance_min=clearance, clearance_max=80, clearance_reference=reference,
            max_climb_angle_deg=15, min_waypoint_separation=8, world_information_inputs=True,
        )
        seed = initial_path(self.transform, self.home, self.polygon)
        spec = SparseMapperSpec(kernel="multiscale", center_rule="farthest", linear_mean=False,
                                lengthscale_xy=24, lengthscale_z=10)
        self.mapping = RegionalSparseMap(self.polygon, RegionalSparseMapSpec(
            mapper=spec, noise_variance=.02, reference_z=reference, inducing_per_tile=20, global_inducing=28,
            max_active_tiles=6, persistence_directory=data["tiles"]),
            reference_surface=lambda xy: self.dem.height_numpy(xy[:,0],xy[:,1])+reference)
        self.preprocessor = MagneticPreprocessor(MagneticPreprocessorConfig(freeze_standardizer_after=12))
        self.hierarchy = HierarchicalContinuousAIPP(self.mapping,self.transform,HierarchicalPlannerSpec(
            worker_backend="process", local_planner=ContinuousPlannerSpec(validation_block_steps=5,
                adam_learning_rate=.08,minimum_safety_reserve_s=.01,trust_region_lengthscale_ratio=.28,
                far_future_trust_region_lengthscale_ratio=2.,posterior_information_floor_ratio=0.)))
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.last_plot = -10.
        self.axes = np.linspace(x0,x1,33),np.linspace(y0,y1,33)
        self.sensor_counts = Counter()
        self.audit_path = Path(data["tiles"]).parent / "map_inputs.jsonl"
        self.observe(data["samples"], 0., data["altitude"], draw=False)
        initial = self.request(0,seed,1,90)
        if not self.hierarchy.prepare(initial,180):
            raise RuntimeError("FC-IPP worker preflight timed out")
        report = self.hierarchy.validate_candidate(seed,initial)
        if not report.safe:
            raise ValueError(f"Initial FC-IPP trajectory failed hard validation: {report.violations}")
        self.seed = seed
        emit("ready", path=seed.tolist(), legs=self.legs(seed), world=self.transform.to_world(seed).tolist(),
            minimum_clearance=report.min_clearance_m)

    def request(self,num,path,fixed,budget):
        stop = monotonic()+budget
        mission = MissionContext(self.polygon, self.home, stop, stop, cruise_speed_mps=self.speed,
                                 max_vertical_speed_mps=3., min_turn_radius_m=3.)
        return PlanRequest(num,path,fixed,mission,self.mapping.snapshot(),incumbent_path_q=path)

    def legs(self,path):
        result=[]
        for i in range(len(path)-1):
            _,w=self.transform.flight_path(path[i:i+2],samples_per_segment=14)
            if not np.isfinite(w).all() or np.min(w[:,2])<self.zmin or np.max(w[:,2])>self.zmax:
                raise ValueError("FC-IPP path is outside the executable vertical domain")
            points = w[1::3].tolist()
            if i == 0 and w[0,2] > self.home[2] + 1e-6:
                points.insert(0,w[0].tolist())
            result.append(points)
        return result

    def observe(self,samples,now,altitude,draw=True,final=False):
        if samples:
            a=np.asarray([row[:5] for row in samples],dtype=float)
            batch=ObservationBatch(a[:,0],a[:,1:4],a[:,4])
            cleaned,standardized=self.preprocessor.process(batch)
            self.mapping.update(cleaned,standardized)
            with self.audit_path.open('a',encoding='utf-8') as audit:
                for row, accepted in zip(samples, cleaned.valid_mask):
                    sensor, index = row[5:]
                    if accepted:
                        self.sensor_counts[sensor] += 1
                    audit.write(json.dumps(dict(raw_index=index,sensor_id=sensor,timestamp_s=row[0],
                                               accepted=bool(accepted),version=self.mapping.version))+'\n')
        if final and not self.mapping.num_observations:
            emit("error",message="评分时没有有效观测")
            return
        if draw and self.mapping.num_observations and (final or now-self.last_plot>=2.):
            x,y=self.axes
            X,Y=np.meshgrid(x,y)
            obs=np.column_stack((X.ravel(),Y.ravel(),np.full(X.size,altitude)))
            pred=self.mapping.predict(obs,with_variance=False,mutate_cache=False)
            mean=self.preprocessor.standardizer.inverse_transform(pred).reshape(X.shape)
            emit("score" if final else "map",x=x.tolist(),y=y.tolist(),values=mean.tolist(),height=altitude,
                version=self.mapping.version,cutoff=self.mapping.observation_cutoff_time_s,
                observations=self.mapping.num_observations,sim_time=now,by_sensor=dict(self.sensor_counts))
            self.last_plot=now

    def plan(self,data):
        path=np.asarray(data["path"])
        request=self.request(data["request"],path,data["leg"]+2,data["budget"])
        emit("planning",request=data["request"],leg=data["leg"],version=request.model_snapshot.version,
             cutoff=request.model_snapshot.observation_cutoff_time_s)
        self.pool.submit(self.optimize,request,data["leg"])

    def optimize(self,request,leg):
        try:
            plan=self.hierarchy.replan(request).local_result
            unchanged=np.array_equal(plan.path_q[:request.fixed_count],request.current_path_q[:request.fixed_count])
            gate=self.hierarchy.validate_candidate(plan.path_q,request)
            usable=bool(plan.deadline_met and monotonic()<request.mission.hard_deadline_monotonic_s
                and unchanged and plan.model_version==request.model_snapshot.version and plan.safety.safe and gate.safe
                and np.isfinite(plan.objective) and np.isfinite(plan.initial_objective)
                and plan.objective<=plan.initial_objective+1e-9)
            delta=float(np.max(np.linalg.norm(plan.path_q[request.fixed_count:,:2]-
                         request.current_path_q[request.fixed_count:,:2],axis=1)))
            if usable and delta>0.025:
                try:
                    legs=self.legs(plan.path_q)
                except ValueError:
                    usable=False
            emit("result",request=request.request_id,leg=leg,accepted=bool(usable and delta>0.025),
                 path=plan.path_q.tolist(),world=self.transform.to_world(plan.path_q).tolist(),
                 legs=legs if usable and delta>0.025 else [],version=plan.model_version,
                 cutoff=request.model_snapshot.observation_cutoff_time_s,delta=delta,
                 gradient_steps=plan.gradient_steps,minimum_clearance=gate.min_clearance_m,
                 status=plan.stop_reason,violations=gate.violations)
        except Exception as exc:
            traceback.print_exc()
            emit("error",message=str(exc))

    def close(self):
        self.pool.shutdown(wait=True)
        self.hierarchy.close()
        self.mapping.close()


def main():
    solver=None
    try:
        for line in sys.stdin:
            message=json.loads(line)
            kind=message.pop("kind")
            if kind=="init": solver=Solver(message)
            elif kind=="map": solver.observe(**message)
            elif kind=="score": solver.observe(**message,final=True)
            elif kind=="plan": solver.plan(message)
            elif kind=="stop": break
    except Exception as exc:
        traceback.print_exc()
        emit("error",message=str(exc))
    finally:
        if solver: solver.close()


if __name__=="__main__":
    main()


