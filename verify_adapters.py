"""Check adapters against synthetic inputs only. Does not execute downloaded code."""
import base64
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import os

sys.path.insert(0,str(Path(__file__).resolve().parent))
with tempfile.TemporaryDirectory(prefix='aeromag-contracts-') as temp:
    os.environ['AEROMAG_WORKSPACE']=temp
    import numpy as np
    import server as app
    import workbench_library as lib
    from planner_bridge import load_external

    def raw(text):
        return base64.b64encode(text.encode()).decode()
    def register(text,**changes):
        check=lib.source(app,dict(data=raw(text),name='fixture.py'))
        entry=check['entries'][0]
        return lib.register(app,dict(code=check['code'],entry=entry['name'],**changes))

    drone=dict(tracking_speed_mps=3,terrain_tracking_clearance_m=15)
    config=dict(planner={'speed_mps':3},drone=drone)
    terrain=SimpleNamespace(height_at=lambda x,y: 10)
    bounds=(-100,100,-100,100,-10,80)
    request=SimpleNamespace(current_state=SimpleNamespace(position_world_m=np.array([-20.,-10.,25.])),new_samples=[])
    def run(info):
        adapter=load_external(info,config,terrain)
        adapter.reset(SimpleNamespace(flight_bounds_m=bounds))
        trajectory=adapter.request_trajectory(request)
        adapter.close()
        print(type(adapter).__name__,trajectory)
        return trajectory
    f=register("def plan_path(start, samples):\n    return [[start[0]+10, start[1]]]")
    run(f)
    grid=register("""class Grid:
    def __init__(self,ox,oy,resolution,rr):
        assert len(ox)==len(oy)>0 and rr>0
    def planning(self,sx,sy,gx,gy):
        return [gx,0,sx],[gy,0,sy]
""",options={'goal_m':[10,20],'resolution_m':5})
    assert grid['grid_adapter']
    run(grid)
    for mode,data in [('ENU','x,y\n-10,-5\n20,10'),('AGL','10,3,5\n15,20,6'),('NED','3,10,-15\n20,15,-16')]:
        run(lib.path_asset(app,dict(name='fixture.csv',data=raw(data),output_frame=mode)))
    for code in ['def plan(x, unknown): return []','import module_not_installed_aeromag\ndef plan(request): return []']:
        try:register(code)
        except ValueError:pass
        else:raise AssertionError('unresolved import or argument accepted')
    Path(f['path']).write_bytes(b'raise RuntimeError()')
    try:run(f)
    except ValueError:pass
    else:raise AssertionError('hash mismatch accepted')
    print('PASS')

