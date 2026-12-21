"""Connect the FC-IPP planner to actual Webots ticks and magnetometer readings."""
from dataclasses import dataclass
from pathlib import Path
from threading import Thread
from time import monotonic, sleep
import json
import os
import queue
import subprocess

import numpy as np
from guide_map.models import EstimatedMapFrame, TrajectoryCommand


def solver_python():
    return Path(os.environ.get("AEROMAG_FC_IPP_PYTHON", "E:/SGP-too/.conda-env/python.exe"))


class FCIPPFlightPlanner:
    manages_mission_segments = True
    planning_pending = False
    max_observation_age_s = 8.

    def __init__(self, config, terrain):
        self.folder = Path(config["_web_run_dir"])
        self.log = self.folder / "fc_ipp_events.jsonl"
        self.speed = float(config["planner"]["speed_mps"])
        self.clearance = float(config["drone"]["terrain_tracking_clearance_m"])
        self.terrain = terrain
        self.process = None
        self.inbox = queue.Queue()
        self.display_map = None
        self.map_meta = {}
        self.status = "正在预热并行 FC-IPP"
        self.requests = 0
        self.publications = 0
        self.fallbacks = 0
        self.inflight = None
        self.candidate = None
        self.leg = -1
        self.completed_segments = 0
        self.mission_complete = False
        self.sampling = config.get('_web_sampling', 'legacy')
        self.next_by_sensor = {}
        self.last_feed = -10.
        self.last_request_time = -10.
        self.requested_this_leg = False
        self.sent_samples = 0
        self.last_wall_pacing = None
        self.pacing_sim = None
        self.phase = "初始化"
        self.clearance_m = None
        self.last_delta = None

    def reset(self, context):
        self.bounds = context.flight_bounds_m

    def record(self, event, now, **detail):
        data = dict(event=event, leg=self.leg+1, sim_time_s=float(now), wall_monotonic_s=monotonic(), **detail)
        with self.log.open("a", encoding="utf-8") as file:
            file.write(json.dumps(data, ensure_ascii=False,allow_nan=False)+"\n")

    def send(self, kind, **data):
        self.process.stdin.write(json.dumps(dict(kind=kind,**data),allow_nan=False)+"\n")
        self.process.stdin.flush()

    def read_stdout(self):
        for line in self.process.stdout:
            if line.startswith("FC_IPP "):
                self.inbox.put(json.loads(line[len("FC_IPP "):]))

    def useful_samples(self, samples):
        batch=[]
        # One cadence per sensor. Legacy runs deliberately share one time gate.
        indexed = list(enumerate(samples, start=self.sent_samples))
        if self.sampling == 'array':
            indexed.sort(key=lambda pair: (pair[1].timestamp_s, pair[1].sensor_id))
        for index, sample in indexed:
            sensor = sample.sensor_id
            if self.sampling == 'center' and sensor != 'survey_0':
                continue
            key = None if self.sampling == 'legacy' else sensor
            ts = float(sample.timestamp_s)
            if not sample.valid or not np.isfinite(ts) or ts < self.next_by_sensor.get(key, -1.):
                continue
            if not np.isfinite(sample.tmi_anomaly_nt) or not np.isfinite(sample.position_world_m).all():
                continue
            batch.append([ts, *map(float, sample.position_world_m), float(sample.tmi_anomaly_nt), sensor, index])
            self.next_by_sensor[key] = ts + .45
        return batch

    def start(self, inp):
        dem=self.folder/"fc_ipp_dem.npz"
        np.savez(dem,x=self.terrain.x_m,y=self.terrain.y_m,z=self.terrain.elevation_m)
        python=solver_python()
        if not python.is_file():
            raise RuntimeError(f"找不到并行 FC-IPP Python：{python}")
        with (self.folder/"fc_ipp_solver.log").open("w",encoding="utf-8") as log:
            self.process=subprocess.Popen([str(python),"-u",str(Path(__file__).with_name("fc_ipp_solver.py"))],
                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=log,text=True,encoding="utf-8",
                errors="replace",env={**os.environ,"TF_CPP_MIN_LOG_LEVEL":"3","PYTHONIOENCODING":"utf-8"},
                creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        Thread(target=self.read_stdout,daemon=True).start()
        samples=self.useful_samples(inp.history_view)
        self.sent_samples=len(inp.history_view)
        self.send("init",dem=str(dem),bounds=self.bounds,position=inp.current_state.position_world_m.tolist(),
                  speed=self.speed,clearance=self.clearance,tiles=str(self.folder/"fc_ipp_tiles"),samples=samples,
                  altitude=float(inp.current_state.position_world_m[2]))
        deadline=monotonic()+360.
        while monotonic()<deadline:
            try:
                ready=self.inbox.get(timeout=1)
            except queue.Empty:
                if self.process.poll() is not None: break
                continue
            if ready["kind"]=="error":
                raise RuntimeError(ready["message"])
            if ready["kind"]=="ready":
                self.path=ready["path"]
                self.world=ready["world"]
                self.legs=ready["legs"]
                self.clearance_m=ready["minimum_clearance"]
                return
        raise RuntimeError("FC-IPP 优化器预热未完成，请查看 fc_ipp_solver.log")

    def pace(self, engine):
        # Match the scheduler's wall clock to Webots flight time for this mode only.
        now=engine.simulation_time_s
        if self.last_wall_pacing is None or (self.pacing_sim is not None and now<self.pacing_sim):
            self.last_wall_pacing=monotonic()-now
        want=self.last_wall_pacing+now
        delay=want-monotonic()
        if delay>0: sleep(min(delay,.03))
        if delay<-.8: self.last_wall_pacing=monotonic()-now
        self.pacing_sim=now

    def resume_clock(self):
        self.last_wall_pacing=None

    def tick(self, engine):
        now=engine.simulation_time_s
        while True:
            try: msg=self.inbox.get_nowait()
            except queue.Empty: break
            kind=msg["kind"]
            if kind=="error":
                raise RuntimeError(f"FC-IPP 计算失败：{msg['message']}")
            if kind=="map":
                self.display_map=msg
                self.map_meta=dict(version=msg["version"],observations=msg["observations"],cutoff=msg["cutoff"],
                                   by_sensor=msg["by_sensor"],sampling=self.sampling)
                self.record("MAP_UPDATE",now,**self.map_meta)
            if kind=="planning" and msg["leg"]==self.leg:
                self.record("PLAN_SNAPSHOT",now,request=msg["request"],version=msg["version"],cutoff=msg["cutoff"])
            if kind=="result":
                if self.inflight==msg["request"]:
                    self.inflight=None
                if msg["leg"]!=self.leg:
                    continue
                valid=msg["accepted"] and not engine.drone.is_complete() and now-msg["cutoff"]<=self.max_observation_age_s
                self.record("PLAN_RESULT",now,request=msg["request"],accepted=bool(valid),cutoff=msg["cutoff"],
                             map_version=msg["version"],changed_xy_m=msg["delta"],gradient_steps=msg["gradient_steps"],
                             minimum_clearance=msg["minimum_clearance"],reason=msg["status"],violations=msg["violations"])
                if valid:
                    self.candidate=msg
                    self.phase="候选已验证，等待航段交接"
                elif self.candidate is None:
                    self.phase="继续飞行并保留已验证路线"
        if now-self.last_feed>=.85:
            samples=self.useful_samples(engine.samples[self.sent_samples:])
            self.sent_samples=len(engine.samples)
            self.send("map",samples=samples,now=now,altitude=float(engine.map_altitude_m))
            self.last_feed=now
        if self.mission_complete or self.leg<0 or self.leg+2>=len(self.path):
            return
        dest=np.asarray(self.legs[self.leg][-1])
        pos=engine.drone_state.position_world_m
        distance=float(np.linalg.norm(dest[:2]-pos[:2]))
        progress=np.linalg.norm(pos[:2]-np.asarray(self.world[self.leg][:2]))
        # Near a handoff, use the remaining commanded path and measured closing
        # speed. The Webots controller can fly well below its configured cap.
        remaining=engine.drone._remaining_path_distance(engine.drone_state)
        speed=float(np.linalg.norm(engine.drone_state.velocity_world_mps))
        eta=remaining/max(.8,min(self.speed,speed))+.8
        if self.candidate is not None and now-self.candidate["cutoff"]>self.max_observation_age_s:
            self.candidate=None
            self.phase="继续飞行，等待更新候选"
        early=not self.requested_this_leg and 3.5<=distance/self.speed<=9.
        refresh=distance<=9. and 1.5<=eta<=7.2 and (
            self.candidate is None or now-self.candidate["cutoff"]+eta>self.max_observation_age_s)
        if (self.inflight is None and self.display_map is not None and
            not engine.drone.is_complete() and progress>3. and (early or refresh)
            and now-self.last_request_time>2.4):
            self.requests+=1
            self.inflight=self.requests
            self.last_request_time=now
            self.requested_this_leg=True
            self.phase="飞行中并行优化后续航段"
            budget=4.8 if early else min(3.4,max(1.7,eta-.9))
            self.record("PLAN_START",now,request=self.requests,eta_s=eta,budget_s=budget,
                        position=pos.tolist(),active_target=dest.tolist())
            self.send("plan",request=self.requests,leg=self.leg,path=self.path,budget=budget)

    def request_trajectory(self, inp):
        now=float(inp.current_state.timestamp_s)
        if self.leg<0:
            self.start(inp)
        else:
            self.record("LEG_END",now,position=inp.current_state.position_world_m.tolist())
            self.completed_segments+=1
            if self.leg+2<len(self.path):
                cand=self.candidate
                if cand and now-cand["cutoff"]<=self.max_observation_age_s:
                    fixed=self.leg+2
                    assert cand["path"][:fixed]==self.path[:fixed]
                    self.path,self.legs,self.world=cand["path"],cand["legs"],cand["world"]
                    self.publications+=1
                    self.clearance_m=cand["minimum_clearance"]
                    self.last_delta=cand["delta"]
                    self.record("PUBLISH",now,request=cand["request"],map_version=cand["version"],
                                observation_age_s=now-cand["cutoff"],changed_xy_m=cand["delta"],
                                minimum_clearance=self.clearance_m)
                    self.phase="已切换到通过验证的新航线"
                else:
                    self.fallbacks+=1
                    self.record("FALLBACK",now,reason="stale" if cand else "no_validated_candidate")
                    self.phase="沿已验证路线继续飞行"
        self.candidate=None
        self.requested_this_leg=False
        self.leg+=1
        if self.leg==len(self.legs):
            self.mission_complete=True
            self.phase="任务完成，已保存记录"
            self.record("COMPLETE",now,publications=self.publications,fallbacks=self.fallbacks)
            return TrajectoryCommand(np.empty((0,3)))
        self.record("LEG_START",now,position=inp.current_state.position_world_m.tolist(),
                    committed_waypoints=self.legs[self.leg])
        if self.leg==0: self.phase="起飞并执行已锁定航段"
        return TrajectoryCommand(np.array(self.legs[self.leg]),speed_mps=self.speed,action_id=f"fc-ipp-{self.leg+1}")

    def score_after_flight(self, engine):
        """FIFO barrier after the last command. Never replace the online planner's map."""
        if self.process is None or self.process.poll() is not None:
            raise RuntimeError("评分前求解器已退出")
        now=float(engine.simulation_time_s)
        batch=self.useful_samples(engine.samples[self.sent_samples:])
        self.sent_samples=len(engine.samples)
        self.send("score",samples=batch,now=now,altitude=float(engine.map_altitude_m))
        deadline=monotonic()+60.
        while monotonic()<deadline:
            try: msg=self.inbox.get(timeout=.5)
            except queue.Empty:
                if self.process.poll() is not None: raise RuntimeError("评分时求解器退出")
                continue
            if msg["kind"]=="error": raise RuntimeError(msg["message"])
            if msg["kind"]!="score": continue
            meta={k:msg[k] for k in ("version","cutoff","observations","by_sensor")}
            meta.update(sampling=self.sampling,postflight=True)
            self.record("POSTFLIGHT_SCORE",now,residual_samples=len(batch),**meta)
            return dict(x=msg["x"],y=msg["y"],values=msg["values"],height=msg["height"],
                        metadata=meta,source="postflight_gp")
        raise TimeoutError("等待飞行后评分超时")

    def status_data(self):
        return dict(phase=self.phase,leg=min(self.leg+1,len(self.legs)),total_legs=len(self.legs),
                    publications=self.publications,fallbacks=self.fallbacks,planning=self.inflight is not None,
                    active_leg=[self.world[min(self.leg,len(self.legs)-1)],*self.legs[min(self.leg,len(self.legs)-1)]],
                    future=self.world[self.leg+1:],candidate=self.candidate["world"][self.leg+1:] if self.candidate else [],
                    min_clearance_m=self.clearance_m,changed_xy_m=self.last_delta,**self.map_meta)

    def close(self):
        if self.process is not None:
            try:
                self.send("stop")
                self.process.stdin.close()
                self.process.wait(timeout=12)
            except (BrokenPipeError,subprocess.TimeoutExpired):
                self.process.terminate()
                self.process.wait(timeout=5)


@dataclass
class FCIPPMapView:
    planner: object

    def reset(self):
        pass

    def update(self, samples):
        # The bridge samples the live magnetometer stream from the causal log.
        pass

    def snapshot(self, altitude_m, simulation_time_s):
        planner=self.planner()
        data=planner.display_map
        if data is None:
            axis=np.zeros(1)
            empty=np.zeros((1,1))
            return EstimatedMapFrame(axis,axis,altitude_m,"tmi",empty,None,empty.astype(bool),
                                     simulation_time_s,"fc_ipp_online_gp",{})
        x,y,m=(np.asarray(data[key]) for key in ("x","y","values"))
        return EstimatedMapFrame(x,y,data["height"],"tmi",m,None,np.isfinite(m),
                                 data["sim_time"],"fc_ipp_online_gp",planner.map_meta)

