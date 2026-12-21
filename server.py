"""Loopback web adapter. The original engine/algorithms are imported, never edited."""
from __future__ import annotations
import base64, copy, hashlib, json, math, os, re, subprocess, sys, threading, time, uuid
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
import numpy as np
import yaml

ROOT=Path(__file__).resolve().parent
DELIVERY=ROOT.parent/'软著交付整理_20261029/Aeromag_Simulation_Handoff_20261029_v2'
ENGINE=ROOT.parent/'SECON_GGIPP_20261029/simulation-platform/platform/engine'
os.environ['GUIDE_MAP_PROJECT_ROOT']=str(ENGINE)
sys.dont_write_bytecode=True
sys.path[:0]=[str(ROOT),str(ENGINE/'src'),str(ENGINE/'scripts')]
import functools, gzip, tempfile
from runtime_guard import Jobs, Slots, Conflict, write_json, read_json
from bench_catalog import BUILD, Catalog, configure_logs, error_info, message, public
import resource_ready
import studio_config
import airframe
import forward_scene
import ore_shapes
from guide_map.terrain import load_terrain, conservative_collision_grid
from guide_map.config import load_config
from planner_bridge import check_contract
from flight_execution import LEGACY_PROFILE, STABLE_PROFILE
DATA=Path(os.environ.get('AEROMAG_WORKSPACE',str(ROOT/'workspace'))); DATA.mkdir(exist_ok=True)
for part in ('assets','scenes','runs','plugins'): (DATA/part).mkdir(exist_ok=True)
BASE=json.loads((DELIVERY/'outputs/frontend/run_20261030_170828/scenario_snapshot.json').read_text(encoding='utf-8'))
BASE['sgp']['python_path']=str(DELIVERY/'runtime/python_sgp/python.exe')
GEO=yaml.safe_load((ENGINE/'data/geology/mountain_flat_basement.yaml').read_text(encoding='utf-8'))
PROCESSES={}; LOCK=threading.Lock(); SLOTS=Slots()
TERMINAL_RUN_STATES={'COMPLETED','FAILED','TIME_LIMIT','STOPPED','INTERRUPTED'}

def read_status(folder):
    # A Windows reader can briefly lose access while a worker publishes by rename.
    for attempt in range(5):
        try:return read_json(folder/'status.json')
        except (PermissionError, FileNotFoundError):
            if attempt==4:raise
            time.sleep(.012*(attempt+1))

def run_snapshot(identifier):
    if not re.fullmatch(r'run_[a-f0-9]{12}',identifier):raise ValueError('任务 ID 无效')
    folder=DATA/'runs'/identifier
    if not folder.is_dir():raise FileNotFoundError
    value=read_status(folder)
    if value.get('score_error'):value['score_error']=message(value['score_error'])
    if value.get('error'):
        value['error']=message(value['error'],'执行中断，请查看本次实验的本机日志')
    if value.get('message'):
        value['message']=message(value['message'])
    if value.get('state') not in TERMINAL_RUN_STATES and read_run_command(folder).get('command')=='stop':
        value['stop_requested']=True
    return value

def read_run_command(folder):
    try:
        return read_json(folder/'command.json')
    except FileNotFoundError:
        return {}

def finite(value,name,low=-1e9,high=1e9):
    if isinstance(value,bool):raise ValueError(name+' 需为数值')
    v=float(value)
    if not math.isfinite(v) or not low<=v<=high: raise ValueError(f'{name} 超出范围 {low}–{high}')
    return v

def vector(value,name,low=-1e9,high=1e9):
    if not isinstance(value,list) or len(value)!=3: raise ValueError(name+' 必须包含 3 个值')
    return [finite(x,name,low,high) for x in value]

def control_periods():
    # Match the virtual clock in the drone controllers. Both Webots worlds use 8 ms substeps.
    interval=1/float(BASE['drone']['control_hz'])
    return {'kinematic':interval,'webots':max(1,round(interval/.008))*.008}

def vehicle_physics(info):
    spec=studio_config.assembly(info['assembly'],finite,vector)
    return airframe.resolve(dict(assembly=spec,dimensions_m=vector(info['dimensions_m'],'机体尺寸',.03,20),
        rotor_span_m=finite(info['rotor_span_m'],'对角轴距',.1,30),
        dynamics=airframe.options(info['dynamics'],finite,vector)),studio_config.CATALOG)

