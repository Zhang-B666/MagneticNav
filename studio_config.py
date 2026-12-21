"""Validate local assembly snapshots and translate them into solver inputs."""
import copy
import json
import re
from pathlib import Path

CATALOG=json.loads((Path(__file__).parent/'dist/mission/parts.json').read_bytes())

def label(s):
    if not isinstance(s,str) or not s.strip() or len(s)>80 or not s.isprintable():
        raise ValueError('请提供 1–80 字的名称')
    return s.strip()

def assembly(obj,finite,vector):
    if not isinstance(obj,dict):raise ValueError('请导入工作台机型配置 JSON')
    def part(group,key):
        value=obj.get(key)
        if not isinstance(value,str) or value not in CATALOG[group]:raise ValueError('未知部件 · '+key)
        return CATALOG[group][value]
    frame=part('frames','frame')
    prop=part('props','prop')
    mag=part('instruments','instrument')
    if frame['type']!=prop['type']:raise ValueError('机翼与机架类别不一致')
    mount=obj.get('mount','belly')
    if mount not in ('belly','boom','sling','custom'):raise ValueError('无效的挂载方式')
    settings=dict(frame=obj['frame'],prop=obj['prop'],instrument=obj['instrument'],mount=mount,
        frame_name=label(obj.get('frame_name',frame['name'])),prop_name=label(obj.get('prop_name',prop['name'])),
        instrument_name=label(obj.get('instrument_name',mag['name'])),battery=label(obj.get('battery',frame['battery'])),
        offset=vector(obj.get('offset',[0,0,0]),'探头偏移',-10,10),
        spacing=finite(obj.get('spacing',.5),'阵列间距',.01,5),
        size=finite(obj.get('size',prop['size']),'桨径或翼展',.03,30),
        hz=finite(obj.get('hz',mag['rate']),'仿真采样率',.1,20),
        sigma=finite(obj.get('sigma',.1),'模拟白噪声标准差',0,10000))
    for k in ('body_kg','payload_kg','extra_kg'):
        value=obj.get(k)
        settings[k]=None if value is None else finite(value,'部件质量',0,10000)
    return settings

def configure_instruments(cfg,meta,finite,vector):
    spec=meta.get('info',{}).get('assembly')
    if not spec:return
    a=assembly(spec,finite,vector)
    x,y,z=a['offset']
    offsets=[[x,y,z]]
    if CATALOG['instruments'][a['instrument']]['layout']=='array':
        s=a['spacing']
        offsets.extend([[x+s,y,z],[x,y+s,z],[x,y,z+s]])
    sensors=[]
    for i,pos in enumerate(offsets):
        item=copy.deepcopy(cfg['magnetometers'][i])
        item.update(sampling_hz=a['hz'],lever_arm_body_m=pos,
                    white_noise_std_nt=a['sigma'],error_enabled=a['sigma']>0,noise_enabled=a['sigma']>0)
        sensors.append(item)
    cfg['magnetometers']=sensors
    cfg['magnetometer']=copy.deepcopy(sensors[0])
    cfg['_web_airframe']=dict(id=meta['id'],name=meta['name'],info=meta['info'],sha256=meta['sha256'],physics='original')

def update_layers(geo,cfg,rows,finite,vector):
    if not isinstance(rows,list) or not 1<=len(rows)<=12:raise ValueError('需要 1 至 12 层围岩')
    layers=[]
    top=0.
    for i,item in enumerate(rows):
        if not isinstance(item,dict):raise ValueError('岩层格式错误')
        default=geo['layers'][min(i,2)]
        bottom=finite(item.get('bottom_depth_m',default['bottom_depth_m']),'岩层底深',.1,2000)
        if bottom-top<.099999:raise ValueError(f'第 {i+1} 层底深须比顶深大至少 0.1 米')
        color=item.get('color',default['color'])
        if not isinstance(color,str) or not re.fullmatch('#[0-9a-fA-F]{6}',color):raise ValueError('岩层颜色错误')
        layers.append(dict(id=f'layer_{i+1:02}',name=label(item.get('name',default['name'])),
            top_depth_m=top,bottom_depth_m=bottom,color=color,
            susceptibility_si=finite(item['susceptibility_si'],'围岩磁化率',0,10),
            remanent_magnetization_enu_am=vector(item.get('remanent_magnetization_enu_am',[0,0,0]),'围岩剩磁')))
        top=bottom
    if top<1:raise ValueError('水平基底的最小深度为 1 米')
    geo['layers']=layers
    geo['model'].update(name=f'自定义围岩 · {len(layers)} 层',base_depth_m=top,base_mode='flat',
        provenance='Workbench layer editor, synthetic properties',measured_properties=False)
    cfg['geology'].update(enabled=True,base_depth_m=top,base_mode='flat')


def expand_model(info):
    """Accept a short model identifier as well as full exported JSON."""
    if not isinstance(info,dict) or 'model' not in info or 'assembly' in info:return info
    model=re.sub(r'[\s_-]','',''+str(info['model'])).lower()
    aliases={'m350':'m350','m350rtk':'m350','djim350rtk':'m350','djim350':'m350','大疆m350':'m350',
             'm400':'m400','djim400':'m400','大疆m400':'m400','s500':'s500','s500v2':'s500'}
    for key,frame in CATALOG['frames'].items():
        aliases[re.sub(r'[\s_-]','',frame['name']).lower()]=key
    if model not in aliases:raise ValueError('未找到整机预设，请使用完整的工作台机型配置')
    key=aliases[model]
    frame=CATALOG['frames'][key]
    return dict(dict(name=frame['name'],dimensions_m=frame['dims'],rotor_span_m=frame['span'],color=frame['color'],
        assembly=dict(frame=key,prop=frame['prop'],instrument='gem',body_kg=frame.get('kg'),payload_kg=.89,extra_kg=0,
                      mount='belly',offset=[0,0,-.42],hz=10,sigma=.1)),**info)

