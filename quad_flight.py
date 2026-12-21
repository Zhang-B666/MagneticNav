import json
import numpy as np
from flight_execution import StableWebotsFlight, FlightPathError
from airframe import SIGNS, GRAVITY


class QuadFlight(StableWebotsFlight):
    def __init__(self, config, terrain, bounds, output_dir):
        super().__init__(config, terrain, bounds, output_dir)
        self.model = config['_quad']
        self.settings = self.model['options']
        self.distributor = np.array(self.model['inverse'])
        self.inertia = np.array(self.model['inertia_kg_m2'])
        self.wind = np.array(self.settings['wind_mps'])
        self.saturation_count = 0
        physics = self.self_node.getField('physics').getSFNode()
        actual = physics.getField('mass').getSFFloat()
        center = physics.getField('centerOfMass').getMFVec3f(0)
        speeds = [motor.getMaxVelocity() for motor in self.motors]
        if (not np.isclose(actual,self.model['mass_kg']) or not np.allclose(center,self.model['center_m'])
                or not np.allclose(speeds,self.model['max_speed'])):
            raise RuntimeError('Webots 实际加载的质量、重心或电机上限不符')
        self.loaded = dict(mass_kg=actual,center_m=center,max_speed=speeds)
        (output_dir/'physics_manifest.json').write_text(json.dumps(dict(self.model,loaded=self.loaded),
            ensure_ascii=False,indent=2),encoding='utf-8')
        bottom = max(self.model['dimensions_m'][2]/2, .025-self.model['probe_m'][2],
                     .03-self.settings['payload_center_m'][2])
        self.launch_pad_height_m += bottom + .025 - .07
        self.emergency_clearance_m = max(self.emergency_clearance_m,bottom+.1)
        self.launching = True
        self.takeoff_guard = None
        self.trace = (output_dir/'quad_trace.csv').open('w',encoding='utf-8',buffering=1)
        self.trace.write('time_s,east,north,up,roll,pitch,yaw,vx,vy,vz,fl,fr,rl,rr\n')

    def reset(self):
        self.launching = True
        state = super().reset()
        self.launching = False
        return state

    def _motor_commands(self, state, target):
        if self.launching and self.takeoff_guard is not None:
            self.takeoff_guard(state,takeoff=True)
        position = state.position_world_m
        velocity = state.velocity_world_mps
        air = self.wind-velocity
        force = .5*1.225*self.settings['drag_area']*np.linalg.norm(air)*air
        roll,pitch,yaw = self._last_rpy
        if max(abs(roll),abs(pitch)) > 1.25:
            raise FlightPathError('拼装机姿态失稳，已终止')
        if self.velocity_control and not self.launching:
            tilt,yaw_error,specific=self.velocity_control.attitude(self,state,target,force/self.model['mass_kg'])
            error=np.array([tilt[0]-roll,tilt[1]-pitch,yaw_error])
            demand=self.model['mass_kg']*specific
        else:
            error,demand=self._legacy_demands(position,velocity,target)
        rates = np.asarray(self.gyro.getValues())
        angular = np.clip(error*[85,85,5]-rates*[16,16,4],[-10,-10,-2],[10,10,2])
        torque = self.inertia @ angular + np.cross(rates,self.inertia@rates)
        thrust = self.distributor @ np.r_[demand,torque]
        if self.launching or self._control_step_count%5==0:
            self.trace.write(','.join('%.7g'%value for value in [self.robot.getTime(),*position,*self._last_rpy,*velocity,*thrust])+'\n')
        limit = self.settings['max_thrust_n']
        if min(thrust)<0 or max(thrust)>limit:
            self.saturation_count += 1
        self.self_node.addForce((force*self.control_substeps).tolist(),False)
        return (SIGNS*np.sqrt(np.clip(thrust,0,limit)/self.model['thrust_coefficient'])).tolist()

    def _legacy_demands(self,position,velocity,target):
        delta = target-position
        distance = np.linalg.norm(delta[:2])
        desired = delta[:2]*min(1.2,self.command_speed_mps/max(distance,1e-6))
        acceleration = np.clip(1.65*(desired-velocity[:2]),-2.5,2.5)
        roll,pitch,yaw = self._last_rpy
        forward = np.array([np.cos(yaw),np.sin(yaw)])
        left = np.array([-forward[1],forward[0]])
        heading = yaw
        if distance > .75:
            heading = np.arctan2(delta[1],delta[0])
        elif getattr(self,'terminal_yaw_rad',None) is not None:
            heading = self.terminal_yaw_rad
        error = np.array([-acceleration@left/GRAVITY-roll, acceleration@forward/GRAVITY-pitch,
                          (heading-yaw+np.pi)%(2*np.pi)-np.pi])
        floor = target[2]
        if not self.launching:
            samples = np.linspace(position[:2],target[:2],9)
            heights = self._height(samples[:,::-1])
            floor = max(floor, np.nanmax(heights)+self.terrain_tracking_clearance_m)
        self.altitude_setpoint_m = float(floor)
        vertical = np.clip(2.6*(np.clip(1.3*(floor-position[2]),-2.5,3)-velocity[2]),-4,4)
        demand = self.model['mass_kg']*(GRAVITY+vertical)/(np.cos(roll)*np.cos(pitch))
        return error,demand

    def _target(self,state):
        if self.config.get('_hover_check'):
            return self.initial_position
        target=super()._target(state)
        if (self.current_waypoint_index<self.total_waypoints and not getattr(self,'_safe_hold',None)
                and self._survey_profile is None and self.velocity_control is None):
            target=self.trajectory[self.current_waypoint_index]
            self._control_target=target
        return target

    def step(self):
        state = super().step()
        if self.self_node.getContactPoints():
            self.flight_failed = True
            self.failure_reason = '拼装机碰撞体与场景发生接触'
        return state

    def execution_status(self):
        report = super().execution_status()
        report.update(mass_kg=self.loaded['mass_kg'], saturation_steps=self.saturation_count,
                      motor_rad_s=list(self.last_motor_commands), physics_digest=self.model['digest'])
        return report

    def close(self):
        self.trace.close()
        super().close()