def validate(draft):
    if not isinstance(draft,dict):raise ValueError('请提供实验草稿')
    if not isinstance(draft.get('earth_field',{}),dict) or not isinstance(draft.get('drone',{}),dict):
        raise ValueError('地磁与无人机配置需为对象')
    ores_input=draft.get('ore_bodies',[])
    if not isinstance(ores_input,list) or not all(isinstance(item,dict) for item in ores_input):
        raise ValueError('矿体列表格式无效')
    if not isinstance(draft.get('planner','sgp_aipp'),str):raise ValueError('规划器编号无效')
    cfg=copy.deepcopy(BASE)
    cfg.update(_project_root=str(ENGINE),_runtime_root=str(ENGINE),_config_path=str(DELIVERY/'outputs/frontend/run_20261030_170828/scenario_snapshot.json'))
    field=draft.get('earth_field',BASE['earth_field'])
    cfg['earth_field'].update(intensity_nt=finite(field['intensity_nt'],'总场',1,1000000),inclination_deg=finite(field['inclination_deg'],'倾角',-90,90),declination_deg=finite(field['declination_deg'],'偏角',-180,180),gradient_enu_nt_per_km=vector(field.get('gradient_enu_nt_per_km',[0,0,0]),'梯度'))
    terrain_id=draft.get('terrain_asset')
    if terrain_id:
        meta=asset(terrain_id)
        if meta['kind']!='terrain': raise ValueError('选择的文件不是地形')
        cfg['terrain'].update(provider=meta['provider'],path=meta['path'],fallback_provider=None)
        manifest=meta.get('manifest',{})
        if manifest.get('data_kind'):
            cfg['terrain'].update(is_real=manifest['data_kind'] in ('DSM','DTM'),provenance=manifest.get('credit',meta['name']))
        if meta.get('grid_limit'):
            cfg['terrain'].update(max_points_per_axis=meta['grid_limit'],collision_points_per_axis=meta['grid_limit'])
        if draft.get('workbench')==10:
            cfg['_web_resources']={'terrain_name':meta['name'],'terrain_id':terrain_id,'terrain_sha256':meta.get('sha256')}
            import world_collision
            world_collision.prepare(sys.modules[__name__],meta,cfg)
            if draft.get('world_revision') and draft['world_revision']!=cfg['_collision']['revision']:
                raise ValueError('测区三维模型已更新，请重新载入测区并确认磁场与起点')
    terrain=load_terrain(cfg)
    geology_ground=load_terrain(dict(cfg,terrain=dict(cfg['terrain'],path=cfg['_ground_path']))) if '_ground_path' in cfg else terrain
    if terrain_id and draft.get('workbench')==10:
        resource_ready.check_ground(meta,geology_ground)
    x0,x1=float(terrain.x_m[0]),float(terrain.x_m[-1]);y0,y1=float(terrain.y_m[0]),float(terrain.y_m[-1])
    ores=[]
    if not 0<=len(draft.get('ore_bodies',[]))<=50:raise ValueError('矿体数量需在 0–50 之间')
    for i,item in enumerate(draft.get('ore_bodies',[])):
        geometry=ore_shapes.geometry(item,finite)
        if geometry['shape']=='polygon' and draft.get('workbench')!=10:
            raise ValueError('自定义轮廓需在仿真实验台正演后使用')
        center=vector(item['center_enu_m'],'矿体位置');dims=vector(item['dimensions_m'],'矿体尺寸',.1,2000)
        if not x0<=center[0]<=x1 or not y0<=center[1]<=y1:raise ValueError(f'矿体 {i+1} 中心超出地形范围')
        if center[2]>geology_ground.height_at(center[0],center[1]):raise ValueError(f'矿体 {i+1} 中心位于地面上方')
        ores.append(dict(id=f'ore_{i+1:02}',**geometry,center_enu_m=center,dimensions_m=dims,euler_deg=vector(item.get('euler_deg',[0,0,0]),'旋转角',-360,360),susceptibility_si=finite(item['susceptibility_si'],'磁化率',0,10),remanent_magnetization_enu_am=vector(item.get('remanent_magnetization_enu_am',[0,0,0]),'剩磁'),color='#d8804b'))
    cfg['ore_bodies']=ores
    if draft.get('workbench')==10:
        refine=draft.get('field_refine',1)
        if type(refine) is not int or refine not in (1,2):raise ValueError('请选择标准或加密正演网格')
        cfg['_field_refine']=refine
        coupling=draft.get('field_coupling','linear')
        if coupling not in ('linear','ore_cells'):raise ValueError('不支持的磁体耦合模式')
        cfg['_field_coupling']=coupling
        for ore in ores:
            east,north,up=ore['center_enu_m']
            ore['depth_below_ground_m']=float(terrain.height_at(east,north)-up)
            # Engine references its flight surface, while the editor and geology use bare ground.
            if geology_ground.height_at(east,north)-up<.5:
                raise ValueError('磁体中心埋深需至少 0.5 米，请降低中心高程')
    geo=copy.deepcopy(GEO)
    layers=draft.get('geology',geo['layers'])
    studio_config.update_layers(geo,cfg,layers,finite,vector)
    dc=draft.get('drone',{})
    for key,lo,hi in [('tracking_speed_mps',.1,8),('terrain_tracking_clearance_m',2,200)]:
        if key in dc:cfg['drone'][key]=finite(dc[key],key,lo,hi)
    cfg['planner']['speed_mps']=cfg['drone']['tracking_speed_mps']
    cfg.setdefault('sgp',{})['cruise_speed_mps']=cfg['drone']['tracking_speed_mps']
    if 'initial_position_enu_m' in dc:cfg['drone']['initial_position_enu_m']=vector(dc['initial_position_enu_m'],'无人机初始位置')
    p=cfg['drone']['initial_position_enu_m'];ground=terrain.height_at(p[0],p[1])
    if not np.isfinite(ground):raise ValueError('无人机初始位置超出地形')
    # Compare the actual departure, including automatic height modes.
    if terrain_id and draft.get('workbench')==10:
        clear=cfg['drone']['terrain_tracking_clearance_m']
        scheduler=draft.get('planner','sgp_aipp')
        if draft.get('aircraft_count',1)!=1 or (scheduler=='fixed_lawnmower' and draft.get('backend')=='kinematic'):
            p[2]=max(p[2],float(terrain.elevation_m.max())+clear)
        elif draft.get('backend')=='webots' or scheduler=='sgp_aipp':
            p[2]=float(ground)+clear
    if p[2]<ground+2:raise ValueError('无人机初始位置距地面不足 2 m')
    if draft.get('workbench')==10:
        if draft.get('vehicle_asset') and asset(draft['vehicle_asset'])['kind']!='vehicle':
            raise ValueError('机型资源无效')
        if draft.get('vehicle_asset'):
            craft=asset(draft['vehicle_asset'])
            cfg.setdefault('_web_resources',{}).update(vehicle_name=craft['name'],vehicle_id=craft['id'])
            studio_config.configure_instruments(cfg,craft,finite,vector)
            cfg.setdefault('_web_airframe',dict(id=craft['id'],info=craft.get('info',{})))
            info=cfg.get('_web_airframe',{}).get('info',{})
            if info.get('dynamics') and draft.get('backend')=='webots':
                cfg['_quad']=vehicle_physics(info)
                cfg['_web_airframe']['physics']=cfg['_quad']['model']
                depth=max(-info['assembly']['offset'][2],-info['dynamics']['payload_center_m'][2],info['dimensions_m'][2]/2)
                if depth+cfg['drone']['launch_pad_height_m']+.25 >= cfg['drone']['terrain_tracking_clearance_m']:
                    raise ValueError('目标净空不足以容纳起降台与拼装机，请提高净空')
        cfg['sgp']['reference_agl_m']=cfg['drone']['terrain_tracking_clearance_m']
        cfg['planner']['altitude_m']=p[2]
    planner=draft.get('planner','sgp_aipp')
    if planner not in ('sgp_aipp','fixed_lawnmower','fc_ipp_concurrent') and not planner.startswith('plugin_'):raise ValueError('规划器未注册')
    cfg['planner']['provider']=planner
    count=draft.get('aircraft_count',1)
    if type(count) is not int or not 1<=count<=8:
        raise ValueError('无人机数量应为 1–8 的整数')
    if count>1:
        if draft.get('workbench')!=10 or not terrain_id or not (planner=='fixed_lawnmower' or (draft.get('backend')=='kinematic' and planner.startswith('plugin_'))):
            raise ValueError('多机需选定测区，使用固定测线或运动学 PythonPlanner/v2 分区算法')
        if draft.get('backend')!='kinematic' and not (draft.get('backend')=='webots' and count==2 and '_quad' in cfg):
            raise ValueError('Webots 双机需要同一款已配置动力学的拼装机，其他编队请选择运动学')
        cfg['_fleet_count']=count
    if planner=='fixed_lawnmower' and terrain_id and draft.get('workbench')==10:
        lines=draft.get('survey_lines',len(cfg['planner']['y_lines_m']))
        if type(lines) is not int or not 2<=lines<=200:raise ValueError('请输入 2–200 之间的整数测线数')
        cfg['_web_survey_lines']=lines
        if count>1 and (lines<count or (y1-y0)*.95/(lines-1)<2):
            raise ValueError('多机测线数至少等于机数，且线间距需达到 2 米，请调整测线或测区')
    if planner!='sgp_aipp':cfg['mapping']['provider']='observed_samples'
    if planner=='fc_ipp_concurrent':
        mode=draft.get('fc_sampling','legacy')
        if mode not in ('array','center','legacy'):raise ValueError('无效的磁测抽样方式')
        cfg['_web_sampling']=mode
        cfg['mapping']['provider']='fc_ipp_online_gp'
    if planner.startswith('plugin_'):
        plugin=asset(planner)
        if plugin['kind']!='planner' or not plugin.get('validated'):raise ValueError('算法适配器尚未通过契约检查')
        if plugin.get('sha256') and hashlib.sha256(Path(plugin['path']).read_bytes()).hexdigest()!=plugin['sha256']:
            raise ValueError('算法文件校验失败，请重新导入并查看源码')
        cfg['_web_external_planner']=plugin
    if count>1:
        from fleet_link import configure
        configure(cfg,draft,terrain)
    profile=draft.get('flight_profile',STABLE_PROFILE)
    if '_quad' in cfg and profile!=STABLE_PROFILE:raise ValueError('拼装机必须使用稳定执行器')
    if profile not in (STABLE_PROFILE,LEGACY_PROFILE):raise ValueError('无效的飞行执行配置')
    if planner=='fc_ipp_concurrent' and profile!=STABLE_PROFILE:
        raise ValueError('并行 FC-IPP 需要 Webots 的稳定执行 v1')
    cfg['_web_flight_profile']=profile
    control=draft.get('control_version','stock_v1')
    if control not in ('stock_v1','velocity_v2'):raise ValueError('无效的控制器版本')
    if profile==STABLE_PROFILE and draft.get('backend')=='webots':cfg['_web_control']=control
    cfg['field_volume']['cache']=False
    if terrain_id:
        cfg['_fit_domain_to_loaded_terrain']=True
    if cfg.get('_collision'):
        import world_collision
        world_collision.check_start(cfg)
        if count==2 and draft.get('backend')=='webots':
            import webots_pair
            webots_pair.validate(cfg,terrain)
    return cfg,geo,terrain

