"""Read the terrain audit and verify render work has left its scene inputs intact."""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
AUDIT = ROOT / 'output/r21_pause/terrain_audit/terrain.json'
DATA = ROOT / 'user_workspace'


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def check():
    records = json.loads(AUDIT.read_bytes())['records']
    result = {}
    for asset, record in records.items():
        if record['deleted']:
            continue
        scene = json.loads((DATA / 'world_cache' / record['scene_file']).read_bytes())
        # Same version and canonical input order as the audited geometry builder.
        model = (8, record['bounds_enu_m'], {k: v for k, v in scene.items() if k != 'revision'})
        key = digest(json.dumps(model, sort_keys=True, allow_nan=False, separators=(',', ':')).encode())
        if key != scene['revision'] or key != record['revision']:
            raise ValueError(f'Changed since the terrain audit: {asset}')
        verified = {}
        for field in ('terrain', 'mask', 'terrainGuardKey'):
            block = scene.get(field)
            if not block and field == 'terrainGuardKey':
                continue
            if digest((DATA / 'relief' / (block + '.bin')).read_bytes()) != block:
                raise ValueError(f'Unexpected content for {asset}/{field}')
            verified[field] = block
        result[asset] = dict(revision=key, verified=verified)
    if not result:
        raise ValueError('No active records in the baseline audit')
    return result


if __name__ == '__main__':
    print(json.dumps(check(), indent=2))
