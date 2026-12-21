from pathlib import Path
import json,struct
P=Path(__file__).resolve().parent/'qa_fixtures';P.mkdir(exist_ok=True)
(P/'aircraft.json').write_text(json.dumps(dict(name='QA 参数机体',dimensions_m=[.6,.35,.16],rotor_span_m=1.2,color='#5b7872')),encoding='utf-8')
(P/'planner.json').write_text(json.dumps(dict(name='QA 契约检查适配器',protocol='PlannerAdapter/v1',class_name='PlannerAdapter')),encoding='utf-8')
(P/'adapter.py').write_text('class PlannerAdapter:\n    def __init__(self, config, terrain): pass\n    def reset(self, context): pass\n    def request_trajectory(self, planner_input):\n        raise NotImplementedError("QA declaration fixture only; not a research algorithm")\n',encoding='utf-8')
vertices=[(-.2,-.06,-.1),(.2,-.06,-.1),(.2,.06,-.1),(-.2,.06,-.1),(-.2,-.06,.1),(.2,-.06,.1),(.2,.06,.1),(-.2,.06,.1)]
indices=[0,2,1,0,3,2,4,5,6,4,6,7,0,1,5,0,5,4,2,3,7,2,7,6,0,4,7,0,7,3,1,2,6,1,6,5]
binary=struct.pack('<24f',*[n for v in vertices for n in v])+struct.pack('<36H',*indices)
model={'asset':{'version':'2.0'},'scene':0,'scenes':[{'nodes':[0]}],'nodes':[{'mesh':0}],'meshes':[{'primitives':[{'attributes':{'POSITION':0},'indices':1}]}],'buffers':[{'byteLength':len(binary)}],'bufferViews':[{'buffer':0,'byteOffset':0,'byteLength':96},{'buffer':0,'byteOffset':96,'byteLength':72}],'accessors':[{'bufferView':0,'componentType':5126,'count':8,'type':'VEC3','min':[-.2,-.06,-.1],'max':[.2,.06,.1]},{'bufferView':1,'componentType':5123,'count':36,'type':'SCALAR'}]}
j=json.dumps(model,separators=(',',':')).encode();j+=b' '*((-len(j))%4);binary+=b'\0'*((-len(binary))%4)
(P/'aircraft.glb').write_bytes(struct.pack('<III',0x46546c67,2,12+8+len(j)+8+len(binary))+struct.pack('<II',len(j),0x4e4f534a)+j+struct.pack('<II',len(binary),0x004e4942)+binary)
print('Fixtures prepared')
