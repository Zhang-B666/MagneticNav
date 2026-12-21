"""Build local static assets; retained original algorithms are read-only."""
from pathlib import Path
import json, urllib.request
ROOT=Path(__file__).resolve().parent
VIS=ROOT/'runtime_sources'/'build_inputs'
DIST=ROOT/'dist';(DIST/'vendor/utils').mkdir(parents=True,exist_ok=True)
old=(VIS/'aeromag-volume-workspace.html').read_text(encoding='utf-8');data,_=json.JSONDecoder().raw_decode(old.split('data=',1)[1]);(DIST/'display-data.json').write_text(json.dumps(data,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
files={'three.module.js':'build/three.module.js','TransformControls.js':'examples/jsm/controls/TransformControls.js','GLTFLoader.js':'examples/jsm/loaders/GLTFLoader.js','utils/BufferGeometryUtils.js':'examples/jsm/utils/BufferGeometryUtils.js','LICENSE':'LICENSE'}
for target,source in files.items():
    p=DIST/'vendor'/target
    if not p.exists():
        with urllib.request.urlopen('https://cdn.jsdelivr.net/npm/three@0.160.1/'+source,timeout=45) as r:p.write_bytes(r.read())
# GLTFLoader's relative dependency is mapped to the retained local vendor tree.
p=DIST/'vendor/GLTFLoader.js';p.write_text(p.read_text(encoding='utf-8').replace('../utils/BufferGeometryUtils.js','./utils/BufferGeometryUtils.js'),encoding='utf-8')
s=(DIST/'renderer.js').read_text(encoding='utf-8')
(DIST/'app.js').write_text((ROOT/'app-head.js').read_text(encoding='utf-8')+'\n'+s+'\n'+(ROOT/'app-editor.js').read_text(encoding='utf-8'),encoding='utf-8')
print('Local assets ready:',DIST)
