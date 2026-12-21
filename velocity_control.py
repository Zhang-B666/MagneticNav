"""Coupled ENU velocity, attitude and thrust feedback for the R20 Webots profile.

This module sets motor commands only. Position, attitude and velocity continue
to be measured by Webots. The R19 controller and the physical worlds are intact.
"""
import math
import numpy as np

from airframe import GRAVITY, SIGNS


def bounded(vector, length):
    norm = math.hypot(*vector)
    return vector if norm <= length else vector * (length / norm)


def wrap(angle):
    return (angle + math.pi) % (2*math.pi) - math.pi


class VelocityController:
    def __init__(self, drone):
        self.quad = bool(drone.config.get('_quad'))
        self.dt = drone.control_timestep_s
        self.hold = None
        self.tilt = np.zeros(2)
        self.trim = np.zeros(3)
        # R19 world defaultDamping.linear=0.5 (fraction lost in one second).
        # The modular quad explicitly disables it and applies wind drag instead.
        self.decay = 0. if self.quad else math.log(2.)
        self.heading = None
        self.saturation_steps = 0
        self.tilt_limit = math.radians(27.)
        self.peak_tilt = 0.
        self.setpoint = np.zeros(3)

    def _velocity(self, drone, state, target):
        pos = state.position_world_m
        delta = target-pos
        distance = math.hypot(*delta[:2])
        survey = drone._survey_profile is not None
        index = min(drone.current_waypoint_index, drone.total_waypoints-1)
        braking = bool(getattr(drone, '_safe_hold', None)) or drone._climb_hold
        if braking:
            if self.hold is None:
                self.hold = pos[:2].copy()
            desired = bounded(self.hold-pos[:2], 1.)
        else:
            self.hold = None
            if drone.total_waypoints:
                remaining = math.hypot(*(drone.trajectory[index,:2]-pos[:2]))
                if not survey and not drone.brake_at_waypoint and index < drone.total_waypoints-1:
                    remaining += drone._until_corner[index]
            else:
                remaining = distance
            # Brake at each fixed-line reversal. In a dense generic route
            # the point is a moving look-ahead, so only brake at its end.
            speed = min(drone.command_speed_mps, math.sqrt(2.*1.35*remaining), 1.15*remaining)
            desired = delta[:2]*(speed/max(distance,1.e-6))
        floor = float(target[2])
        if drone.total_waypoints and not braking:
            xy = np.linspace(pos[:2],target[:2],9)
            ground = drone._height(xy[:,::-1])
            if np.isfinite(ground).any():
                floor = max(floor, float(np.nanmax(ground))+drone.terrain_tracking_clearance_m)
        drone.altitude_setpoint_m = floor
        self.setpoint[:2] = desired
        self.setpoint[2] = np.clip(1.3*(floor-pos[2]),-2.,2.5)
        if self.heading is None:
            self.heading = float(drone._last_rpy[2])
        if not braking and distance>1.:
            self.heading = math.atan2(delta[1],delta[0])
        if (not braking and index==drone.total_waypoints-1 and distance<=1.
                and getattr(drone,'terminal_yaw_rad',None) is not None):
            self.heading = drone.terminal_yaw_rad
        if not self.quad:
            # Let the Mavic finish turning before demanding full forward
            # acceleration. Its roll actuator has little lateral authority.
            diff = abs(wrap(self.heading-drone._last_rpy[2]))
            self.setpoint[:2] *= max(0.,math.cos(diff))**5

    def attitude(self, drone, state, target, drag_mps2=None):
        self._velocity(drone,state,target)
        velocity = state.velocity_world_mps
        error = self.setpoint-velocity
        # Keep trim bounded even when thrust saturates during spool-up.
        self.trim = np.clip(self.trim+.28*self.dt*error,-.35,.35)
        a = np.array([1.65,1.65,2.6])*error + self.decay*velocity + self.trim
        if drag_mps2 is not None:
            a -= drag_mps2
        a[2] = np.clip(a[2],-3.5,4.) + GRAVITY
        a[:2] = bounded(a[:2],a[2]*math.tan(self.tilt_limit))
        roll,pitch,yaw = drone._last_rpy
        c,s = math.cos(yaw),math.sin(yaw)
        forward = c*a[0]+s*a[1]
        left = -s*a[0]+c*a[1]
        requested = np.array([math.atan2(-left,math.hypot(a[2],forward)),math.atan2(forward,a[2])])
        if self.quad:
            self.tilt += bounded(requested-self.tilt,self.dt*1.1)
        else:
            requested[0] = np.clip(requested[0],-.052,.052)
            self.tilt += np.clip(requested-self.tilt, -self.dt*np.array([.18,.6]), self.dt*np.array([.18,.6]))
        up = math.cos(roll)*math.cos(pitch)
        self.peak_tilt = max(self.peak_tilt,math.acos(np.clip(up,-1.,1.)))
        return self.tilt,wrap(self.heading-yaw),a[2]/max(.55,up)

    def mavic(self, drone, state, target):
        tilt,yaw_error,specific = self.attitude(drone,state,target)
        roll,pitch,_ = drone._last_rpy
        p,q,_ = state.angular_velocity_world_rps
        roll_input = np.clip(30.*(roll-tilt[0])+p,-2.,2.)
        pitch_input = np.clip(14.*(pitch-tilt[1])+1.2*q,-5.,5.)
        yaw_input = drone.MAX_YAW_DISTURBANCE*np.clip(yaw_error/(math.pi/2.),-1.,1.)
        # The underlying propeller model generates thrust proportional to
        # angular velocity squared. Use the original level-hover trim.
        hover = drone.hover_motor_velocity + drone.K_VERTICAL_P*drone.K_VERTICAL_OFFSET**3
        thrust = hover*math.sqrt(specific/GRAVITY)
        commands = thrust+np.array([pitch_input-roll_input-yaw_input, pitch_input+roll_input+yaw_input,
                                    -pitch_input-roll_input+yaw_input,-pitch_input+roll_input-yaw_input])
        if min(commands)<0. or max(commands)>576.:
            self.saturation_steps += 1
        return (SIGNS*np.clip(commands,0.,576.)).tolist()

    def telemetry(self):
        return dict(control_version='velocity_v2',velocity_reference_mps=self.setpoint.tolist(),
                    max_tilt_deg=math.degrees(self.peak_tilt),saturation_steps=self.saturation_steps)
