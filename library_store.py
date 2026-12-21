"""SQLite resource catalog and recoverable, workspace-local deletions."""
import json
import time

from quick_service import connection, require

SCHEMA = """
CREATE TABLE IF NOT EXISTS resources(
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL,
    metadata TEXT NOT NULL, updated REAL NOT NULL, deleted_at REAL
);
CREATE INDEX IF NOT EXISTS resource_kind ON resources(kind,deleted_at);
CREATE TABLE IF NOT EXISTS record_trash(id TEXT PRIMARY KEY, deleted_at REAL NOT NULL);
"""
FINISHED = {'completed','complete','failed','partial','time_limit','interrupted','stopped','cancelled','canceled','finished'}


def synchronize(service, assets):
    # Import legacy manifests and new uploads. Keep large grids and original files on disk.
    rows = [(a['id'],a['kind'],a['name'],json.dumps({k:v for k,v in a.items() if k!='preview'},
             ensure_ascii=False,sort_keys=True),time.time()) for a in assets if a['kind'] in ('terrain','vehicle','ores')]
    with connection(service.path) as db:
        db.executemany("""INSERT INTO resources(id,kind,name,metadata,updated) VALUES(?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,name=excluded.name,
            metadata=excluded.metadata,updated=excluded.updated WHERE resources.metadata<>excluded.metadata""", rows)
        deleted = dict(db.execute('SELECT id,deleted_at FROM resources WHERE deleted_at IS NOT NULL'))
    for a in assets:
        if a['id'] in deleted:
            a['deleted_at'] = deleted[a['id']]
    return assets


def recycle(service, body, get_assets):
    action, scope, ids = (body.get(k) for k in ('action','scope','ids'))
    require(action in ('delete','restore') and scope in ('record','resource'),'操作无效')
    require(isinstance(ids,list) and 0<len(ids)<=2000 and all(isinstance(k,str) for k in ids)
            and len(ids)==len(set(ids)), '请选择有效记录')
    deleting = action=='delete'
    if scope=='resource':
        assets = {a['id']:a for a in get_assets() if a['kind'] in ('terrain','vehicle','ores')}
        require(all(k in assets for k in ids),'资源不存在，请刷新')
    else:
        records = {r['id']:r for r in service.catalog()['items' if deleting else 'trash']}
        require(all(k in records for k in ids),'实验列表已变更，请刷新')
        if deleting:
            require(all(str(records[k]['state']).lower() in FINISHED for k in ids),
                    '只能删除已结束的实验，请等待任务完成')
    stamp = time.time()
    with connection(service.path) as db:
        db.execute('BEGIN IMMEDIATE')
        for key in ids:
            if scope=='resource':
                result = db.execute('UPDATE resources SET deleted_at=? WHERE id=? AND (deleted_at IS NULL)=?',
                                    (stamp if deleting else None,key,int(deleting)))
            elif deleting:
                result = db.execute('INSERT OR IGNORE INTO record_trash VALUES (?,?)',(key,stamp))
            else:
                result = db.execute('DELETE FROM record_trash WHERE id=?',(key,))
            require(result.rowcount==1,'列表已变更，请刷新')
    return dict(ids=ids,deleted_at=stamp if deleting else None)
