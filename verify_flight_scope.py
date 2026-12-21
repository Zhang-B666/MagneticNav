"""Controlled check of kinematic flight and the separate measurement model."""
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent))

class GradientField:
    """Synthetic vertical gradient solely for isolating lever arm effects."""
    def sample_world(self, p):
        return SimpleNamespace(valid=True,b_anomaly_world_nt=np.array([0.,0.,p[2]]))
    def background_field_at(self,p):
        return np.array([0.,0.,50000.])
    def background_intensity_at(self,p):
        return 50000.

with tempfile.TemporaryDirectory(prefix='airframe-check-') as root:
    os.environ['AEROMAG_WORKSPACE']=root
    import server as app
    import studio_config
    from guide_map.drone import create_drone_environment
    from guide_map.models import TrajectoryCommand
    from guide_map.sensor import VirtualMagnetometer
    from route_analysis import context

    def experiment(model,offset=-.42,sigma=0,hz=10):
        info=studio_config.expand_model(dict(model=model))
        info['assembly'].update(offset=[0,0,offset],sigma=sigma,hz=hz)
        cfg,terrain,_=context(app,dict(workbench=10,planner='fixed_lawnmower',
                     backend='kinematic',terrain_asset=app.OUTCROP_ID),False)
        studio_config.configure_instruments(cfg,dict(id=model,name=model,info=info,sha256=None),app.finite,app.vector)
        drone=create_drone_environment(cfg,terrain)
        mag=VirtualMagnetometer(GradientField(),cfg)
        initial=drone.reset()
        x,y,z=initial.position_world_m
        drone.set_trajectory(TrajectoryCommand(np.array([[x+4,y,z],[x+4,y+6,z+2]]),speed_mps=2.))
        track=[]
        readings=[]
        for _ in range(160):
            state=drone.step()
            track.append(np.r_[state.position_world_m,state.orientation_world_xyzw])
            if mag.due(state.timestamp_s):
                sample=mag.sample(state)
                readings.append(np.r_[sample.position_world_m,sample.tmi_total_nt])
        return np.array(track),np.array(readings)

    m350,base=experiment('M350')
    m400,control=experiment('M400')
    assert np.array_equal(m350,m400) and np.array_equal(base,control)
    assert np.all(m350[:,3:5]==0) and np.ptp(m350[:,5])>0
    other,lower=experiment('M350',offset=-1.5)
    assert np.array_equal(other,m350)
    assert np.allclose(base[:,2:]-lower[:,2:],1.08)
    _,noisy=experiment('M350',sigma=.27)
    assert not np.array_equal(noisy[:,3],base[:,3])
    _,slower=experiment('M350',hz=5)
    assert len(slower)<len(base)
    print('PASS: steps, max state difference, probe displacement, counts:',len(m350),
          np.max(np.abs(m350-m400)),round(base[0,2]-lower[0,2],2),len(base),len(slower))