OUTCROP_ID='asset_fa7000000008'

def check_launch(cfg):
    if cfg['planner']['provider']=='fc_ipp_concurrent':
        clearance=cfg['drone']['terrain_tracking_clearance_m']
        if not 2 <= clearance <= 76:
            raise ValueError(f'FC-IPP 目标净空为 {clearance:g} 米，允许范围 2–76 米。请为初始规划保留 4 米调整空间。')
    if cfg['planner']['provider']=='sgp_aipp':
        sgp=cfg['sgp']
        lo,hi=sgp['clearance_min_m'],sgp['clearance_max_m']
        height=sgp['reference_agl_m']
        if not lo<=height<=hi:
            raise ValueError(f'SGP 目标净空为 {height:g} 米，允许范围 {lo:g}–{hi:g} 米。请在任务设置调整净空，例如 35 米。')

def outcrop_asset():
    return dict(_outcrop())

@functools.lru_cache(maxsize=1)
def _outcrop():
    directory=ROOT/'dist'/'outcrop'
    manifest=json.loads((directory/'terrain.json').read_bytes())
    path=directory/'terrain.npz'
    cfg={'terrain':dict(provider='npz',path=str(path),max_points_per_axis=193,collision_points_per_axis=193)}
    view=terrain_view(load_terrain(cfg),193)
    with np.load(path) as data:view['surface']=data['surface_m'].tolist()
    if (directory/'plan.jpg').exists():view['ortho']='/outcrop/plan.jpg'
    return dict(id=OUTCROP_ID,name="Piz d’Err · 高山露头",kind='terrain',provider='npz',grid_limit=193,
                path=str(path),url='/outcrop/terrain.npz',bytes=path.stat().st_size,preview=view,
                manifest=manifest,sha256=manifest['sha256'])

@functools.lru_cache(maxsize=4)
def _builtin_record(path,mtime,source_mtime):
    site=json.loads(path.read_bytes())
    return resource_ready.locate_builtin(sys.modules[__name__],site)

def _record(path):
    from survey import compatible_asset
    if path.stem=='asset_000000000001':
        parent=Path(json.loads(path.read_bytes())['path']).parent
        inputs=[parent/name for name in ('geometry.json','download.json','downloaded_3dep_utm.tif','central.npz')]
        mtime=tuple(f.stat().st_mtime_ns if f.exists() else 0 for f in inputs)
        site=dict(_builtin_record(path,path.stat().st_mtime_ns,mtime))
        return compatible_asset(site)
    record=compatible_asset(json.loads(path.read_bytes()))
    if record.get('kind')=='planner' and not record.get('sha256') and record.get('path'):
        source=Path(record['path'])
        if source.is_file():record['sha256']=hashlib.sha256(source.read_bytes()).hexdigest()
    return record

def asset(identifier):
    if identifier==OUTCROP_ID:return outcrop_asset()
    if not re.fullmatch(r'(asset|plugin)_[a-f0-9]{12}',identifier):raise ValueError('资源 ID 无效')
    p=DATA/'assets'/f'{identifier}.json'
    if not p.exists():raise FileNotFoundError
    return _record(p)

def library_assets():
    import library_store
    records=library_store.synchronize(QUICK,([outcrop_asset()] if (ROOT/'dist/outcrop/terrain.json').exists() else [])+[_record(p) for p in (DATA/'assets').glob('*.json') if re.fullmatch(r'(asset|plugin)_[a-f0-9]{12}\.json',p.name)])

    return records

def run_details(folder):
    effective=folder/'effective_config.json'
    scenario=folder/'scenario.yaml'
    cfg=json.loads(effective.read_bytes()) if effective.exists() else (
        yaml.safe_load(scenario.read_text(encoding='utf-8')) if scenario.exists() else {})
    draft=json.loads((folder/'draft.json').read_bytes()) if (folder/'draft.json').exists() else None
    planner=cfg.get('planner',{}).get('provider')
    fc=planner=='fc_ipp_concurrent'
    counts={}
    audit=folder/'map_inputs.jsonl'
    if audit.exists():
        with audit.open(encoding='utf-8') as lines:
            for line in lines:
                if not line.endswith('\n'):break
                item=json.loads(line)
                if item['accepted']:
                    sensor=item['sensor_id']
                    counts[sensor]=counts.get(sensor,0)+1
    return dict(id=folder.name,accepted_by_sensor=counts,source='effective' if effective.exists() else 'scenario' if cfg else 'unknown',
                planner=planner,backend=cfg.get('_web_backend'),profile=cfg.get('_web_flight_profile'),
                mapper='fc_ipp_online_gp' if fc else cfg.get('mapping',{}).get('provider'),
                speed=cfg.get('drone',{}).get('tracking_speed_mps'),
                sampling=cfg.get('_web_sampling','legacy') if fc else None,
                draft=draft,config=cfg)


