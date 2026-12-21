"""Static discovery, pinned planner sources and non-destructive experiment collections."""
from __future__ import annotations
import ast
import csv
import base64
import hashlib
import ore_shapes
import importlib.util
import io
import json
import math
import os
import re
import sys
import time
import threading
import urllib.parse as url
import urllib.request as http
from urllib.error import HTTPError, URLError
import uuid
from pathlib import Path
from quick_service import connection, require

SCHEMA = """
CREATE TABLE IF NOT EXISTS repository_cache(
    query TEXT PRIMARY KEY, fetched REAL NOT NULL, results TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS folders(id TEXT PRIMARY KEY,name TEXT NOT NULL,canonical TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS memberships(folder TEXT,record TEXT,PRIMARY KEY(folder,record));
"""
def organize(service,body):
    action=body.get('action')
    fid=body.get('folder','')
    if action in ('add','remove'):
        ids=body.get('ids')
        require(isinstance(ids,list) and 0<len(ids)<=2000,'请先选择实验')
        known={r['id'] for r in service.catalog()['items']}
        require(all(i in known for i in ids),'选中的实验不存在，请刷新记录')
    with connection(service.path) as db:
        db.execute('BEGIN IMMEDIATE')
        if action!='create':
            require(db.execute('SELECT 1 FROM folders WHERE id=?',(fid,)).fetchone(),'文件夹已不存在')
        if action in ('create','rename'):
            name=str(body.get('name','')).strip()
            require(0<len(name)<=60 and name.isprintable(),'文件夹名需为 1 至 60 个可见字符')
            require(not db.execute('SELECT 1 FROM folders WHERE canonical=? AND id<>?',(name.casefold(),fid if action=='rename' else '')).fetchone(),'已有同名文件夹')
            if action=='create':
                fid=uuid.uuid4().hex
                db.execute('INSERT INTO folders VALUES(?,?,?)',(fid,name,name.casefold()))
            else:
                db.execute('UPDATE folders SET name=?,canonical=? WHERE id=?',(name,name.casefold(),fid))
        elif action=='delete':
            db.execute('DELETE FROM memberships WHERE folder=?',(fid,))
            db.execute('DELETE FROM folders WHERE id=?',(fid,))
        elif action in ('add','remove'):
            stmt='INSERT OR IGNORE INTO memberships VALUES(?,?)' if action=='add' else 'DELETE FROM memberships WHERE folder=? AND record=?'
            db.executemany(stmt,[(fid,i) for i in ids])
        else:
            raise ValueError('不支持的文件夹操作')
    return dict(folder=fid)

def enrich(service,items):
    with connection(service.path,True) as db:
        db.execute('BEGIN')
        folders=[dict(r) for r in db.execute('SELECT id,name FROM folders ORDER BY rowid')]
        members={}
        for row in db.execute('SELECT record,folder FROM memberships'):
            members.setdefault(row['record'],[]).append(row['folder'])
    for r in items:
        r['folders']=members.get(r['id'],[])
        if r['source']!='single':continue
        directory=service.data/'runs'/r['id']
        try:
            draft=json.loads((directory/'draft.json').read_bytes())
            pid=draft.get('planner','sgp_aipp')
            label={'sgp_aipp':'SGP-AIPP','fc_ipp_concurrent':'FC-IPP','fixed_lawnmower':'割草航线'}.get(pid,pid)
            if re.fullmatch('plugin_[0-9a-f]{12}',pid):
                label=service.app.asset(pid)['name']
            r['name']=label+' · '+(draft.get('experiment_name') or r['id'])
            if draft.get('aircraft_count',1)>1:
                r['name']=str(draft['aircraft_count'])+' 机分区 · '+r['name']
            r['aircraft_count']=draft.get('aircraft_count',1)
            r['verification_steps']=draft.get('verification_steps') or 0
            r['backend']=draft.get('backend')
            r['planner_name']=label
            r['planner']=pid
            r['vehicle']=draft.get('vehicle',{}).get('name','')
        except (OSError,ValueError,TypeError,KeyError,AttributeError):
            pass
    return folders

