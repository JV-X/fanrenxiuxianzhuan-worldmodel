import hashlib
import json
import struct
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
OUTPUT = ROOT / 'assets/production/s4_batch2_xinghai/landmarks/outer-sea-transport'
HALL_ID = 'outer-sea-transport-hall-ep121'
DAIS_ID = 'outer-sea-transport-dais-ep121'


def gltf_document(path):
    with path.open('rb') as stream:
        magic, version, size, length, kind = struct.unpack('<4sIII4s', stream.read(20))
        assert (magic, version, size, kind) == (b'glTF', 2, path.stat().st_size, b'JSON')
        return json.loads(stream.read(length))


def check_scene(output):
    manifest_file = output / 'manifest.json'
    assert manifest_file.is_file(), '缺少外海传送厅产物清单'
    manifest = json.loads(manifest_file.read_text())
    assert manifest['asset_id'] == HALL_ID
    model = output / manifest['file']
    assert hashlib.sha256(model.read_bytes()).hexdigest() == manifest['sha256']
    gltf = gltf_document(model)
    nodes = {node['name']: node for node in gltf['nodes']}
    assert {'HallStart', 'DaisPlacement', 'ArrivalLanding', 'ArrivalExit', 'HallView', 'ArrivalView'} <= nodes.keys()
    assert 'mesh' not in nodes['ArrivalLanding']
    assert nodes['ArrivalLanding']['translation'][0] < -30
    assert nodes['ArrivalExit']['translation'][2] > nodes['ArrivalLanding']['translation'][2] + 4
    solid = {name for name, node in nodes.items() if name.startswith('Solid_') and 'mesh' in node}
    assert {'Solid_EntryFloor', 'Solid_HallFloor', 'Solid_DaisApproach', 'Solid_ArrivalCourt', 'Solid_ArrivalPath'} <= solid
    assert len(solid & {f'Solid_HallStep_{index:02}' for index in range(6)}) == 6
    assert sum(name.startswith('Solid_DaisStep_') for name in solid) == 3
    assert sum(name.startswith('StationAxis_') for name in nodes) >= 4
    assert 'Jade inlays' in {material['name'] for material in gltf['materials']}
    assert len(gltf.get('textures', [])) >= 2
    catalog = ROOT / 'assets/catalog/ep001_202'
    for layer in ('references', 'holdout'):
        assert len(manifest[layer]) == 2
        for item in manifest[layer]:
            frame = catalog / layer / HALL_ID / item['file']
            assert hashlib.sha256(frame.read_bytes()).hexdigest() == item['sha256']
    assert set(item['file'] for item in manifest['references']).isdisjoint(
        item['file'] for item in manifest['holdout'])
    props = ROOT / 'assets/production/s4_common_kit/props' / DAIS_ID
    for index, lod in enumerate(manifest['dais_lods']):
        assert lod['file'] == f'LOD{index}.glb'
        assert hashlib.sha256((props / lod['file']).read_bytes()).hexdigest() == lod['sha256']
    assert len(manifest['dais_lods']) == 3


def test_missing_scene_is_reported():
    with TemporaryDirectory() as folder:
        try:
            check_scene(Path(folder))
        except AssertionError as failure:
            assert '缺少外海传送厅产物清单' in str(failure)
        else:
            raise AssertionError('缺少产物时通过了验收')


if __name__ == '__main__':
    check_scene(OUTPUT)
    print('传送厅 GLB、楼梯及落脚路线挂点、三档阵台与正式留验指纹通过。')
