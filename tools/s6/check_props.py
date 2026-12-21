"""核对 Unity 导入后的 17 件道具与场景件，允许共享贴图拆包及缓冲重排。"""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack_from

from tools.s5.s4_library_handoff import BASELINE


def signature(path, expected=None):
    raw = path.read_bytes()
    if expected and sha256(raw).hexdigest() != expected:
        raise ValueError(f'交接原件摘要不符 {path}')
    magic, version, size, length, tag = unpack_from('<4sIII4s', raw)
    if (magic, version, size, tag) != (b'glTF', 2, len(raw), b'JSON'):
        raise ValueError(f'模型头损坏 {path}')
    model = json.loads(raw[20:20+length])
    binary = memoryview(raw)[28+length:]
    views = model.pop('bufferViews')
    model.pop('buffers')

    def buffer(index):
        view = views[index]
        start = view.get('byteOffset', 0)
        data = binary[start:start+view['byteLength']]
        if len(data) != view['byteLength']:
            raise ValueError(f'模型缓冲截断 {path}')
        return sha256(data).hexdigest()

    images = model.pop('images', [])
    for texture in model.get('textures', []):
        image = images[texture['source']]
        if 'uri' in image:
            texture['source'] = sha256((path.parent / image['uri']).read_bytes()).hexdigest()
        else:
            texture['source'] = buffer(image['bufferView'])
    for accessor in model.get('accessors', []):
        # GL_FLOAT 边界按原组件精度比较，顶点、索引及纹理仍逐字节核对。
        if accessor['componentType'] == 5126:
            for field in ('min', 'max'):
                if field in accessor:
                    accessor[field] = [pack('<f', x) for x in accessor[field]]
        index = accessor['bufferView']
        accessor['bufferView'] = (buffer(index), views[index].get('byteStride'))
    return model


def review(manifest, project, source):
    props = json.loads(manifest.read_bytes())['props']
    root = project / 'Assets/S3Generated/S5/Resources/S5Library'
    results = {}
    for name, levels in props.items():
        results[name] = []
        for level in levels:
            original = signature(source / level['file'], level['sha256'])
            imported = signature(root / level['file'].lower())
            results[name].append(sorted(k for k in original.keys() | imported.keys()
                                        if original.get(k) != imported.get(k)))
    passed = len(results) == 17 and all(len(rows) == 3 and not any(rows) for rows in results.values())
    return {'passed': passed, 'differences': results}


if __name__ == '__main__':
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('project', type=Path)
    parser.add_argument('--source', type=Path, default=BASELINE)
    args = parser.parse_args()
    result = review(args.manifest, args.project, args.source)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    raise SystemExit(int(not result['passed']))
