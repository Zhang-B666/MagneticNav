"""Evidence checks with isolated fixtures. No downloaded code or user data."""
import base64
import os
import sys
import tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent))

with tempfile.TemporaryDirectory(prefix='route-analysis-') as root:
    os.environ['AEROMAG_WORKSPACE']=root
    import server as app
    from workbench_library import source,register
    from route_analysis import analyze
    d=dict(terrain_asset=app.OUTCROP_ID,workbench=10,drone=app.BASE['drone'],backend='kinematic')
    def infer(code,**opts):
        report=source(app,dict(name='spiral_search.py',data=base64.b64encode(code.encode())))
        e=report['entries'][0]
        return analyze(app,dict(draft=d,code=report['code'],entry=e['name'],output_key=e.get('suggested_key',''),**opts))
    code="""def spiral_search(q):
    x,y,z=q['position_m']
    return {'route':{'xyz': [[x+i*4,y+i] for i in range(4)]}}
"""
    r=infer(code)
    assert r['kind']=='inferred' and r['uniform_step'] and r['inputs']['output_key']=='route.xyz',r
    assert r['points']==infer(code.replace('spiral_search','lawnmower'))['points']
    assert r['points']!=infer(code.replace('y+i','y+i*i'))['points']
    assert r['points'][-1][:2]==[-78,-87]
    assert infer("def plan():return [[-5,4],[-2,8]]",output_frame='NED')['points'][0][:2]==[4,-5]
    assert infer("class Route:\n    def plan(self,start):return [[start[0]+1,start[1]]]")['points'][0][0]==-89
    for code in ["def spiral_search(start):raise RuntimeError()", "def plan(request):return request['history']",
                 "def plan():\n    while True:pass", "def plan():return [[-5000,0]]",
                 "def plan():return open('missing.file').read()", "def plan(request):return request.get('history',[])"]:
        result=infer(code)
        assert result['kind']=='none' and result['reason'] and not result['points'],result
    contour="""import numpy as np
def calculate(bounds,options):
    a,b,c,d,*_=bounds
    rows=[]
    for i,y in enumerate(np.linspace(c+10,d-10,options.get('n',4))):
        line=[[a+10,y],[b-10,y]]
        if i%2:line.reverse()
        rows.extend(line)
    return np.array(rows)
"""
    for n in (3,6):
        result=infer(contour,options=dict(n=n))
        assert result.get('count')==n*2,result
        assert result['points'][1][0]==result['points'][2][0]
        r=analyze(app,dict(draft=dict(d,survey_lines=n),id='fixed_lawnmower'))
        assert r['count']==2*n and not r['outside']
    for ident in ['sgp_aipp','fc_ipp_concurrent']:
        assert not analyze(app,dict(draft=d,id=ident))['points']
    print('PASS analysis')