def terrain_view(t, limit=101):
    if min(len(t.x_m),len(t.y_m))<2 or not all(np.isfinite(a).all() for a in (t.x_m,t.y_m,t.elevation_m)):
        raise ValueError('地形存在无效坐标或高程空洞，请先裁剪或修补缺失区')
    if not all(np.allclose(np.diff(axis),np.mean(np.diff(axis)),rtol=1e-5) for axis in (t.x_m,t.y_m)):
        raise ValueError('当前 Webots 地形要求等距米制网格，请先重采样')
    cx,cy,cz,collision=conservative_collision_grid(t,max_points_per_axis=limit)
    ix=np.unique(np.linspace(0,len(t.x_m)-1,min(limit,len(t.x_m))).astype(int));iy=np.unique(np.linspace(0,len(t.y_m)-1,min(limit,len(t.y_m))).astype(int))
    z=t.elevation_m[np.ix_(iy,ix)]
    return dict(x=t.x_m[ix].tolist(),y=t.y_m[iy].tolist(),z=z.tolist(),source=t.source_name,
                relief=float(np.ptp(z)),base=float(np.min(z)-120),collision_shape=[len(cx),len(cy)],
                collision_offset=collision['vertical_offset_m'],
                collision_grid=dict(x=cx.tolist(),y=cy.tolist(),z=cz.round(6).tolist()))

def seed_physics_example():
    # Reuse the validated example shipped with the workbench. No estimates
    # are added to a user's saved aircraft. The example can be recycled.
    src=ROOT/'docs'/'机型预设'/'四旋翼物理试飞示例.json'
    if not src.is_file():return
    raw=src.read_bytes()
    digest=hashlib.sha256(raw).hexdigest()
    identifier='asset_'+digest[:12]
    index=DATA/'assets'/(identifier+'.json')
    if index.exists():return
    spec=json.loads(raw)
    spec['assembly']=studio_config.assembly(spec['assembly'],finite,vector)
    spec['dynamics']=airframe.options(spec['dynamics'],finite,vector)
    spec['resolved']=vehicle_physics(spec)
    target=DATA/'assets'/(digest[:12]+'.json')
    if not target.exists():target.write_bytes(raw)
    if target.read_bytes()!=raw:raise ValueError('示例机型文件与原始摘要不一致')
    write_json(index,dict(id=identifier,kind='vehicle',name=spec['name'],path=str(target),url='/uploads/'+target.name,
        info=spec,bytes=len(raw),sha256=digest,builtin=True))

def seed_resources():
    identifier='asset_000000000001';p=DATA/'assets'/f'{identifier}.json'
    if not p.exists():
        path=ENGINE/'data/terrain/WasatchFoothill/central.npz';cfg=copy.deepcopy(BASE);cfg['terrain'].update(provider='npz',path=str(path));t=load_terrain(cfg)
        write_json(p,dict(id=identifier,kind='terrain',name='Wasatch 原始 DEM（内置）',provider='npz',path=str(path),preview=terrain_view(t),bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest(),builtin=True))
    identifier='asset_000000000002';p=DATA/'assets'/f'{identifier}.json'
    if not p.exists():
        info=dict(name='通用折叠四旋翼（外观参数）',dimensions_m=[.36,.3,.12],rotor_span_m=.6,color='#c3c6c7');raw=json.dumps(info).encode();path=DATA/'assets/000000000002.json';path.write_bytes(raw)
        write_json(p,dict(id=identifier,kind='vehicle',name=info['name'],path=str(path),url='/uploads/'+path.name,info=info,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),builtin=True))

class WorkbenchServer(ThreadingHTTPServer):
    # A new scene opens several modules and geometry blocks in parallel.
    request_queue_size=96

    def handle_error(self,request,client_address):
        if isinstance(sys.exc_info()[1],(ConnectionResetError,ConnectionAbortedError,BrokenPipeError)):return
        super().handle_error(request,client_address)

