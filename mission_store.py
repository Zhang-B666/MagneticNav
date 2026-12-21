"""Append-only local survey sessions and one-second measurement snapshots."""
import base64
import contextlib
import json
import math
import re
import sqlite3
import time
import uuid
import zlib

SCHEMA = """
CREATE TABLE IF NOT EXISTS missions(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
 mode TEXT NOT NULL, config TEXT NOT NULL, state TEXT NOT NULL, last INTEGER NOT NULL,
 summary TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS frames(
 mission TEXT REFERENCES missions(id), second INTEGER, payload BLOB NOT NULL,
 PRIMARY KEY (mission,second));
CREATE INDEX IF NOT EXISTS mission_date ON missions(created DESC);
"""

def encode(o):
    return json.dumps(o, allow_nan=False, ensure_ascii=False, separators=(',',':'))

def check(ok, reason):
    if not ok:
        raise ValueError(reason)

def validate(c):
    check(c['mode'] in ('solo','team') and c['lane'] in (0,1,2), '无效机型或测线')
    check(12 <= c['height'] <= 24 and isinstance(c['radio'],bool), '飞行参数错误')
    check(len(c['ores'])==4, '场景需保留四个矿体槽位')
    for o in c['ores']:
        check(type(o['shape']) is int and 0<=o['shape']<=3, '矿体形态无效')
        check(-78<=o['x']<=78 and -78<=o['y']<=78 and 0<o['depth']<=65, '矿体坐标越界')
        check(0<=o['gain']<=3 and -180<=o['yaw']<=180, '磁矩或方位无效')
        check(all(.25<=o[k]<=2 for k in ('sx','sy','sz')), '缩放系数越界')

def frame_info(f, mode):
    check(type(f['t']) is int and 0<=f['t']<=132,'记录时刻错误')
    check(len(base64.b64decode(f['field'],validate=True))==81*81*4,'磁图尺寸错误')
    n=1 if mode=='solo' else 3
    check(len(f['planes'])==n, '飞机数量有误')
    for p in f['planes']:
        check(len(p['pose'])==7 and len(p['probes'])==4, '探头或姿态字段错误')
        check(all(math.isfinite(v) for v in p['pose']+p['probes']+[p['distance']]),'数值错误')
    payload=encode(f).encode()
    check(len(payload)<=90000,'单帧数据过大')
    return zlib.compress(payload,2)

def endpoint(root,op,data):
    with contextlib.closing(sqlite3.connect(root/'missions.sqlite3',timeout=10)) as db, db:
        db.row_factory=sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript(SCHEMA)
        if op=='list':
            return [dict(r,summary=json.loads(r['summary'])) for r in db.execute(
              'SELECT id,name,mode,created,updated,state,last,summary FROM missions ORDER BY created DESC')]
        now=time.time()
        if op=='start':
            c=data['config']
            validate(c)
            name=str(data['name']).strip()[:70]
            check(name and len(encode(c))<24000, '请填写实验名称或检查参数')
            key='fly_'+uuid.uuid4().hex
            first=data['first']
            check(first['t']==0,'缺少起始帧')
            db.execute('INSERT INTO missions VALUES(?,?,?,?,?,?,?,?,?)',
                       (key,name,now,now,c['mode'],encode(c),'partial',0,encode(first['score'])))
            db.execute('INSERT INTO frames VALUES(?,?,?)',(key,0,frame_info(first,c['mode'])))
            return dict(id=key,last=0)
        key=data['id']
        check(re.fullmatch('fly_[0-9a-f]{32}',key),'无效实验编号')
        db.execute('BEGIN IMMEDIATE' if op=='append' else 'BEGIN')
        row=db.execute('SELECT * FROM missions WHERE id=?',(key,)).fetchone()
        check(row,'实验不存在')
        if op=='read':
            frames=[json.loads(zlib.decompress(r[0])) for r in db.execute(
                'SELECT payload FROM frames WHERE mission=? ORDER BY second',(key,))]
            check(len(frames)==row['last']+1,'存档不完整')
            return dict(id=key,name=row['name'],config=json.loads(row['config']),state=row['state'],frames=frames)
        if op=='append':
            check(row['state']=='partial','已归档的飞行只允许回放')
            state=data['state']
            check(state in ('partial','completed','stopped'),'未知状态')
            last,summary=row['last'],row['summary']
            for f in data['frames']:
                if f['t']<=last:
                    continue  # idempotent retry after an interrupted response
                check(f['t']==last+1,'时间轴不连续')
                db.execute('INSERT INTO frames VALUES(?,?,?)',(key,f['t'],frame_info(f,row['mode'])))
                last=f['t']
                summary=encode(f['score'])
            config=json.loads(row['config'])
            end=132 if config['mode']=='team' and config['radio'] else 120
            check(last<=end and (state!='completed' or last==end),'采集尚未结束')
            db.execute('UPDATE missions SET updated=?,last=?,state=?,summary=? WHERE id=?',
                       (now,last,state,summary,key))
            return dict(id=key,last=last,state=state)
        raise ValueError('不存在的飞行记录操作')
