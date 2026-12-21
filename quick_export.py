"""Portable r8 archive. No local paths, controller credentials or external requests."""
import hashlib
import io
import json
import zipfile

from quick_service import ACTIVE, dump, require


def archive(service, fid):
    run = service.read({'id': fid})
    require(run['source']=='quick' and run['state'] not in ACTIVE and run['frames'], '请先完成实验归档')
    run.pop('control', None)
    metadata = {k:v for k,v in run.items() if k not in ('frames','reference')}
    package = io.BytesIO()
    entries = {}
    with zipfile.ZipFile(package,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=2) as z:
        def add(name, data):
            entries[name] = {'bytes':len(data),'sha256':hashlib.sha256(data).hexdigest()}
            z.writestr(name, data)
        add('run.json', dump(metadata).encode())
        add('reference.json', dump(run['reference']).encode())
        # JSON lines in temporal order. Map buffers are little-endian 81x81 float32.
        add('frames.jsonl', b''.join((dump(frame)+'\n').encode() for frame in run['frames']))
        site = service.app.ROOT/'dist/mission/site.json'
        raw = site.read_bytes()
        same = hashlib.sha256(raw).hexdigest()==run['manifest']['files']['site.json']
        if same:
            add('site.json',raw)
        index = dict(format='aeromag/quick-1',run_id=fid,
                     field='base64, float32 LE, 81 x 81, south to north rows, west to east columns',
                     measurement='relative vertical anomaly',scale=1.5372345447540283,
                     samples='sample key = 121 * zero-based aircraft index + sample second',
                     pairing='maximize pair count, then minimize sum of horizontal distances in meters',
                     limits='Recorded maps only. External 3D textures and solver runtime excluded.',
                     site_included=same,files=entries)
        # A compact read-only viewer. User-supplied strings remain data, never markup.
        template=(service.app.ROOT/'quick_review.html').read_text(encoding='utf-8')
        data=dump(run).replace('<',r'\u003c')
        add('review.html',template.replace('/*RUN_DATA*/',data).encode())
        z.writestr('manifest.json',json.dumps(index,indent=2,ensure_ascii=False).encode())
    return package.getvalue()