class Handler(SimpleHTTPRequestHandler):
    extensions_map={**SimpleHTTPRequestHandler.extensions_map,'.js':'text/javascript','.json':'application/json','.css':'text/css'}
    def __init__(self,*args,**kwargs):super().__init__(*args,directory=str(ROOT/'dist'),**kwargs)
    def log_message(self,*args):pass
    def end_headers(self):
        self.send_header('Cache-Control',getattr(self,'cache_policy','no-store'))
        self.send_header('X-Content-Type-Options','nosniff')
        super().end_headers()
    def fail(self,exc,status=None):
        return self.reply(*error_info(exc,self.path.split('?')[0],status))
    def reply(self,obj,status=200):
        if status>=400 and 'trace_id' not in obj:
            return self.fail(ValueError(obj.get('error','')),status)
        b=json.dumps(obj,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()
        self.send_response(status)
        self.send_header('Content-Type','application/json; charset=utf-8')
        if len(b)>8192 and 'gzip' in self.headers.get('Accept-Encoding','').lower():
            b=gzip.compress(b,compresslevel=1)
            self.send_header('Content-Encoding','gzip')
        self.send_header('Vary','Accept-Encoding')
        self.send_header('Content-Length',str(len(b)))
        self.end_headers()
        self.wfile.write(b)
    def visible_records(self,items):
        from quick_service import connection
        with connection(QUICK.path,True) as db:
            hidden={row[0] for row in db.execute('SELECT id FROM record_trash')}
        return [r for r in items if r['id'] not in hidden]
    def imported(self,item):
        return self.reply(self.register_asset(item))

    def register_asset(self, item):
        import library_store, survey
        item=survey.compatible_asset(item)
        library_store.synchronize(QUICK,[item])
        # Importing a file that passed content deduplication explicitly reloads it.
        if item.get('deleted_at'):
            from quick_service import connection
            with connection(QUICK.path) as db:
                db.execute("UPDATE resources SET deleted_at=NULL WHERE id=?",(item['id'],))
            item.pop('deleted_at')
        if item['kind']!='terrain':
            s=sys.modules[__name__]
            resource_ready.metadata(s)
            item['ready']=resource_ready.save(s,item,resource_ready.describe(item))
        CATALOG.refresh()
        return {k:v for k,v in item.items() if k!='path'}

    def upload(self,body):
        # Validate under the workspace on the same volume, outside public assets.
        with tempfile.TemporaryDirectory(dir=DATA,prefix='.upload-') as temp:
            name=Path(body['name']).name;ext=Path(name).suffix.lower();raw=base64.b64decode(body['data'],validate=True)
            if len(raw)>60_000_000:raise ValueError('文件最大 60 MB')
            if ext not in ('.npz','.tif','.tiff','.glb','.json','.yaml','.py'):raise ValueError('不支持的格式')
            token=uuid.uuid4().hex[:12];p=Path(temp)/(token+ext);identifier='asset_'+token
            p.write_bytes(raw)
            meta=dict(id=identifier,name=name,path=str(p),url='/uploads/'+p.name,bytes=len(raw),sha256=hashlib.sha256(raw).hexdigest(),kind=body.get('kind'))
            if meta['kind']=='terrain':
                if ext not in ('.npz','.tif','.tiff'):raise ValueError('地形请使用 NPZ 或 GeoTIFF')
                cfg=copy.deepcopy(BASE);cfg['terrain'].update(provider='npz' if ext=='.npz' else 'geotiff',path=str(p),
                                      max_points_per_axis=257,collision_points_per_axis=257)
                if ext=='.npz':
                    import zipfile
                    with zipfile.ZipFile(p) as package:
                        if sum(i.file_size for i in package.infolist())>512*1024**2:
                            raise ValueError('地形解压后超过 512 MB，请先裁剪')
                try:
                    t=load_terrain(cfg)
                except Exception as exc:
                    raise ValueError('无法读取地形，请检查坐标、高程和文件格式') from exc
                meta.update(provider=cfg['terrain']['provider'],grid_limit=257,preview=terrain_view(t,257))
            elif meta['kind']=='vehicle':
                if ext=='.json':
                    info=json.loads(raw)
                    if isinstance(info,dict) and info.get('schema')=='aeromag.experiment/1':
                        info=info.get('vehicle')
                    info=studio_config.expand_model(info)
                    if not isinstance(info,dict) or not any(k in info for k in ('dimensions_m','rotor_span_m','drone','tracking_speed_mps','terrain_tracking_clearance_m','initial_position_enu_m')):
                        raise ValueError('请使用无人机设置 JSON 模板')
                    dims=vector(info.get('dimensions_m',[.36,.3,.12]),'机体尺寸',.03,20)
                    span=finite(info.get('rotor_span_m',.6),'旋翼跨度',.1,30)
                    params=info.get('drone',info)
                    settings={}
                    for k,lo,hi in [('tracking_speed_mps',.1,8),('terrain_tracking_clearance_m',2,200)]:
                        if k in params:settings[k]=finite(params[k],k,lo,hi)
                    if 'initial_position_enu_m' in params:settings['initial_position_enu_m']=vector(params['initial_position_enu_m'],'起飞位置')
                    color=info.get('color','#c3c6c7')
                    if not re.fullmatch('#[0-9a-fA-F]{6}',color):raise ValueError('机体颜色请使用六位十六进制色值')
                    meta.update(info=dict(name=str(info.get('name',name))[:80],dimensions_m=dims,rotor_span_m=span,color=color),drone=settings)
                    if 'assembly' in info:
                        spec=studio_config.assembly(info['assembly'],finite,vector)
                        meta['info']['assembly']=spec
                        meta['info']['schema']='aeromag.vehicle/2'
                        if info.get('dynamics') is not None:
                            meta['info'].update(schema='aeromag.vehicle/3',dynamics=airframe.options(info['dynamics'],finite,vector))
                            meta['info']['resolved']=vehicle_physics(meta['info'])
                        if info.get('model_asset'):
                            model=asset(info['model_asset'])
                            if model['kind']!='vehicle' or not model.get('url','').endswith('.glb'):
                                raise ValueError('外观资源须为已导入的 GLB')
                            meta['info'].update(model_asset=model['id'],model_url=model['url'],model_sha256=model['sha256'])
                    meta['name']=meta['info']['name']
                elif ext=='.glb':
                    if len(raw)<20 or raw[:4]!=b'glTF' or int.from_bytes(raw[4:8],'little')!=2 or int.from_bytes(raw[12:16],'little')>len(raw)-20 or raw[16:20]!=b'JSON' or int.from_bytes(raw[8:12],'little')!=len(raw):
                        raise ValueError('请提供完整的 GLB 文件')
                    description=json.loads(raw[20:20+int.from_bytes(raw[12:16],'little')])
                    if not isinstance(description,dict) or not description.get('meshes') or not description.get('buffers'):
                        raise ValueError('GLB 缺少网格或缓冲区')
                    if any(not isinstance(k,dict) or (k.get('uri') and not str(k['uri']).startswith('data:')) for k in description.get('images',[])+description.get('buffers',[])):
                        raise ValueError('请使用包含网格、纹理和缓冲数据的自包含 GLB 文件')
                    if not all(isinstance(m,dict) and m.get('primitives') for m in description['meshes']):
                        raise ValueError('GLB 网格缺少可绘制的几何数据')
                    offset=20+int.from_bytes(raw[12:16],'little')
                    if not description['buffers'][0].get('uri'):
                        size=int.from_bytes(raw[offset:offset+4],'little')
                        required=description['buffers'][0].get('byteLength')
                        if raw[offset+4:offset+8]!=b'BIN\0' or offset+8+size>len(raw) or type(required)!=int or not 0<required<=size:
                            raise ValueError('GLB 二进制数据不完整')
                else:raise ValueError('机体支持 JSON 参数或自包含 GLB')
            elif meta['kind']=='adapter_code':
                if ext!='.py':raise ValueError('算法实现需为 .py 文件')
                if len(raw)>1048576:raise ValueError("算法文件最大 1 MB")
                import ast
                ast.parse(raw.decode('utf-8-sig'))
            else:raise ValueError('请选择正确的资源类别')
            target=DATA/'assets'/p.name
            index=DATA/'assets'/(identifier+'.json')
            meta['path']=str(target)
            with CATALOG.lock:
                if target.exists() or index.exists():raise Conflict('文件编号冲突，请重新导入')
                os.replace(p,target)
                try:
                    write_json(index,meta)
                    item=self.register_asset(meta)
                except Exception:
                    index.unlink(missing_ok=True)
                    target.unlink(missing_ok=True)
                    from quick_service import connection
                    with connection(QUICK.path) as db:
                        db.execute('DELETE FROM resources WHERE id=?',(identifier,))
                        db.execute('DELETE FROM asset_builds WHERE id=?',(identifier,))
                    raise
        return self.reply(item)

    def movie(self, path):
        file=ROOT/'dist'/path[1:]
        size=file.stat().st_size
        low,high=0,size-1
        header=self.headers.get('Range')
        if header:
            match=re.fullmatch(r'bytes=(\d*)-(\d*)',header.strip())
            if not match or not any(match.groups()):
                return self.send_error(416)
            start,end=match.groups()
            low=int(start) if start else max(0,size-int(end))
            high=min(high,int(end)) if start and end else high
            if high<low:
                self.send_response(416)
                self.send_header('Content-Range',f'bytes */{size}')
                self.end_headers()
                return
        self.send_response(206 if header else 200)
        self.send_header('Content-Type','video/mp4')
        self.send_header('Accept-Ranges','bytes')
        self.send_header('Content-Length',str(high-low+1))
        if header:self.send_header('Content-Range',f'bytes {low}-{high}/{size}')
        self.end_headers()
        with file.open('rb') as f:
            f.seek(low)
            remaining=high-low+1
            while remaining:
                data=f.read(min(262144,remaining))
                if not data:break
                self.wfile.write(data)
                remaining-=len(data)

    def do_GET(self):
        try:
            path=self.path.split('?')[0]
            scenic=re.fullmatch(r'/api/scenery/([a-f0-9]{64})/(state|photo\.jpg|canopy\.bin|context\.bin|context\.jpg)',path)
            if scenic:
                import scenery_service
                return scenery_service.serve(self,sys.modules[__name__],*scenic.groups())
            window=re.fullmatch(r'/api/cloud-window/(asset_[a-f0-9]{12})/([0-9])/([0-9])',path)
            if window:
                import cloud_scene
                identifier,x,y=window.groups()
                blob=cloud_scene.detail(sys.modules[__name__],identifier,int(x),int(y))
                self.send_response(200)
                self.send_header('Content-Type','application/octet-stream')
                self.send_header('Content-Length',str(len(blob)))
                self.end_headers()
                self.wfile.write(blob)
                return
            if re.fullmatch(r'/api/relief/[a-f0-9]{64}',path):
                file=DATA/'relief'/(path.split('/')[-1]+'.bin')
                if not file.is_file():return self.reply(dict(error='缺少三维几何数据'),404)
                resource_ready.verify_block(file)
                tag='"'+file.stem+'"'
                self.cache_policy='private, max-age=3600, immutable'
                if self.headers.get('If-None-Match')==tag:
                    self.send_response(304)
                    self.send_header('ETag',tag)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header('ETag',tag)
                self.send_header('Content-Type','application/octet-stream')
                self.send_header('Content-Length',str(file.stat().st_size))
                self.end_headers()
                self.wfile.write(file.read_bytes())
                return
            if path in ('/media/Aeromag.mp4','/media/Valley.mp4','/media/Overflight.mp4','/media/Outcrop.mp4','/media/OreSurvey.mp4','/media/AeromagneticSurvey.mp4','/media/AeromagneticFleet.mp4','/media/AeromagneticRelay.mp4','/media/AeromagneticWavefront.mp4','/media/AeromagneticCatalyst.mp4','/media/AeromagneticAdrift.mp4','/media/AeromagneticElectric.mp4','/media/AeromagneticProduct.mp4'):return self.movie(path)
            if self.path=='/favicon.ico':self.send_response(204);self.end_headers();return
            if re.fullmatch('/api/v2/export/sim_[a-f0-9]{32}',path):
                from quick_export import archive
                fid=path.rsplit('/',1)[1]
                content=archive(QUICK,fid)
                self.send_response(200)
                self.send_header('Content-Type','application/zip')
                self.send_header('Content-Disposition','attachment; filename="'+fid+'.zip"')
                self.send_header('Content-Length',str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return
            if path in ('/api/v2/capabilities','/api/v2/runs'):
                return self.reply(QUICK.endpoint('catalog' if path.endswith('/runs') else 'capabilities',{}))
            if path=='/api/v3/templates/fleet.py':
                source=(ROOT/'docs'/'多机观测共享示例.py').read_bytes()
                self.send_response(200)
                self.send_header('Content-Type','text/plain; charset=utf-8')
                self.send_header('Content-Length',str(len(source)))
                self.end_headers()
                return self.wfile.write(source)
            if path in ('/api/bench','/api/v3/bootstrap'):
                return CATALOG.send(self)
            match=re.fullmatch(r'/api/(?:preview/(asset_[a-f0-9]{12})|v3/assets/(asset_[a-f0-9]{12})/preview)',path)
            if match:
                record=asset(match[1] or match[2])
                if 'preview' not in record:raise FileNotFoundError
                return self.reply(record['preview'])
            if path=='/api/bootstrap':
                return self.reply(dict(application='aeromag-workbench',build=BUILD,default_terrain=terrain_view(load_terrain(BASE)),
                    workspace_id=CATALOG.workspace_id,config=public(BASE),geology=public(GEO),
                    assets=[{k:v for k,v in a.items() if k!='path'} for a in CATALOG.records],
                    scenes=[dict(id=p.stem,name=json.loads(p.read_bytes()).get('name',p.stem)) for p in (DATA/'scenes').glob('*.json')],
                    backend=dict(webots=(DELIVERY/'runtime/webots/msys64/mingw64/bin/webots.exe').exists(),simpeg=True)))
            stream=re.fullmatch(r'/api/v3/runs/(run_[a-f0-9]{12})/stream',path)
            if stream:
                from run_stream import serve_run_stream
                return serve_run_stream(self,DATA/'runs'/stream[1],lambda:run_snapshot(stream[1]))
            if self.path=='/api/runs':
                items=[]
                for folder in (DATA/'runs').glob('run_*'):
                    if not re.fullmatch(r'run_[a-f0-9]{12}',folder.name):continue
                    try:
                        status=folder/'status.json'
                        info=read_status(folder)
                        items.append(dict(id=folder.name,state=info['state'],time_s=info.get('time_s'),
                                          updated=status.stat().st_mtime))
                    except (OSError,KeyError,ValueError):continue
                return self.reply(self.visible_records(sorted(items,key=lambda item:item['updated'],reverse=True)))
            if path.startswith('/api/details/'):
                name=path[len('/api/details/'):]
                if not re.fullmatch(r'run_[a-f0-9]{12}',name):raise ValueError('任务 ID 无效')
                folder=DATA/'runs'/name
                if not folder.is_dir():return self.reply({'error':'任务不存在'},404)
                return self.reply(public(run_details(folder)))
            if path.startswith('/api/run/'):
                return self.reply(run_snapshot(path[len('/api/run/'):]))
            if re.fullmatch(r'/api/v3/runs/run_[a-f0-9]{12}/communication.csv',path):
                folder=DATA/'runs'/path.split('/')[-2]
                if read_status(folder).get('state') not in TERMINAL_RUN_STATES:
                    raise Conflict('投递日志正在写入，请在实验结束后下载')
                log=folder/'communication.csv'
                with log.open('rb') as data:
                    self.send_response(200)
                    self.send_header('Content-Type','text/csv; charset=utf-8')
                    self.send_header('Content-Disposition',f'attachment; filename="{folder.name}-communication.csv"')
                    self.send_header('Content-Length',str(log.stat().st_size))
                    self.end_headers()
                    import shutil
                    shutil.copyfileobj(data,self.wfile)
                return
            if path.startswith('/api/scene/'):
                identifier=path[len('/api/scene/'):]
                if not re.fullmatch(r'scene_[a-f0-9]{12}',identifier):raise ValueError('场景 ID 无效')
                return self.reply(json.loads((DATA/'scenes'/f'{identifier}.json').read_text(encoding='utf-8')))
            if path.startswith('/uploads/'):
                name=path[len('/uploads/'):]
                if not re.fullmatch(r'[a-f0-9]{12}\.(glb|json|npz|tif|tiff|yaml|py)',name):raise ValueError('文件名无效')
                p=DATA/'assets'/name;b=p.read_bytes();self.send_response(200);self.send_header('Content-Type','application/octet-stream');self.end_headers();self.wfile.write(b);return
            if path.startswith('/api/'):raise FileNotFoundError
            return super().do_GET()
        except (BrokenPipeError,ConnectionAbortedError,ConnectionResetError):return
        except Exception as e:self.fail(e)
    def start_experiment(self,body,release):
        folder=None
        try:
            draft=body['draft']
            backend=body.get('backend',draft.get('backend','webots'))
            if backend not in ('webots','kinematic'):raise ValueError('无效的飞行后端')
            if draft.get('backend',backend)!=backend:raise ValueError('任务和草稿的飞行后端不一致，请重新选择')
            draft['backend']=backend
            if draft.get('workbench')==10:
                from quick_service import connection
                with connection(QUICK.path,True) as db:
                    deleted=db.execute('SELECT name FROM resources WHERE deleted_at IS NOT NULL AND id IN (?,?,?)',
                        (draft.get('terrain_asset'),draft.get('vehicle_asset'),draft.get('ore_asset'))).fetchone()
                if deleted:raise ValueError('所选资源已删除，请刷新后重新选择或恢复 · '+deleted[0])
            cfg,geo,t=validate(body['draft'])
            external=cfg.get('_web_external_planner',{})
            if external and external.get('protocol')!='Waypoints/v1' and (not external.get('sha256') or body.get('trust_source')!=external['sha256']):
                raise ValueError('请核对第三方 Python 的来源和版本，再明确同意运行')
            if not cfg.get('_web_surface') and body['draft'].get('terrain_asset') and asset(body['draft']['terrain_asset']).get('preview',{}).get('surface') is not None:
                raise ValueError("带障碍高程的任务请使用测区工作台，以启用表面碰撞与净空检查")
            if cfg['planner']['provider']=='fc_ipp_concurrent' and backend!='webots':
                raise ValueError('并行 FC-IPP 需要 Webots 的稳定执行 v1')
            source=None
            if body['draft'].get('workbench')==10 and not body.get('hover_check'):
                check_launch(cfg)
                source=forward_scene.check(DATA,cfg,geo,t,body.get('field_key'))
            if body.get('hover_check'):
                if backend!='webots' or not cfg.get('_collision'):raise ValueError('悬停检查需要 Webots 和可碰撞的三维测区')
                if cfg.get('_fleet_count'):raise ValueError('请在单机模式下检查悬停')
                if '_quad' not in cfg:raise ValueError('试飞需要拼装四旋翼')
                cfg['_hover_check']=True
                cfg['drone']['takeoff_timeout_s']=40
                # validate() already checked the actual Webots takeoff position against the guard.
            if body.get('verification_steps'):
                if type(body['verification_steps']) is not int:raise ValueError('验证步数应为整数')
                cfg['drone']['max_steps']=int(finite(body['verification_steps'],'验证步数',1,500))
                draft['verification_steps']=body['verification_steps']
            identifier='run_'+uuid.uuid4().hex[:12];folder=DATA/'runs'/identifier;folder.mkdir()
            if source:
                try:os.link(source,folder/'field.npz')
                except OSError:
                    import shutil
                    shutil.copyfile(source,folder/'field.npz')
            if cfg.get('_collision'):
                import world_collision
                world_collision.freeze(cfg,folder)
                body['draft']['world_revision']=cfg['_collision']['revision']
            cfg['scenario']['id']=identifier
            cfg['geology']['source']=str(folder/'geology.yaml');(folder/'geology.yaml').write_text(yaml.safe_dump(geo,allow_unicode=True),encoding='utf-8')
            cfg['_web_run_dir']=str(folder);cfg['_web_backend']=backend
            if body['draft'].get('terrain_asset'):
                site=asset(body['draft']['terrain_asset'])
                write_json(folder/'terrain_manifest.json',dict(id=site['id'],sha256=site['sha256'],
                    manifest=site.get('manifest'),surface_mode=cfg.get('_web_surface'),world_revision=cfg.get('_collision',{}).get('revision')))
            cfg['drone']['backend']=backend
            if cfg['_web_backend']=='kinematic':cfg['_web_flight_profile']='kinematic'
            (folder/'scenario.yaml').write_text(yaml.safe_dump(cfg,allow_unicode=True,sort_keys=False),encoding='utf-8');write_json(folder/'draft.json',body['draft']);write_json(folder/'status.json',dict(state='QUEUED',run_id=identifier,message='正在创建独立实验'))
            JOBS.launch(folder,backend,[sys.executable,'-B',str(ROOT/'worker.py'),'launch',str(folder/'scenario.yaml')],release)
        except Exception as exc:
            if folder and folder.is_dir():
                write_json(folder/'status.json',dict(run_id=identifier,state='FAILED',error=str(exc),message='初始化实验失败'))
            raise
        return dict(run_id=identifier,state='QUEUED')

    def do_POST(self):
        # Same-origin local UI only; no wildcard cross-origin command endpoint.
        if self.headers.get('Origin') and self.headers['Origin'] not in (f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'):
            return self.reply({'error':'Origin 不匹配'},403)
        try:
            length=int(self.headers.get('Content-Length',0))
            if length<0 or length>90_000_000:return self.fail(ValueError(),413)
            try:
                body=json.loads(self.rfile.read(length),parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
            except (ValueError,UnicodeError):return self.fail(ValueError(),400)
            if not isinstance(body,dict):raise ValueError('请求内容需为 JSON 对象')
            if 'draft' in body and not isinstance(body['draft'],dict):raise ValueError('请提供实验草稿')
            if self.path=='/api/terrain/scenery':
                import scenery_service
                site=asset(body['id'])
                if body.get('sha256') and body['sha256']!=site.get('sha256'):
                    raise ValueError('地形版本已改变，请重新选择测区')
                return self.reply(scenery_service.start(sys.modules[__name__],site))
            if self.path=='/api/terrain/world':
                import world_builder,world_collision
                s=sys.modules[__name__]
                site=asset(body['id'])
                run=body.get('run_id')
                if run is not None:
                    if not re.fullmatch(r'run_[a-f0-9]{12}',run):raise ValueError('任务 ID 无效')
                    folder=DATA/'runs'/run
                    if json.loads((folder/'draft.json').read_bytes()).get('terrain_asset')!=site['id']:
                        raise ValueError('实验与请求测区不一致')
                if run and (folder/'scene.json').is_file():
                    model=world_collision.archived(folder)
                else:
                    model=world_builder.build(s,site,body.get('online') is True and not run)
                    model['guard']=world_collision.preview(s,site,model)
                if not run and body.get('online') is True and site.get('manifest',{}).get('auto_photo'):
                    # Prewarm the independent display cache as soon as a live map
                    # is prepared. Neither a download nor its failure blocks flight.
                    try:
                        import scenery_service
                        scenery_service.start(s,site)
                    except Exception:
                        import logging
                        logging.exception('Could not prepare imagery for %s',site['id'])
                if site['id']==OUTCROP_ID and (ROOT/'dist/outcrop/rock.bin').is_file():
                    model['meshURL']='/outcrop/rock.bin'
                if not run:
                    model['ready']=resource_ready.save(s,site,resource_ready.describe(site,model))
                    if CATALOG.ready.get(site['id'])!=model['ready']:CATALOG.refresh()
                if body.get('include_preview') is True:model['preview']=site['preview']
                return self.reply(model)
            if self.path=='/api/terrain/cloud':
                import cloud_scene
                return self.imported(cloud_scene.build(sys.modules[__name__],asset(body['id'])))
            if self.path=='/api/terrain/relief':
                import reconstruction
                return self.imported(reconstruction.upgrade(sys.modules[__name__],body['id']))
            if self.path=='/api/terrain/stereo':
                import stereo_surface
                return self.imported(stereo_surface.build(sys.modules[__name__],body))
            if self.path=='/api/imagery':
                import surface_photo
                return self.reply(surface_photo.lookup(sys.modules[__name__],body['id']))
            if self.path=='/api/v2/recycle':
                import library_store
                with CATALOG.lock:
                    result=library_store.recycle(QUICK,body,lambda:CATALOG.records)
                    if body.get('scope')=='resource':CATALOG.refresh()
                return self.reply(result)
            if self.path.startswith('/api/v2/'):
                op=self.path[8:]
                if op in ('library/register','library/waypoints','library/ores'):
                    with CATALOG.lock:
                        item=QUICK.endpoint(op,body)
                        return self.imported(item)
                return self.reply(QUICK.endpoint(op,body))
            if self.path.startswith('/api/missions/'):
                if self.path.endswith('/read') and str(body.get('id','')).startswith('sim_'):
                    return self.reply(QUICK.read(body))
                if self.path.endswith('/list'):
                    return self.reply([r for r in QUICK.catalog()['items'] if r['source'] in ('mission','quick')])
                from mission_store import endpoint
                return self.reply(endpoint(DATA,self.path.split('/')[-1],body))
            if self.path=='/api/geo/resolve':
                import map_sources
                return self.reply(map_sources.lookup(sys.modules[__name__],body['query']))
            if self.path=='/api/terrain/mesh':
                import map_sources
                return self.imported(map_sources.mesh(sys.modules[__name__],body))
            if self.path=='/api/terrain/build':
                import map_sources
                return self.imported(map_sources.region(sys.modules[__name__],body))
            if self.path=='/api/terrain/progress':
                import map_sources
                return self.reply(map_sources.status(body))
            if self.path.startswith('/api/survey/'):
                import survey
                if self.path=='/api/survey/import':return self.imported(survey.ingest(sys.modules[__name__],body))
                result=survey.endpoint(sys.modules[__name__],self.path[12:],body)
                return self.reply(self.visible_records(result) if self.path=='/api/survey/list' else result)
            if self.path=='/api/vehicles/resolve':
                return self.reply(vehicle_physics(body))
            if self.path=='/api/forward/progress':
                return self.reply(forward_scene.progress(body['job'],body.get('cancel') is True))
            if self.path=='/api/forward/key':
                if body.get('workbench')!=10:raise ValueError('需要主实验台草稿')
                cfg,geo,t=validate(body)
                key,_,_=forward_scene.signature(cfg,geo,t)
                return self.reply({'key':key})
            if self.path=='/api/forward':
                if 'run_id' in body:
                    if not re.fullmatch(r'run_[0-9a-f]{12}',body['run_id']):raise ValueError('无效实验编号')
                    folder=DATA/'runs'/body['run_id']
                    cfg=yaml.safe_load((folder/'scenario.yaml').read_text(encoding='utf-8'))
                    if not cfg.get('_forward'):raise ValueError('该实验未保存起飞前磁场')
                    return self.reply(forward_scene.preview(forward_scene.for_run(cfg,folder),cfg['_forward']['height']))
                draft=body['draft']
                if draft.get('workbench')!=10:raise ValueError('需要主实验台草稿')
                with forward_scene.track(body.get('job')) as update:
                    cfg,geo,t=validate(draft)
                    result=forward_scene.prepare(DATA,cfg,geo,t,update)
                return self.reply(result)
            if self.path=='/api/validate':
                cfg,geo,t=validate(body);return self.reply(dict(valid=True,terrain=terrain_view(t,cfg['terrain'].get('collision_points_per_axis',101)),ore_count=len(cfg['ore_bodies']),flight_profile=cfg['_web_flight_profile']))
            if self.path=='/api/field-preview':
                if not forward_scene.BUILD.acquire(blocking=False):
                    raise Conflict('正在计算磁场，请稍后再预览')
                try:
                    with tempfile.TemporaryDirectory(dir=DATA,prefix='.preview-') as temp:
                        cfg,geo,t=validate(body['draft'])
                        source=Path(temp)/'geology.yaml'
                        source.write_text(yaml.safe_dump(geo,allow_unicode=True),encoding='utf-8')
                        cfg['geology']['source']=str(source)
                        from guide_map.magnetics import build_field_volume
                        if '_ground_path' in cfg:t=load_terrain(dict(cfg,terrain=dict(cfg['terrain'],path=cfg['_ground_path'])))
                        field=build_field_volume(cfg,t,backend_override='simpeg',force_rebuild=True);height=finite(body.get('height',90),'切片高度',float(field.z_m[0]),float(field.z_m[-1]));values=field.horizontal_slice(height,'tmi')
                        result=dict(x=field.x_m.tolist(),y=field.y_m.tolist(),height=height,values=[[float(v) if np.isfinite(v) else None for v in row] for row in values],source='current_draft_simpeg',config_hash=hashlib.sha256(json.dumps(body['draft'],sort_keys=True).encode()).hexdigest())
                finally:
                    forward_scene.BUILD.release()
                return self.reply(result)
            if self.path=='/api/save':
                validate(body['draft']);identifier='scene_'+uuid.uuid4().hex[:12];value=dict(id=identifier,name=str(body.get('name','未命名场景'))[:80],draft=body['draft'],saved_at=time.time());write_json(DATA/'scenes'/f'{identifier}.json',value);return self.reply(value)
            if self.path=='/api/upload':return self.upload(body)
            if self.path=='/api/plugin':
                code=asset(body['code_asset']);manifest=body['manifest']
                if code['kind']!='adapter_code':raise ValueError('请选择 Python 算法实现')
                if not isinstance(manifest,dict):raise ValueError('规划接口声明无效')
                contract=check_contract(manifest,code['path'])
                meta=dict(id='plugin_'+uuid.uuid4().hex[:12],kind='planner',name=str(manifest.get('name','自定义规划器'))[:80],path=code['path'],sha256=code['sha256'],validated=True,validation='接口声明已检查 · 随任务验证运行',**contract)
                write_json(DATA/'assets'/f"{meta['id']}.json",meta);return self.imported(meta)
            if self.path=='/api/start':
                release=SLOTS.acquire(body.get('backend',body['draft'].get('backend','webots')),
                                      pausable=not body.get('hover_check'))
                try:result=self.start_experiment(body,release)
                except BaseException:
                    release()
                    raise
                return self.reply(result)
            if self.path=='/api/command':
                identifier=body['run_id'];command=body['command']
                if not re.fullmatch(r'run_[a-f0-9]{12}',identifier) or command not in ('pause','resume','stop'):raise ValueError('无效任务指令')
                return self.reply(JOBS.command(identifier,command))
            raise FileNotFoundError
        except (BrokenPipeError,ConnectionAbortedError,ConnectionResetError):return
        except Exception as e:self.fail(e)

if __name__=='__main__':
    configure_logs(DATA)
    port=int(sys.argv[1]) if len(sys.argv)>1 else 8766
    print(f'磁航仿真工作台 http://127.0.0.1:{port}',flush=True)
    from quick_service import QuickService
    httpd=WorkbenchServer(('127.0.0.1',port),Handler)
    QUICK=QuickService(sys.modules[__name__])
    seed_resources()
    seed_physics_example()
    JOBS=Jobs(sys.modules[__name__])
    CATALOG=Catalog(sys.modules[__name__])
    httpd.serve_forever()
