"""Local, single-writer quick flights. Old runs are opened only for reading."""
from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import threading
import time
import uuid
import zlib

import mission_store
from runtime_guard import read_json

BUILD = '20261217-r19'
ACTIVE = ('queued', 'preparing', 'running', 'paused', 'stopping')
RATES = (.5, 1, 2, 4, 8)
SCHEMA = """
CREATE TABLE IF NOT EXISTS flights(
 id TEXT PRIMARY KEY, request TEXT UNIQUE, digest TEXT, name TEXT, config TEXT,
 parent TEXT, created REAL, updated REAL, state TEXT, last INTEGER DEFAULT -1,
 owner TEXT, rate REAL, manifest TEXT, reference BLOB, summary TEXT, error TEXT);
CREATE TABLE IF NOT EXISTS snapshots(
 flight TEXT, t INTEGER, data BLOB, PRIMARY KEY(flight,t));
CREATE TABLE IF NOT EXISTS commands(
 flight TEXT, request TEXT, body TEXT, PRIMARY KEY(flight,request));
CREATE TABLE IF NOT EXISTS quick_queue(
 turn INTEGER PRIMARY KEY AUTOINCREMENT, flight TEXT NOT NULL UNIQUE);
CREATE INDEX IF NOT EXISTS chronological ON flights(created DESC);
"""

def dump(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(',', ':'))

def pack(obj):
    return zlib.compress(dump(obj).encode(), 2)

def unpack(blob):
    return json.loads(zlib.decompress(blob))

def digest(obj):
    return hashlib.sha256(dump(obj).encode()).hexdigest()

def require(condition, text):
    if not condition:
        raise ValueError(text)

@contextmanager
def connection(path, readonly=False):
    url = path.resolve().as_uri() + ('?mode=ro' if readonly else '')
    db = sqlite3.connect(url, uri=True, timeout=8)
    db.row_factory = sqlite3.Row
    try:
        with db:
            yield db
    finally:
        db.close()

def public(row, owner=None):
    r = dict(row)
    r['control'] = bool(owner and owner == r.pop('owner', None))
    r.pop('owner', None)
    r.pop('request', None)
    r.pop('digest', None)
    ref = r.pop('reference', None)
    if ref:
        r['reference'] = unpack(ref)
    for k in ('config','manifest','summary'):
        if r.get(k):
            r[k] = json.loads(r[k])
    if 'config' in r:
        r['mode'] = r['config']['mode']
    r['source'] = 'quick'
    return r

def request_id(body):
    key = body.get('request','')
    require(re.fullmatch('[a-f0-9-]{32,40}',key), '无效请求编号')
    return key

