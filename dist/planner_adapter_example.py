"""Executable interface example: user waypoint, not a research planner."""
import numpy as np
from guide_map.models import TrajectoryCommand

class PlannerAdapter:
    def __init__(self,config,terrain):
        self.config=config
        self.terrain=terrain
        self.context=None

    def reset(self,context):
        self.context=context

    def request_trajectory(self,planner_input):
        # Only the public terrain, flight bounds and observations are supplied.
        current=planner_input.current_state.position_world_m.copy()
        x0,x1,y0,y1,z0,z1=self.context.flight_bounds_m
        target=current.copy()
        target[0]=min(x1-2,max(x0+2,current[0]+20))
        target[2]=min(z1,max(current[2],self.terrain.height_at(target[0],target[1])+40))
        return TrajectoryCommand(np.asarray([current,target]),speed_mps=float(self.config.get('speed_mps',2)))
