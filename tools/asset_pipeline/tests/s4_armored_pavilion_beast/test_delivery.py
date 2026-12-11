"""驮亭角兽本地交付门槛，校验组装、4K、档位和实拍指纹。"""

import hashlib
import json
from pathlib import Path
import struct
import unittest

ROOT = Path(__file__).resolve().parents[4]
AREA = ROOT / 'assets/production/s4_batch3_mulan/beasts/armored-pavilion-beast'
PACK = AREA / 'finished-local-v1'
LEVELS = ('LOD0', 'LOD1', 'LOD2')
MOVES = ('run', 'turn', 'hit')


def glb(path):
    payload = path.read_bytes()
    magic, version, length, size, kind = struct.unpack_from('<4sIII4s', payload)
    if (magic, version, length, kind) != (b'glTF', 2, len(payload), b'JSON'):
        raise ValueError(f'{path.name} 的 GLB 文件头无效')
    return json.loads(payload[20:20 + size]), payload[28 + size:]


def base_color(doc, data, name):
    material = next(row for row in doc['materials'] if row['name'] == name)
    index = material['pbrMetallicRoughness']['baseColorTexture']['index']
    view = doc['bufferViews'][doc['images'][doc['textures'][index]['source']]['bufferView']]
    start = view.get('byteOffset', 0)
    return hashlib.sha256(data[start:start + view['byteLength']]).hexdigest()


class DeliveryTests(unittest.TestCase):
    def test_rigid_pavilion_and_original_texture_in_three_decreasing_lods(self):
        self.assertTrue((PACK / 'blender-report.json').exists(), '缺少 Blender 成品回执')
        source, raw = glb(AREA / 'studio-p2-4k/ArmoredPavilionBeast-P2-4K.glb')
        source_map = base_color(source, raw, source['materials'][0]['name'])
        report = json.loads((PACK / 'blender-report.json').read_text())
        triangles = []
        for level in LEVELS:
            path = PACK / f'{level}.glb'
            doc, data = glb(path)
            nodes = doc['nodes']
            names = {node['name']: i for i, node in enumerate(nodes)}
            self.assertIn(names['Pavilion'], nodes[names['PavilionSocket']]['children'])
            self.assertIn(names['PavilionSocket'], nodes[names['Trunk']]['children'])
            self.assertNotIn('skin', nodes[names['Pavilion']])
            self.assertEqual({clip['name'] for clip in doc['animations']}, set(MOVES))
            self.assertEqual(base_color(doc, data, 'Beast_Studio_4K'), source_map)
            row = report['levels'][level]
            self.assertEqual(row['sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(row['body_topology']['status'], 'PASS')
            self.assertEqual(row['pavilion_open_edges'], 0)
            triangles.append(row['body_triangles'] + row['pavilion_triangles'])
        self.assertGreater(triangles[0], triangles[1])
        self.assertGreater(triangles[1], triangles[2])


if __name__ == '__main__':
    unittest.main()
