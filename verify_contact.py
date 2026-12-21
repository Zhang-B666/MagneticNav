"""Isolated contact test for Webots ElevationGrid and a bridge with two levels."""
from pathlib import Path
import json,os,sys,subprocess
import numpy as np
sys.path.insert(0,str(Path(__file__).parent))
import server as s

def test(dest):
    dest=Path(dest).resolve()
    world=dest/'worlds/check.wbt'
    control=dest/'controllers/check'
    world.parent.mkdir(parents=True,exist_ok=True)
    control.mkdir(parents=True,exist_ok=True)
    txt="""#VRML_SIM R2025a utf8
WorldInfo { basicTimeStep 8 coordinateSystem "ENU" }
Viewpoint { position 25 -30 60 }
Robot { supervisor TRUE controller "check" }
"""
    j,i=np.mgrid[-5:6,-5:6]
    scenes=dict(flat=i*0,sloped=.13*i+.16*j,peak=np.maximum(0,2-.35*(abs(i)+abs(j))),
        valley=np.maximum(0,2-.4*(abs(abs(i)-3)+abs(j))),edge=np.where(i>=4,2,0),
        bridge=i*0)
    truth=[]
    for k,(name,z) in enumerate(scenes.items()):
        x=14*k
        z=z+.05
        heights=" ".join(map(str,z.ravel()))
        txt+=f"""
DEF GRID{k} Solid {{
 translation {x-5} -5 0
 name "floor{k}"
 boundingObject ElevationGrid {{ xDimension 11 yDimension 11 xSpacing 1 ySpacing 1 height [ {heights} ] }}
}}
"""
        if name=='bridge':
            txt+=f'Solid {{ translation {x} 0 2.9 name "deck" boundingObject Box {{size 6 4 0.2}} }}\n'
        samples=[(-1.5,.5),(1.5,.5)] if name!='edge' else [(4.5,.5),(2.5,.5)]
        for idx,(ex,ny) in enumerate(samples):
            level=z[5:7,int(ex+5):int(ex+5)+2].mean()
            if name=='bridge' and idx:level=3.
            n=len(truth)
            truth.append([name,float(level),ex+x,ny])
            txt+=f"""DEF TEST{n} Solid {{
 name "test{n}"
 translation {ex+x} {ny} {level+.46}
 boundingObject Sphere {{ radius 0.06 }}
 physics Physics {{ density -1 mass 0.1 }}
}}
"""
    world.write_text(txt,encoding='utf8')
    (control/'runtime.ini').write_text('[python]\nCOMMAND = '+sys.executable+'\n',encoding='utf8')
    target=dest/'contacts.json'
    (control/'check.py').write_text(f"""import sys, json, os
os.environ["WEBOTS_HOME"]={str(s.DELIVERY/'runtime/webots')!r}
sys.path.insert(0,{str(s.DELIVERY/'runtime/webots/lib/controller/python')!r})
from controller import Supervisor
robot=Supervisor()
truth={truth!r}
items=[robot.getFromDef('TEST'+str(i)) for i in range(len(truth))]
found={{}}
for _ in range(130):
 if robot.step(8)<0:break
 for i,item in enumerate(items):
  if i in found:continue
  contacts=item.getContactPoints()
  if contacts:
   point=contacts[0].point
   found[i]=dict(fixture=truth[i][0],reference=truth[i][1],actual=list(point),error=point[2]-truth[i][1])
with open({str(target)!r},'w') as f:json.dump(found,f,indent=2)
robot.simulationQuit(0)
""",encoding="utf8")
    home=s.DELIVERY/'runtime/webots'
    exe=home/'msys64/mingw64/bin/webots.exe'
    subprocess.run([str(exe),'--batch','--mode=fast','--minimize','--no-rendering','--stdout','--stderr','--port=29845',str(world)],
         cwd=dest,env=dict(os.environ,WEBOTS_HOME=str(home)),timeout=80,check=True)
    data=json.loads(target.read_bytes())
    print('contacts',len(data),'of',len(truth))
    print('max error',max(abs(p["error"]) for p in data.values()))
    assert len(data)==len(truth) and all(abs(p["error"])<.03 for p in data.values())
if __name__=='__main__':test(sys.argv[1])