class QuickService:
    def __init__(self, app):
        self.app = app
        self.data = app.DATA
        self.path = self.data/'catalog.sqlite3'
        self.script = app.ROOT/'quick_runner.mjs'
        self.node = next((str(p) for p in (app.ROOT/'runtime/node.exe',
                          Path('C:/Program Files/nodejs/node.exe')) if p.is_file()), None) or shutil.which('node')
        self.wake = threading.Event()
        self.control = threading.Lock()
        self.runner = None
        self.flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
        # Keep a second server from claiming another server's active runs.
        self.guard = (self.data/'catalog.lock').open('a+b')
        if self.flags:
            import msvcrt
            self.guard.seek(0)
            msvcrt.locking(self.guard.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(self.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with connection(self.path) as db:
            import workbench_library
            import library_store
            db.execute('PRAGMA journal_mode=WAL')
            db.executescript(SCHEMA+workbench_library.SCHEMA+library_store.SCHEMA)
            # The workspace lock excludes the previous scheduler. Preserve paused
            # flights, their owners, and all outstanding queue tickets on restart.
            db.execute('BEGIN IMMEDIATE')
            db.execute("UPDATE flights SET state='stopped' WHERE state='stopping'")
            db.execute("UPDATE flights SET state='paused' WHERE state='preparing' AND last>=0")
            db.execute("UPDATE flights SET state='interrupted',error='服务中断，保留已提交片段' WHERE state IN ('running','preparing')")
            db.execute("DELETE FROM quick_queue WHERE flight NOT IN (SELECT id FROM flights WHERE state='queued')")
            # Existing catalogs had only a creation time. Seed missing tickets
            # once without moving a resumed flight ahead of an older waiter.
            db.execute("""INSERT INTO quick_queue(flight)
                          SELECT id FROM flights WHERE state='queued'
                          AND id NOT IN (SELECT flight FROM quick_queue) ORDER BY created,id""")
        threading.Thread(target=self.schedule, daemon=True).start()

    def manifest(self):
        folder = self.app.ROOT/'dist/mission'
        files = [self.script] + [folder/x for x in ('model.js','scenario.js','site.json','ore_mesh.json')]
        return dict(build=BUILD, files={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
                    profile='preset-v1', noise='site.json', unit='relative_vertical', grid=[81,81],
                    scoring='peak-r7', probe_count=4)

    def preflight(self, body):
        require(self.node, '未找到 Node.js 24，本机仍可查看已归档任务')
        c = body['config']
        require(len(dump(c))<24000 and c['version']==1 and c['site']=='FATDOM-DB_2024-0008','仅支持当前实景的快速测线')
        mission_store.validate(c)
        require(type(c['height']) is int and type(c['lane']) is int,'请选择整数高度与有效测线')
        for ore in c['ores']:
            for k in ('x','y','depth','sx','sy','sz','yaw','gain'):
                require(type(ore[k]) in (float,int) and math.isfinite(ore[k]), '矿体参数无效')
        require(body.get('rate',2) in RATES, '不支持的执行速度')
        name=str(body['name']).strip()
        require(0<len(name)<=70,'请填写实验名，最长 70 字')
        result=subprocess.run([self.node,str(self.script)],input=(dump(dict(config=c,check=True))+'\n').encode(),
                              capture_output=True,timeout=15,creationflags=self.flags)
        require(result.returncode==0 and result.stdout,'快速模型不可用，请检查 Node.js 24 和资源文件')
        info=json.loads(result.stdout)
        require(not info.get('error'),info.get('error'))
        manifest=dict(self.manifest(),runtime=info['runtime'])
        count=1 if c['mode']=='solo' else 3
        size=(info['end']+1)*(1 if count==1 else 4)*81*81*4
        free=shutil.disk_usage(self.data).free
        require(free > size*2+32*1024**2, '磁盘余量不足，请先腾出归档空间')
        parent=body.get('parent')
        changes=[]
        if parent:
            old=self.read(dict(id=parent,after=132))['config']
            changes=[k for k in sorted(set(old)|set(c)) if old.get(k)!=c.get(k)]
        return dict(check=digest([name,c,manifest,parent,body.get('rate',2)]), end=info['end'],
                    free=free, size=size, manifest=manifest, changes=changes, count=count)

    def start(self, body):
        key=request_id(body)
        token=body['owner']
        require(re.fullmatch('[a-f0-9-]{32,40}',token),'缺少窗口标识')
        signature=digest(body)
        with connection(self.path,True) as db:
            old=db.execute('SELECT id,digest FROM flights WHERE request=?',(key,)).fetchone()
            if old:
                require(signature==old['digest'],'请求编号冲突')
                return dict(id=old['id'])
        # Never hold a database write transaction while a Node process starts.
        report=self.preflight(body)
        require(report['check']==body.get('check'),'实验条件已经改变，请重新检查')
        with connection(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT id,digest FROM flights WHERE request=?',(key,)).fetchone()
            if old:
                require(signature==old['digest'],'请求编号冲突')
                return dict(id=old['id'])
            flight='sim_'+uuid.uuid4().hex
            now=time.time()
            db.execute('INSERT INTO flights(id,request,digest,name,config,parent,created,updated,state,owner,rate,manifest) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                       (flight,key,signature,body['name'].strip(),dump(body['config']),body.get('parent'),now,now,'queued',token,body.get('rate',2),dump(report['manifest'])))
            db.execute('INSERT INTO quick_queue(flight) VALUES (?)',(flight,))
        self.wake.set()
        return dict(id=flight)

    def command(self, body):
        # Commit the transition before terminating the *matching* child. A
        # subsequent resume cannot accidentally kill a newly claimed process.
        with self.control:
            changed = self._command(body)
            if changed and self.runner and self.runner[0] == body['id'] and body['action'] in ('pause','stop'):
                proc = self.runner[1]
                if proc.poll() is None:
                    proc.kill()
        self.wake.set()
        return dict(accepted=True)

    def _command(self, body):
        key=request_id(body)
        fid,action,owner=body['id'],body['action'],body['owner']
        require(re.fullmatch('[a-f0-9-]{32,40}',owner),'无效的窗口标识')
        with connection(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            old=db.execute('SELECT body FROM commands WHERE flight=? AND request=?',(fid,key)).fetchone()
            if old:
                require(digest(body)==old[0],'命令编号冲突')
                return False
            row=db.execute('SELECT state,owner,rate,last FROM flights WHERE id=?',(fid,)).fetchone()
            require(row and row['state'] in ACTIVE,'任务已结束')
            state,holder,rate,last=row
            require(holder==owner or action=='claim','当前窗口只读，请先接管')
            if action=='claim':
                holder=owner
            elif action=='stop':
                if state=='queued':
                    db.execute('DELETE FROM quick_queue WHERE flight=?',(fid,))
                state='stopped' if state in ('queued','paused') else 'stopping'
            elif action=='pause' and (state=='running' or (state=='preparing' and last>=0)):
                state='paused'
            elif action=='resume' and state=='paused':
                db.execute('INSERT INTO quick_queue(flight) VALUES (?)',(fid,))
                state='queued'
            elif action=='rate' and body['rate'] in RATES:
                rate=body['rate']
            else:
                raise ValueError('当前状态下无法执行该操作')
            db.execute('INSERT INTO commands VALUES (?,?,?)',(fid,key,digest(body)))
            db.execute('UPDATE flights SET state=?,owner=?,rate=?,updated=? WHERE id=?',(state,holder,rate,time.time(),fid))
        return True

    def read(self, body):
        fid=body['id']
        after=int(body.get('after',-1))
        if re.fullmatch('fly_[a-f0-9]{32}',fid):
            with connection(self.data/'missions.sqlite3', True) as db:
                db.execute('BEGIN')
                row=db.execute('SELECT * FROM missions WHERE id=?',(fid,)).fetchone()
                require(row,'找不到旧飞行记录')
                out=dict(row)
                out.update(config=json.loads(row['config']),summary=json.loads(row['summary']),source='mission')
                frames=[unpack(r[0]) for r in db.execute('SELECT payload FROM frames WHERE mission=? AND second>? ORDER BY second',(fid,after))]
        else:
            require(re.fullmatch('sim_[a-f0-9]{32}',fid),'无效实验编号')
            with connection(self.path,True) as db:
                db.execute('BEGIN')
                columns='*' if after<0 else 'id,state,owner,rate,last,error,updated,config'
                row=db.execute('SELECT '+columns+' FROM flights WHERE id=?',(fid,)).fetchone()
                require(row,'找不到实验记录')
                out=public(row,body.get('owner'))
                if row['state']=='queued':
                    out['queue_position']=db.execute("""SELECT count(*) FROM quick_queue
                        WHERE turn<=(SELECT turn FROM quick_queue WHERE flight=?)""",(fid,)).fetchone()[0]
                frames=[unpack(r[0]) for r in db.execute('SELECT data FROM snapshots WHERE flight=? AND t>? ORDER BY t',(fid,after))]
        require([f['t'] for f in frames]==list(range(after+1,out['last']+1)), '记录不连续，无法完整回放')
        out['frames']=frames
        return out

    def catalog(self):
        items,errors=[],[]
        with connection(self.path,True) as db:
            db.execute('BEGIN')
            ranks={r[0]:i for i,r in enumerate(db.execute('SELECT flight FROM quick_queue ORDER BY turn'),1)}
            for r in db.execute('SELECT id,name,state,created,updated,last,config,summary,parent,error FROM flights'):
                item=public(r)
                if r['id'] in ranks:
                    item['queue_position']=ranks[r['id']]
                items.append(item)
        path=self.data/'missions.sqlite3'
        if path.exists():
            try:
                with connection(path, True) as db:
                    for r in db.execute('SELECT * FROM missions'):
                        items.append(dict(dict(r),summary=json.loads(r['summary']),config=json.loads(r['config']),source='mission'))
            except Exception as e:
                errors.append('旧飞行库 · '+str(e))
        for source,folder,prefix in [('single','runs','run_'),('survey','surveys','exp_')]:
            for p in (self.data/folder).glob(prefix+'*'):
                if not p.is_dir() or not re.fullmatch(prefix+'[0-9a-f]{12}',p.name):
                    continue
                try:
                    path=p/'status.json'
                    stat=read_json(path)
                    if stat.get('hover_check'):continue
                    state=stat['state']
                    if source=='survey' and state=='complete':
                        if json.loads((p/'result.json').read_bytes()).get('completed_route') is False:
                            state='TIME_LIMIT'
                    items.append(dict(id=p.name,name=('科研单机' if source=='single' else '测区航测')+' · '+p.name,
                                      source=source,mode='legacy',state=state,created=path.stat().st_mtime,
                                      effective=(p/'effective_config.json').exists(),last=stat.get('time_s')))
                except Exception as e:
                    errors.append(p.name+' · '+str(e))
        import workbench_library
        folders=workbench_library.enrich(self,items)
        with connection(self.path,True) as db:
            deleted=dict(db.execute('SELECT id,deleted_at FROM record_trash'))
        trash=[dict(r,deleted_at=deleted[r['id']]) for r in items if r['id'] in deleted]
        return dict(items=sorted((r for r in items if r['id'] not in deleted),key=lambda r:r['created'],reverse=True),
                    trash=sorted(trash,key=lambda r:r['deleted_at'],reverse=True),errors=errors,folders=folders)

    def schedule(self):
        while True:
            self.wake.wait(1)
            self.wake.clear()
            try:
                with connection(self.path) as db:
                    row=db.execute("""SELECT f.* FROM quick_queue AS q JOIN flights AS f ON f.id=q.flight
                                      WHERE f.state='queued' ORDER BY q.turn LIMIT 1""").fetchone()
                    if not row:
                        continue
                    db.execute('BEGIN IMMEDIATE')
                    if not db.execute("UPDATE flights SET state='preparing' WHERE id=? AND state='queued'",(row['id'],)).rowcount:
                        self.wake.set()
                        continue
                    db.execute('DELETE FROM quick_queue WHERE flight=?',(row['id'],))
                # This FIFO owns one Node worker, independent of research flights.
                try:
                    self.execute(row)
                except Exception as exc:
                    # A pause/stop may interrupt a pipe read. It is a committed
                    # user action, and may already have been followed by resume.
                    with connection(self.path) as db:
                        db.execute("UPDATE flights SET state='failed',error=?,updated=? WHERE id=? AND state IN ('preparing','running')",
                                   (str(exc)[:300],time.time(),row['id']))
                finally:
                    with connection(self.path) as db:
                        db.execute("UPDATE flights SET state='stopped',updated=? WHERE id=? AND state='stopping'",
                                   (time.time(),row['id']))
                    self.wake.set()
            except Exception:
                import traceback
                traceback.print_exc()
                time.sleep(1)

    def execute(self,row):
        fid=row['id']
        config=json.loads(row['config'])
        manifest=json.loads(row['manifest'])
        end=132 if config['mode']=='team' and config['radio'] else 120
        require(self.manifest()['files']==manifest['files'],'模型或资源已变更，请复制后重新预检')
        require(shutil.disk_usage(self.data).free > 60*1024**2,'剩余空间不足，请先腾出空间')
        with self.control:
            with connection(self.path,True) as db:
                if db.execute('SELECT state FROM flights WHERE id=?',(fid,)).fetchone()[0]!='preparing':
                    return
            proc=subprocess.Popen([self.node,str(self.script)],stdin=subprocess.PIPE,stdout=subprocess.PIPE,
                                  creationflags=self.flags)
            self.runner=(fid,proc)
        def exchange(message):
            timer=threading.Timer(20,proc.kill)
            timer.start()
            try:
                proc.stdin.write((dump(message)+'\n').encode())
                proc.stdin.flush()
                data=proc.stdout.readline()
                require(data,'快速计算进程已退出或超时')
                result=json.loads(data)
                require(not result.get('error'), result.get('error'))
                return result
            finally:
                timer.cancel()
        try:
            info=exchange(dict(config=config))
            require(info['runtime']==manifest['runtime'],'计算环境已变化')
            with connection(self.path) as db:
                if row['reference'] is None:
                    require(row['last']==-1,'参考场缺失，已保留历史片段')
                    db.execute("UPDATE flights SET reference=? WHERE id=? AND state='preparing'",
                               (pack(info['reference']),fid))
                else:
                    require(zlib.decompress(row['reference'])==dump(info['reference']).encode(),
                            '参考场复核不一致，已保留历史片段')
            # Reconstruct the private clock and solver state without writing
            # anything to the existing prefix. A mismatch must stop the append.
            last=row['last']
            require(-1<=last<end,'上次记录的时钟异常，已保留历史片段')
            with connection(self.path,True) as db:
                count=db.execute('SELECT count(*) FROM snapshots WHERE flight=?',(fid,)).fetchone()[0]
                require(count==last+1,'已存帧数与时钟不一致，已保留历史片段')
                for t in range(last+1):
                    prior=db.execute('SELECT data FROM snapshots WHERE flight=? AND t=?',(fid,t)).fetchone()
                    require(prior and zlib.decompress(prior[0])==dump(exchange(dict(t=t))).encode(),
                            f'第 {t} 帧复核不一致，已保留历史片段')
            target=time.monotonic()
            t=last+1
            pending=None
            previous_rate=row['rate']
            with connection(self.path) as db:
                while t<=end:
                    state,rate=db.execute('SELECT state,rate FROM flights WHERE id=?',(fid,)).fetchone()
                    if state not in ('preparing','running'):
                        break
                    now=time.monotonic()
                    if rate!=previous_rate:
                        target=now+max(0,target-now)*previous_rate/rate
                        previous_rate=rate
                    if now<target:
                        self.wake.wait(min(.5,target-now))
                        self.wake.clear()
                        continue
                    if pending is None:
                        frame=exchange(dict(t=t))
                        require(frame['t']==t,'执行时钟错误')
                        pending=pack(frame)
                    # Commands and frame commits serialize at this transaction boundary.
                    db.execute('BEGIN IMMEDIATE')
                    current=db.execute('SELECT state,last FROM flights WHERE id=?',(fid,)).fetchone()
                    if current['state'] not in ('preparing','running'):
                        db.rollback()
                        break
                    require(current['last']==t-1,'帧游标不一致，已保留历史片段')
                    db.execute('INSERT INTO snapshots VALUES (?,?,?)',(fid,t,pending))
                    db.execute('UPDATE flights SET state=?,last=?,updated=?,summary=? WHERE id=?',
                               ('completed' if t==end else 'running',t,time.time(),dump(frame['score']),fid))
                    db.commit()
                    pending=None
                    t+=1
                    target=max(time.monotonic(),target+1/rate)
        finally:
            with self.control:
                self.runner=None
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            proc.stdin.close()
            proc.stdout.close()

    def endpoint(self,op,body):
        if op=='folders':
            import workbench_library
            return workbench_library.organize(self,body)
        if op.startswith('library/'):
            import workbench_library
            return workbench_library.endpoints(self.app,op.split('/')[-1],body)
        if op=='capabilities':
            return dict(build=BUILD,quick=bool(self.node),profiles=['preset','single','survey'],
                        free=shutil.disk_usage(self.data).free)
        if op=='online':
            require(re.fullmatch(r'run_[0-9a-f]{12}',body['id']), '单机任务编号无效')
            folder=self.data/'runs'/body['id']/'online_maps'
            if 'step' not in body:
                return dict(steps=sorted(int(p.stem) for p in folder.glob('*.zlib') if re.fullmatch('[0-9]{12}',p.stem)))
            step=int(body['step'])
            row=unpack((folder/('%012d.zlib' % step)).read_bytes())
            require(row['step']==step,'地图步号不符')
            return row
        if op=='catalog':
            return self.catalog()
        if op=='preflight':
            return self.preflight(body)
        if op=='runs':
            return self.start(body)
        if op=='commands':
            return self.command(body)
        if op=='read':
            return self.read(body)
        raise ValueError('未知实验接口')

