"""Offline regression checks. Run with the workbench Python, no user runs written."""
import os, sys, re, tempfile
from pathlib import Path
from types import SimpleNamespace
import numpy as np
import yaml

def verify(root):
    os.environ["AEROMAG_WORKSPACE"]=str(root)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import server
    from fc_ipp_webots import FCIPPFlightPlanner
    from generate_webots_world import build_world
    from planner_bridge import observation, MeasuredLegacyPlanner
    from guide_map.models import MagneticSample
    from guide_map.planning import PlannerInput
    import ore_shapes
    from scipy.spatial.transform import Rotation

    # A concave notch must be host rock even when its bounding box is rotated.
    shape = dict(shape='polygon',outline_xy=[[-.4,-.4],[.4,-.4],[.4,0],[0,0],[0,.4],[-.4,.4]])
    outline = ore_shapes.geometry(shape,server.finite)['outline_xy']
    body = SimpleNamespace(center_enu_m=np.array([1.,8.,-4.]),dimensions_m=np.array([12.,8.,4.]),
                           euler_deg=np.array([17.,-6.,45.]))
    points = np.array([[2.,1.,0.],[-2.,1.,0.],[2.,-1.,0.],[2.,-1.,2.1],[0.,0.,2.]])
    world = Rotation.from_euler('xyz',body.euler_deg,degrees=True).apply(points) + body.center_enu_m
    assert ore_shapes._polygon_cells(world,body,outline).tolist()==[False,True,True,False,True]
    try:
        ore_shapes.geometry(dict(shape='polygon',outline_xy=[[-.5,-.5],[.5,.5],[.5,-.5],[-.5,.5]]),server.finite)
    except ValueError:
        pass
    else:
        raise AssertionError('crossing polygon accepted')
    print("PASS rotated concave ore, scale, axial limits and invalid outline")

    def sample(i, ts=0.0):
        return MagneticSample(ts,f"survey_{i}","frame",np.array([i,1,1.]),
            np.array([0.,0.,0.,1.]),np.array([11.,22.,33.]),np.array([1.,1.,1.]),2.,True)

    def feed(mode, rows):
        collector=FCIPPFlightPlanner.__new__(FCIPPFlightPlanner)
        collector.sampling=mode
        collector.sent_samples=0
        collector.next_by_sensor={}
        return collector.useful_samples(rows)
    rows=[sample(i,t) for t in (0.,.1,.5) for i in range(4)]
    accepted=feed("array",rows)
    assert len(accepted)==8
    assert [r[:6] for r in accepted]==[r[:6] for r in feed("array",rows[::-1])]
    assert [r[6] for r in accepted]==[0,1,2,3,8,9,10,11]
    assert [r[5] for r in feed("center",rows)]==["survey_0"]*2
    assert [r[5] for r in feed("legacy",rows)]==["survey_0"]*2
    assert "b_anomaly_enu_nt" not in observation(rows[0])
    plan=MeasuredLegacyPlanner(SimpleNamespace(request_trajectory=lambda x:x))
    safe=plan.request_trajectory(PlannerInput(None,rows,rows))
    assert all(s.b_anomaly_world_nt is None for s in (*safe.new_samples,*safe.history_view))
    assert rows[0].b_anomaly_world_nt[0]==11.
    print("PASS sampling, raw indices, probe order and both external contracts")

    x=np.linspace(-126,126,301)
    xx,yy=np.meshgrid(x,x)
    z=38*np.exp(-((xx-18)**2+(yy+14)**2)/1260)+6*np.sin(xx/10)*np.cos(yy/13)+12*np.cos((xx+yy)/52)
    path=root/"test.npz"
    np.savez(path,x_m=x,y_m=x,elevation_m=z,source_name="Synthetic ridge verification")
    key="asset_112233445566"
    server.write_json(root/"assets"/(key+".json"),dict(kind="terrain",provider="npz",path=str(path),grid_limit=257))
    draft=dict(terrain_asset=key,planner="fc_ipp_concurrent",fc_sampling="array",ore_bodies=[])
    config,geo,t=server.validate(draft)
    assert config["mapping"]["provider"]=="fc_ipp_online_gp"
    assert config["_web_sampling"]=="array"
    cfg_path=root/"scenario.yaml"
    cfg_path.write_text(yaml.safe_dump(config,allow_unicode=True),encoding="utf8")
    world=build_world(cfg_path,root/"scene.wbt").read_text(encoding="utf8")
    view=server.terrain_view(t,257)
    for name,mesh in [("GUIDE_DEM",view),("GUIDE_COLLISION_DEM",view["collision_grid"])]:
        section=world.split("DEF "+name+" ElevationGrid {")[1].split("}")[0]
        grid=np.fromstring(section.split("[")[1].split("]")[0],sep=" ").reshape(257,257)
        for axis in ("x","y"):
            step=float(re.search(axis+r"Spacing (\S+)",section)[1])
            assert abs(step-np.diff(mesh[axis])[0])<1e-6
        diff=np.max(np.abs(grid-np.array(mesh["z"])))
        assert diff<1e-6
        print("PASS",name,grid.size,"grid nodes, max height diff (m)",diff)
    assert np.allclose(np.asarray(view["collision_grid"]["z"])-np.asarray(view["z"]),.05,atol=1e-6)
    assert not (root/"effective_config.json").exists()
    assert server.run_details(root)["source"]=="scenario"
    server.write_json(root/"effective_config.json",{"planner":{"provider":"sgp_aipp"},"drone":{"tracking_speed_mps":7}})
    assert server.run_details(root)["speed"]==7
    print("PASS archival details use effective config in preference to request")

if __name__=="__main__":
    with tempfile.TemporaryDirectory(prefix="magnetic-review-") as temp:
        verify(Path(temp))

