"""Shared domain setup for the actual flight and the planner preview."""
from guide_map import engine as engine_module

class SurveyEngine(engine_module.SimulationEngine):
    def _ensure_safe_flight_altitude(self):
        drone=self.config['drone']
        requested=drone['initial_position_enu_m'][2]
        super()._ensure_safe_flight_altitude()
        if self.config.get('_webots_pair'):
            # Runtime starts at the fitted partition, at the common survey
            # level. Keep the algorithm inspector on that exact same plane.
            z=self.config['_webots_pair']['level_m']
            self.config['planner']['altitude_m']=drone['initial_position_enu_m'][2]=z
            lo,hi,step=self.config['field_volume']['z_range_m']
            self.config['field_volume']['z_range_m']=[min(lo,z-2),max(hi,z+2),step]
        elif self.config.get('_collision') and drone['backend']=='kinematic':
            # The engine's stock demo uses a fixed ten-metre offset. Our
            # prepared magnetic volume covers the configured flight clearance.
            z=max(requested,float(self.terrain.elevation_m.max())+drone['terrain_tracking_clearance_m'])
            self.config['planner']['altitude_m']=drone['initial_position_enu_m'][2]=z

    def _fit_domain_to_terrain(self):
        import numpy as np
        super()._fit_domain_to_terrain()
        planner=self.config['planner']
        # Rebuild the northings after the engine fits the survey margins.
        planner['y_lines_m']=np.linspace(*planner['y_limits_m'],self.config['_web_survey_lines']).tolist()
        if self.config.get('_fleet_count'):
            parts=np.array_split(planner['y_lines_m'],self.config['_fleet_count'])
            planner['y_lines_m']=parts[self.config.get('_fleet_index',0)].tolist()
            self.config['drone']['initial_position_enu_m'][:2]=[planner['x_limits_m'][0],planner['y_lines_m'][0]]

class TerrainRouteEngine(engine_module.SimulationEngine):
    def _ensure_safe_flight_altitude(self):
        # Stock fixed-altitude flights exclude valleys from the receiver grid.
        # External two-column routes follow the DEM. Extend the grid, not the route.
        import numpy as np
        aircraft=self.config['drone']
        requested_z=aircraft['initial_position_enu_m'][2]
        super()._ensure_safe_flight_altitude()
        start=aircraft['initial_position_enu_m']
        if aircraft['backend']=='kinematic':
            ground=self.terrain.height_at(*start[:2])
            if not np.isfinite(ground) or requested_z<ground+2:
                raise ValueError('起点净空不足，请核对导入地形和无人机起点')
            start[2]=requested_z
        height=aircraft['terrain_tracking_clearance_m']
        field=self.config['field_volume']
        lo,hi,step=field['z_range_m']
        low=min(lo,start[2]-2,float(np.nanmin(self.terrain.elevation_m))+height-2)
        high=max(hi,start[2]+step,float(np.nanmax(self.terrain.elevation_m))+height+step)
        if (high-low)/step>256:
            raise ValueError('高程跨度过大，请裁剪测区或调整净空')
        field['z_range_m']=[float(low),float(high),step]
        self.config['_web_route_domain']='terrain_following_v1'
