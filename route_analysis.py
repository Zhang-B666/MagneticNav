"""Planner evidence: original commands, recorded flights, and bounded static inference."""
import ast
import hashlib
import json
import re
from pathlib import Path
from types import SimpleNamespace
import numpy as np
from route_infer import Numeric, Indeterminate, entry, evidence, plain

def history(app,identifier,requested):
    records=[]
    for d in (app.DATA/'runs').glob('run_*'):
        if not re.fullmatch('run_[a-f0-9]+',d.name):continue
        try:
            draft=json.loads((d/'draft.json').read_bytes())
            # A fleet's first aircraft is not a single-aircraft reference flight.
            if draft.get('planner')!=identifier or draft.get('aircraft_count',1)!=1:continue
            status=json.loads((d/'status.json').read_bytes())
            if status.get('state') not in app.TERMINAL_RUN_STATES or len(status.get('trajectory') or [])<2:continue
            site=draft.get('terrain_asset')
            label='原始默认测区'
            if site:
                try:label=app.asset(site)['name']
                except (OSError,ValueError,KeyError):label=site
            records.append(dict(id=d.name,terrain=label,terrain_id=site,state=status['state'],
                name=draft.get('experiment_name') or d.name,updated=(d/'status.json').stat().st_mtime,
                samples=status.get('samples'),seconds=status.get('time_s')))
        except (OSError,ValueError,TypeError,AttributeError):continue
    records.sort(key=lambda r:r['updated'],reverse=True)
    if not records:return {},None
    record=next((r for r in records if r['id']==requested),records[0])
    d=app.DATA/'runs'/record['id']
    path=d/'trajectory.csv'
    if path.exists() and path.stat().st_size<=64000000:
        points=np.loadtxt(path,skiprows=1,delimiter=',',ndmin=2)
        source='trajectory.csv'
    else:
        points=np.asarray(json.loads((d/'status.json').read_bytes())['trajectory'],dtype=float)
        source='status.json · 归档抽样'
    if points.ndim!=2 or points.shape[1]!=3 or len(points)<2 or not np.isfinite(points).all():
        raise ValueError('轨迹记录格式不完整')
    return dict(records=records,record=record,source=record['id']+'/'+source),points

def report_path(out,points,kind):
    points=np.asarray(points,dtype=float)
    if not len(points):
        out['reason']='此入口未下发航点'
        return out
    if points.ndim!=2 or points.shape[1]!=3 or not np.isfinite(points).all():raise ValueError('航点必须为有限三维坐标')
    xy=points[:,:2]
    diff=np.diff(xy,axis=0)
    lengths=np.linalg.norm(diff,axis=1)
    keep=np.linspace(0,len(points)-1,min(len(points),4096),dtype=int)
    out.update(kind=kind,count=len(points),points=points[keep].tolist(),indices=(keep+1).tolist(),
               horizontal_m=float(lengths.sum()),height_m=[float(points[:,2].min()),float(points[:,2].max())])
    # Only describe changes of direction measured on nonzero commanded segments.
    if kind!='history':
        vectors=diff[lengths>1e-6]
        if len(vectors):
            out['displacement']=(xy[-1]-xy[0]).tolist()
            out['segment_range']=[float(np.min(lengths)),float(np.max(lengths))]
            out['uniform_step']=bool(len(vectors)>1 and len(vectors)==len(diff) and np.allclose(vectors,vectors[0]))
            out['step']=vectors[0].tolist()
        if len(vectors)>1:
            u=vectors/np.linalg.norm(vectors,axis=1)[:,None]
            out['turns']=int(((u[:-1]*u[1:]).sum(axis=1)<np.cos(np.pi/4)).sum())
        out['speed']=float(out['speed'])
    return out

def context(app,draft,external):
    from route_domain import TerrainRouteEngine, SurveyEngine
    from guide_map.engine import SimulationEngine
    from guide_map.magnetics import axis_from_range
    cfg,_,terrain=app.validate(draft)
    if cfg.get('_fleet_count'):cfg['_fleet_index']=draft.get('_preview_index',0)
    cfg['drone']['backend']=draft.get('backend','kinematic')
    engine=(TerrainRouteEngine if external else SurveyEngine if cfg.get('_web_survey_lines') else SimulationEngine)(cfg)
    engine.terrain=terrain
    if cfg.pop('_fit_domain_to_loaded_terrain',False):engine._fit_domain_to_terrain()
    engine._ensure_safe_flight_altitude()
    axes=[axis_from_range(cfg['field_volume'][k+'_range_m']) for k in 'xyz']
    bounds=tuple(float(a[i]) for a in axes for i in (0,-1))
    return cfg,terrain,bounds