# Fetch public GitHub data only. No clone, subprocess, imports or package installation.
class NoRedirect(http.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

CACHE={}
PENDING={}
GUARD=threading.Lock()
def github(path,raw=False):
    now=time.monotonic()
    with GUARD:
        if path in CACHE and CACHE[path][0]>now:
            return CACHE[path][1]
    host='raw.githubusercontent.com' if raw else 'api.github.com'
    req=http.Request('https://'+host+'/'+path,headers={'User-Agent':'AeroMag-Workbench/9','Accept':'*/*' if raw else 'application/vnd.github+json'})
    # Never send this optional credential to raw hosts or through redirects.
    if not raw and os.environ.get('GITHUB_TOKEN'):
        req.add_unredirected_header('Authorization','Bearer '+os.environ['GITHUB_TOKEN'])
    try:
        with http.build_opener(NoRedirect).open(req,timeout=3 if path.startswith('search/') else 8) as result:
            limit=1048576 if raw else 10000000
            data=result.read(limit+1)
            require(len(data)<=limit,'文件或仓库目录过大，请指定单个 Python 文件')
            data=data if raw else json.loads(data)
    except HTTPError as e:
        raise ValueError({403:'GitHub 访问受限。可粘贴含完整提交号的 .py 链接，或导入本地源码',429:'GitHub 请求次数已达上限，请稍后重试',404:'未找到公开仓库、版本或文件，请核对网址'}.get(e.code,'GitHub 请求失败 · '+str(e.code))) from e
    except (URLError,TimeoutError) as e:
        raise ValueError('无法连接 GitHub，可切换到本地导入') from e
    with GUARD:
        if len(CACHE)>=16:CACHE.pop(next(iter(CACHE)))
        CACHE[path]=(now+300,data)
    return data

def parse_repo(text):
    text=text.strip()
    parsed=url.urlsplit(text if '://' in text else 'https://github.com/'+text)
    require(parsed.scheme=='https' and parsed.netloc.lower() in ('github.com','www.github.com'),'仅支持公开 github.com 仓库')
    parts=url.unquote(parsed.path).strip('/').split('/')
    require(len(parts)>=2,'请输入仓库地址或 owner/repo')
    name='/'.join(parts[:2]).removesuffix('.git')
    require(re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}',name) and name.split('/')[1] not in ('.','..'),'无效的 GitHub 仓库名')
    ref=path=''
    if len(parts)>2:
        require(len(parts)>=4 and parts[2] in ('blob','tree'),'请使用 GitHub 仓库、目录或 Python 文件网址')
        ref=parts[3]
        path='/'.join(parts[4:])
    return name,ref,path

def search(text):
    q=text.strip()
    require(0<len(q)<=150,'请输入算法名称或 GitHub 网址')
    if '/' in q:
        name,ref,path=parse_repo(q)
        return [dict(name=name,description=path or '指定仓库',address=q)]
    # Search public repositories, never silently select a fixed implementation.
    q={'a*':'astar path planning','a星':'astar path planning','迪杰斯特拉':'dijkstra path planning'}.get(q.lower(),q)
    q={'航磁':'aeromagnetic','巡山':'UAV coverage path planning','覆盖路径规划':'coverage path planning','巡航':'UAV path planning'}.get(q,q)
    rows=github('search/repositories?'+url.urlencode(dict(q=q,per_page=8)))['items']
    return [dict(name=x['full_name'],address=x['html_url'],description=(x['description'] or '')[:160],stars=x['stargazers_count'],language=x['language']) for x in rows]

_search_lock=threading.Lock()
_search_flights={}


def query_repositories(app, text):
    """Cache public search summaries only. Always pin a revision before inspection."""
    from concurrent.futures import Future
    require(isinstance(text,str) and 0<len(text.strip())<=150,'请输入算法名称或 GitHub 网址')
    key=text.strip().casefold()
    if '/' in key:
        return dict(items=search(text),source='address')
    with _search_lock:
        owner=key not in _search_flights
        job=_search_flights.setdefault(key,Future())
    if not owner:
        return job.result(timeout=12)
    try:
        with connection(app.QUICK.path,True) as db:
            row=db.execute('SELECT fetched,results FROM repository_cache WHERE query=?',(key,)).fetchone()
        now=time.time()
        if row and 0<=now-row[0]<86400:
            result=dict(items=json.loads(row[1]),source='cache',fetched_at=row[0])
        else:
            try:
                items=search(text)
            except (ValueError,TimeoutError,ConnectionError) as exc:
                warning=str(exc) if isinstance(exc,ValueError) else '在线搜索暂时不可用'
                if row and 0<=now-row[0]<7*86400:
                    result=dict(items=json.loads(row[1]),source='stale',fetched_at=row[0],warning=warning)
                else:
                    result=dict(items=[],source='offline',warning=warning)
            else:
                with connection(app.QUICK.path) as db:
                    db.execute('INSERT OR REPLACE INTO repository_cache VALUES (?,?,?)',
                               (key,now,json.dumps(items,ensure_ascii=False)))
                    db.execute('DELETE FROM repository_cache WHERE fetched<? OR query IN '
                               '(SELECT query FROM repository_cache ORDER BY fetched DESC LIMIT -1 OFFSET 128)',
                               (now-7*86400,))
                result=dict(items=items,source='github',fetched_at=now)
        job.set_result(result)
        return result
    except Exception as exc:
        job.set_exception(exc)
        raise
    finally:
        with _search_lock:
            _search_flights.pop(key,None)


def tree(address):
    name,ref,path=parse_repo(address)
    single=path.endswith('.py')
    info={} if single and ref else github('repos/'+name)
    ref=ref or info['default_branch']
    require(ref not in ['.','..',''],'无效的分支')
    sha=ref if re.fullmatch('[a-f0-9]{40}',ref) else github('repos/'+name+'/commits/'+url.quote(ref,safe=''))['sha']
    require(re.fullmatch('[a-f0-9]{40}',sha),'无法确定仓库版本')
    if single:
        return dict(repo=name,revision=sha,files=[path],truncated=False,license='NOASSERTION')
    files=github('repos/'+name+'/git/trees/'+sha+'?recursive=1')
    options=[x['path'] for x in files['tree'] if x['type']=='blob' and x['path'].endswith('.py') and x.get('size',0)<=1048576 and (not path or x['path']==path or x['path'].startswith(path.rstrip('/')+'/'))]
    def rank(p):
        p=p.lower()
        return (bool(re.search('test|demo|example|__init__|setup.py',p)),not bool(re.search('planner|planning|route|trajectory|coverage|a_star|dijkstra|explore|ipp|patrol|survey',p)),len(p),p)
    options.sort(key=rank)
    return dict(repo=name,revision=sha,files=options[:800],truncated=files.get('truncated') or len(options)>800,license=(info.get('license') or {}).get('spdx_id','未声明'))

ALIASES={'start':'position_m','position':'position_m','current_position':'position_m','pos':'position_m','velocity':'velocity_mps','bounds':'bounds_m',
         'observations':'new_samples','measurements':'new_samples','samples':'new_samples','data_history':'history','dem':'terrain','elevation':'terrain_height',
         'time_left':'remaining_budget_s','budget':'remaining_budget_s','params':'options','config':'options','goal':'goal_m','target':'goal_m','end':'goal_m',
         'sx':'start_x','sy':'start_y','gx':'goal_x','gy':'goal_y'}
def args(fn):
    params=fn.args.posonlyargs+fn.args.args
    required=len(params)-len(fn.args.defaults)
    return [(x.arg,i<required) for i,x in enumerate(params) if x.arg not in ('self','cls')]+[(x.arg,d is None) for x,d in zip(fn.args.kwonlyargs,fn.args.kw_defaults)]

def output_mapping(fn):
    # Suggest a dotted field only when every explicit return agrees and
    # the structure has a single sequence-valued field.
    def leaves(node,prefix=''):
        if isinstance(node,ast.Dict):
            for key,value in zip(node.keys,node.values):
                if isinstance(key,ast.Constant) and isinstance(key.value,str) and key.value.isidentifier():
                    yield from leaves(value,prefix+key.value+'.')
        elif isinstance(node,(ast.List,ast.Tuple,ast.ListComp,ast.Call,ast.Name)):
            yield prefix.rstrip('.')
    paths=[]
    for n in ast.walk(fn):
        if isinstance(n,ast.Return):
            if not isinstance(n.value,ast.Dict):return ''
            keys={k.value for k in n.value.keys if isinstance(k,ast.Constant)}
            if keys & {'done','waypoints','waypoints_m','path'}:return ''
            fields=list(leaves(n.value))
            if len(fields)!=1:return ''
            paths.append(fields[0])
    return paths[0] if len(set(paths))==1 else ''

def inspect_source(raw):
    from planner_bridge import INPUT_FIELDS
    require(len(raw)<=1048576,'Python 文件最大 1 MB')
    try: module=ast.parse(raw.decode('utf-8-sig'))
    except (UnicodeError,SyntaxError) as e:raise ValueError('Python 源码需为 UTF-8 且语法正确 · '+str(e)) from e
    imports=set()
    entries=[]
    for node in module.body:
        if isinstance(node,ast.Import):imports.update(a.name.split('.')[0] for a in node.names)
        if isinstance(node,ast.ImportFrom):imports.add('相对导入' if node.level else node.module.split('.')[0])
    for cl in [None]+[n for n in module.body if isinstance(n,ast.ClassDef)]:
        fs=[n for n in (cl or module).body if isinstance(n,ast.FunctionDef)]
        ctor=next((f for f in fs if f.name=='__init__'),None)
        required=[k for k,v in args(ctor) if v] if ctor else []
        if cl and {'reset','request_trajectory'}<={f.name for f in fs}:
            entries.append(dict(name=cl.name+'.request_trajectory',class_name=cl.name,entry_point='request_trajectory',protocol='PlannerAdapter/v1',arguments={},unknown=[],grid=False))
        for f in fs:
            if f.name.startswith('_') or f.name in ('main','reset','close','request_trajectory'):continue
            params=args(f)
            grid=required in (['ox','oy','resolution','rr'],['ox','oy','resolution','robot_radius']) and [n for n,_ in params]==['sx','sy','gx','gy']
            mapping={}
            unknown=[]
            # A dictionary access in the selected function can establish the request
            # contract even if its argument has an arbitrary name.
            accessed={n.slice.value for n in ast.walk(f) if isinstance(n,ast.Subscript)
                      and isinstance(n.value,ast.Name) and len(params)==1 and n.value.id==params[0][0]
                      and isinstance(n.slice,ast.Constant) and isinstance(n.slice.value,str)}
            inferred=bool(accessed & INPUT_FIELDS) and params[0][0] not in INPUT_FIELDS
            if len(params)==1 and (inferred or params[0][0] in ('request','req','context','input','planner_input','ctx')):
                mapping=None
            else:
                for n,mandatory in params:
                    field=n if n in INPUT_FIELDS else ALIASES.get(n.lower())
                    if field: mapping[n]=field
                    elif mandatory:unknown.append(n)
            issue=''
            if required and not grid:issue='构造器需要参数 '+', '.join(required)
            if f.args.posonlyargs and mapping is not None:issue='需要位置参数包装器'
            entries.append(dict(name=(cl.name+'.' if cl else '')+f.name,class_name=cl.name if cl else '',entry_point=f.name,protocol='PythonPlanner/v2',
                           arguments=mapping,unknown=unknown,grid=grid,issue=issue,params=[n for n,_ in params],
                           suggested_key=output_mapping(f),request_keys=sorted(accessed & INPUT_FIELDS),
                           returns_path=any(isinstance(n,ast.Return) and isinstance(n.value,(ast.List,ast.Tuple,ast.Dict,ast.ListComp)) for n in ast.walk(f))))
    names=['request_trajectory','plan','planning','plan_path','plan_route','next_waypoint','generate_path','generate_route','solve','search','run']
    entries.sort(key=lambda x:(bool(x.get('issue')),not (x.get('grid') or x.get('returns_path') or x.get('request_keys') or x['protocol']=='PlannerAdapter/v1'),len(x['unknown']),x['entry_point'] not in names,names.index(x['entry_point']) if x['entry_point'] in names else 100))
    missing=[k for k in sorted(imports) if k=='相对导入' or (k!='__future__' and k not in sys.builtin_module_names and importlib.util.find_spec(k) is None)]
    return dict(entries=entries,imports=sorted(imports),missing=missing,fields=sorted(INPUT_FIELDS))

def source(app,body):
    if 'repo' in body:
        repo,_,_=parse_repo(body['repo'])
        rev=body['revision']
        name=body['path']
        require(re.fullmatch('[a-f0-9]{40}',rev) and name.endswith('.py') and all(p not in ('','.','..') for p in name.split('/')) and '\\' not in name,'无效的来源文件')
        raw=github(repo+'/'+rev+'/'+url.quote(name,safe='/'),True)
        origin=dict(repo=repo,revision=rev,path=name,license=str(body.get('license',''))[:80])
    else:
        name=Path(body['name']).name
        raw=base64.b64decode(body['data'],validate=True)
        origin=dict(path=name)
    check=inspect_source(raw)
    sha=hashlib.sha256(raw).hexdigest()
    code_id='asset_'+uuid.uuid4().hex[:12]
    # Staging a candidate doesn't write to the personal library.
    with GUARD:
        if len(PENDING)>=20:PENDING.pop(next(iter(PENDING)))
        PENDING[code_id]=(raw,dict(origin=origin,sha256=sha))
    return dict(**check,code=code_id,sha256=sha,origin=origin,preview=raw.decode('utf-8-sig'))

def register(app,body):
    from planner_bridge import check_contract
    code=body['code']
    require(re.fullmatch('asset_[a-f0-9]{12}',code),'代码标识无效')
    path=app.DATA/'plugins'/(code+'.py')
    with GUARD:
        require(code in PENDING,'候选已过期，请重新识别入口')
        raw,meta=PENDING[code]
    require(hashlib.sha256(raw).hexdigest()==meta['sha256'],'文件已改变，请重新识别')
    report=inspect_source(raw)
    item=next((v for v in report['entries'] if v['name']==body['entry']),None)
    require(item and not item.get('issue'),'入口不兼容，请检查构造参数')
    require(not report['missing'],'有未解析的导入，请先提供独立文件或补齐依赖')
    manifest=dict(protocol=item['protocol'],class_name=item['class_name'],entry_point=item['entry_point'],arguments=body.get('arguments',item['arguments']),
                  options=body.get('options',{}),output_key=body.get('output_key',''),output_frame=body.get('output_frame','ENU'),mode=body.get('mode','route'))
    if item['protocol']=='PythonPlanner/v2' and manifest['arguments'] is not None:
        require(isinstance(manifest['arguments'],dict) and set(manifest['arguments'])<=set(item['params']) and set(item['unknown'])<=set(manifest['arguments']),'请完成必填参数映射')
    require(isinstance(manifest['options'],dict),'算法选项应为 JSON 对象')
    if any(v in ('goal_m','goal_x','goal_y') for v in (manifest.get('arguments') or {}).values()):
        goal=manifest['options'].get('goal_m')
        require(isinstance(goal,list) and len(goal) in (2,3) and all(type(x) in (int,float) and math.isfinite(x) for x in goal),'请在参数中提供有效的目标位置 goal_m')
    if item['grid']:
        spacing=manifest['options'].get('resolution_m',5)
        require(type(spacing) in (int,float) and .5<=spacing<=100,'网格边长必须在 0.5 至 100 米之间')
        require(manifest['output_frame']=='ENU' and manifest['mode']=='route','网格接口仅支持东、北坐标的一次性路径')
    from runtime_guard import atomic_bytes
    created=not path.exists()
    if created:
        atomic_bytes(path,raw)
    else:
        require(hashlib.sha256(path.read_bytes()).hexdigest()==meta['sha256'],'文件已变化，请重新识别')
    try:
        contract=check_contract(manifest,path)
        info=dict(id='plugin_'+uuid.uuid4().hex[:12],kind='planner',name=str(body.get('name','')).strip()[:80] or item['name'],
                  path=str(path),validated=True,validation='静态检查通过，未执行',grid_adapter=item['grid'],**meta,**contract)
        app.write_json(app.DATA/'assets'/(info['id']+'.json'),info)
    except Exception:
        if created:path.unlink(missing_ok=True)
        raise
    return info


def path_asset(app,body):
    name=body['name']
    raw=base64.b64decode(body['data'],validate=True)
    require(len(raw)<=1048576,'航点文件最大 1 MB')
    text=raw.decode('utf-8-sig')
    if name.lower().endswith('.csv'):
        rows=[r for r in csv.reader(io.StringIO(text)) if r]
        if rows and rows[0][0].strip().lower() in ('x','e','east','east_m','x_m'):rows=rows[1:]
    else:
        rows=json.loads(text)
        if isinstance(rows,dict):rows=rows.get('waypoints',rows.get('path'))
    require(isinstance(rows,list) and 0<len(rows)<=20000,'请提供 1 至 20000 个航点')
    require(all(isinstance(r,list) and len(r) in (2,3) and len(r)==len(rows[0]) for r in rows),'每行统一使用东、北或东、北、高度')
    points=[[float(x) for x in r] for r in rows]
    require(all(math.isfinite(v) for r in points for v in r),'航点包含非有限数')
    frame=body.get('output_frame','ENU')
    require(frame in ('ENU','NED','AGL'),'未知坐标系')
    info=dict(id='plugin_'+uuid.uuid4().hex[:12],kind='planner',name=str(name)[:80],protocol='Waypoints/v1',validated=True,mode='route',
              output_frame=frame,output_key='',entry_point='waypoints',sha256=hashlib.sha256(raw).hexdigest(),origin=dict(path=name),point_count=len(points))
    path=app.DATA/'plugins'/(info['id']+'.json')
    app.write_json(path,points)
    try:
        info.update(path=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest())
        app.write_json(app.DATA/'assets'/(info['id']+'.json'),info)
    except Exception:
        path.unlink(missing_ok=True)
        raise
    return info

def endpoints(app,op,body):
    if op=='analysis':
        from route_analysis import analyze
        return analyze(app,body)
    if op=='inspect':
        entry=app.asset(body['id'])
        require(entry['kind']=='planner' and entry.get('validated'),'请选择已注册的规划器')
        path=Path(entry['path']).resolve()
        require(path.parent in [(app.DATA/d).resolve() for d in ('plugins','assets')] and path.suffix in ('.json','.py'),'无可预览文件')
        raw=path.read_bytes()
        require(len(raw)<=2200000 and (not entry.get('sha256') or hashlib.sha256(raw).hexdigest()==entry['sha256']),'文件已变化，请重新导入')
        if entry['protocol']=='Waypoints/v1':return dict(points=json.loads(raw))
        return dict(preview=raw.decode('utf-8-sig'))
    if op=='search':return query_repositories(app,body['query'])
    if op=='tree':return tree(body['address'])
    if op=='source':return source(app,body)
    if op=='register':return register(app,body)
    if op=='waypoints':return path_asset(app,body)
    if op=='ores':
        ores=body['ores']
        require(isinstance(ores,list) and len(ores)<=50,'请提供最多 50 个矿体')
        data=[]
        for row in ores:
            data.append(dict(id='ore_%02d'%(len(data)+1),**ore_shapes.geometry(row,app.finite),center_enu_m=app.vector(row['center_enu_m'],'矿体中心'),
                       dimensions_m=app.vector(row['dimensions_m'],'矿体尺寸',.1,2000),euler_deg=app.vector(row.get('euler_deg',[0,0,0]),'旋转角',-360,360),
                       susceptibility_si=app.finite(row['susceptibility_si'],'磁化率',0,10),color='#d8804b',
                       remanent_magnetization_enu_am=app.vector(row.get('remanent_magnetization_enu_am',[0,0,0]),'剩磁')))
        info=dict(id='asset_'+uuid.uuid4().hex[:12],kind='ores',name=str(body['name'])[:80],ore_bodies=data)
        info['sha256']=hashlib.sha256(json.dumps(data).encode()).hexdigest()
        app.write_json(app.DATA/'assets'/(info['id']+'.json'),info)
        return info
    raise ValueError('未知资源操作')