def analyze(app,body):
    import workbench_library as lib
    draft=body['draft'].copy()
    identifier=body.get('id','')
    pending=body.get('code')
    external=bool(pending or identifier.startswith('plugin_'))
    draft['planner']='fixed_lawnmower' if pending else identifier
    out=dict(kind='none',points=[],planner=identifier)
    if pending:
        with lib.GUARD:
            lib.require(pending in lib.PENDING,'候选已过期，请重新识别')
            raw,meta=lib.PENDING[pending]
        inspection=lib.inspect_source(raw)
        item=next((x for x in inspection['entries'] if x['name']==body.get('entry')),None)
        if not item:return dict(**out,reason='未发现可分析的入口')
        spec={**item,'grid_adapter':item['grid'],'arguments':body.get('arguments',item['arguments']),
              'mode':body.get('mode','route'),'options':body.get('options',{}),
              'output_key':body.get('output_key',''),'output_frame':body.get('output_frame','ENU')}
        src=raw.decode('utf-8-sig')
        source=meta['origin']['path']
    elif external:
        spec=app.asset(identifier)
        if spec.get('protocol')=='PlannerAdapter/v1':
            spec=dict(spec,entry_point='request_trajectory')
        if spec.get('protocol')=='Waypoints/v1':
            return dict(**out,reason='此资源是固定航点，请在资源库直接查看原始坐标和轨迹')
        src=lib.endpoints(app,'inspect',dict(id=identifier))['preview']
        source=spec.get('origin',{}).get('path') or Path(spec['path']).name
    else:
        from guide_map import planning
        from fc_ipp_webots import FCIPPFlightPlanner
        import inspect
        cls={'fixed_lawnmower':planning.FixedLawnmowerPlanner,'sgp_aipp':planning.SgpAIPPPlanner,
             'fc_ipp_concurrent':FCIPPFlightPlanner}.get(identifier)
        lib.require(cls is not None,'请选择有效的规划器')
        path=Path(inspect.getfile(cls))
        src=path.read_text(encoding='utf-8-sig')
        source=path.name
        spec=dict(class_name=cls.__name__,entry_point='__init__' if cls is planning.FixedLawnmowerPlanner else 'request_trajectory')
    tree=ast.parse(src)
    fn=entry(tree,spec.get('class_name'),spec['entry_point'])
    fingerprint=(meta['sha256'] if pending else spec.get('sha256')) or hashlib.sha256(src.encode()).hexdigest()
    out.update(source=source,code_file=source,sha256=fingerprint,
               evidence=evidence(fn,src),snippet='\n'.join(src.splitlines()[fn.lineno-1:fn.end_lineno])[:12000])
    if external and draft.get('aircraft_count', 1) > 1:
        return dict(**out, reason='多机自定义算法按各分区与送达观测独立计算，请在运行时查看实际轨迹')
    if not external and getattr(cls,'manages_mission_segments',False):
        meta,points=history(app,identifier,body.get('run'))
        if points is None:
            out['reason']='该入口依赖飞行中的观测。尚无此规划器的归档轨迹，完成一次实验后可在这里回看。'
            return out
        out.update(meta)
        return report_path(out,points,'history')
    machine=None
    try:
        if pending:
            if item.get('issue'):raise Indeterminate(item['issue'])
            if inspection['missing']:raise Indeterminate('缺少依赖 '+', '.join(inspection['missing']))
            if any(not (spec.get('arguments') or {}).get(k) for k in item['unknown']):raise Indeterminate('请先完成入口参数映射')
        receiver=[]
        if external and spec.get('class_name'):
            cls_node=next(n for n in tree.body if isinstance(n,ast.ClassDef) and n.name==spec['class_name'])
            if cls_node.bases or cls_node.decorator_list or cls_node.keywords or any(
                not isinstance(n,ast.FunctionDef) and not (isinstance(n,ast.Expr) and isinstance(n.value,ast.Constant))
                or isinstance(n,ast.FunctionDef) and (n.decorator_list or n.name in ('__init__','__new__','reset'))
                for n in cls_node.body):
                raise Indeterminate('构造器、实例状态或网格求解需要运行环境。此处仅分析源码。')
            if not fn.args.args or fn.args.args[0].arg!='self' or any(isinstance(n,ast.Name) and n.id=='self' for n in ast.walk(fn)):
                raise Indeterminate('入口依赖类实例，需运行时确认')
            receiver=[None]
            tree.body.remove(cls_node)
        cfg,terrain,bounds=context(app,draft,external)
        start=cfg['drone']['initial_position_enu_m']
        out['inputs']=dict(terrain=app.asset(draft['terrain_asset'])['name'] if draft.get('terrain_asset') else '原始默认测区',
            start=start,bounds=bounds,clearance=cfg['drone']['terrain_tracking_clearance_m'],backend=cfg['drone']['backend'])
        if not external:
            planner=planning.create_planner(cfg,terrain=terrain)
            planner.reset(planning.PlannerContext(bounds))
            command=planner.request_trajectory(None)
            out['inputs'].update(x_limits=cfg['planner']['x_limits_m'],y_lines=cfg['planner']['y_lines_m'])
            points=command.waypoints_m
            if cfg.get('_fleet_count'):
                out['routes']=[points.tolist()]
                for index in range(1,cfg['_fleet_count']):
                    member,land,_=context(app,dict(draft,_preview_index=index),False)
                    plan=planning.create_planner(member,terrain=land)
                    out['routes'].append(plan.request_trajectory(None).waypoints_m.tolist())
            out['speed']=command.speed_mps
            out['outside']=sum(not np.isfinite(h) or z<h or not (bounds[0]<=x<=bounds[1] and bounds[2]<=y<=bounds[3] and bounds[4]<=z<=bounds[5]) for route in out.get('routes',[points]) for x,y,z in route for h in [terrain.height_at(x,y)])
            out['outside']=int(out['outside'])
            return report_path(out,points,'command')
        from planner_bridge import PythonPlanner
        machine=Numeric(tree)
        machine.prepare()
        fields={'position_m':np.array(start,dtype=float),'bounds_m':bounds,'start_x':start[0],'start_y':start[1],
                'coordinate_frame':'ENU','options':spec['options']}
        options=spec['options']
        if 'goal_m' in options:
            goal=options['goal_m']
            if not isinstance(goal,list) or len(goal) not in (2,3) or not all(type(x) in (int,float) and np.isfinite(x) for x in goal):
                raise Indeterminate('目标点需要 2 或 3 个有限坐标')
            if not (bounds[0]<=goal[0]<=bounds[1] and bounds[2]<=goal[1]<=bounds[3]):raise Indeterminate('目标位置超出当前测区')
            fields.update(goal_x=goal[0],goal_y=goal[1],goal_m=np.array(goal,dtype=float))
        args=spec.get('arguments')
        out['inputs'].update(options=options,arguments=args,output_frame=spec['output_frame'],output_key=spec['output_key'],mode=spec['mode'])
        if args is None:
            argname=fn.args.args[len(receiver)].arg
            parents={c:p for p in ast.walk(fn) for c in ast.iter_child_nodes(p)}
            for node in ast.walk(fn):
                if not isinstance(node,ast.Name) or node.id!=argname:continue
                parent=parents.get(node)
                if isinstance(parent,ast.Subscript) and parent.value is node:continue
                if isinstance(parent,ast.Attribute) and parent.attr=='get':
                    call=parents.get(parent)
                    if isinstance(call,ast.Call) and call.args and isinstance(call.args[0],ast.Constant) and call.args[0].value in fields:continue
                raise Indeterminate('入口需要完整运行时请求，无法仅按已知字段推导')
            request_keys=out['evidence']['keys']
            if any(k in request_keys for k in ('history','new_samples','terrain','terrain_height','remaining_budget_s','state','velocity_mps')):
                raise Indeterminate('该入口读取运行时观测、状态或地形对象')
            result=machine.invoke(fn,[*receiver,fields],{})
        else:
            if any(k not in fields for k in args.values()):raise Indeterminate('需要运行时输入或未提供目标位置')
            result=machine.invoke(fn,receiver,{name:fields[k] for name,k in args.items()})
        result=plain(result)
        if options.get('return_xy_columns'):result=np.column_stack(result)
        # Use the flight adapter itself for output fields, coordinates, clearance and bounds.
        bridge=PythonPlanner(SimpleNamespace(**{spec['entry_point']:None}),dict(spec,class_name=''),cfg['planner']['speed_mps'],
                             cfg['drone']['terrain_tracking_clearance_m'],terrain)
        bridge.bounds=bounds
        command=bridge.command(result)
        out['speed']=command.speed_mps
        out['evaluated']=sorted(machine.lines)[:120]
        return report_path(out,command.waypoints_m,'inferred')
    except (ValueError,TypeError,KeyError,IndexError,ArithmeticError,RecursionError,AttributeError) as exc:
        out['reason']=('第 '+str(machine.location)+' 行 · ' if machine else '')+(str(exc)[:180] or '无法确定航点')
        if external and not pending:
            meta,points=history(app,identifier,body.get('run'))
            if points is not None:
                out.pop('inputs',None)
                out.update(meta)
                out['reason']='当前输入未能推导航点，以下展示该适配器的历史记录。'+out['reason']
                return report_path(out,points,'history')
        return out
