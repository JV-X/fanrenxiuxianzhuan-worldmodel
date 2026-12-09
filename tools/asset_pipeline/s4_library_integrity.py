"""复核 S4 群演、四态件与法宝的本地模型和 Unity 交接指纹。"""

import argparse
import hashlib
import json
from pathlib import Path

from .catalog_s4 import ROOT
from .s4_crowd_mothers import sample_recipes

STATES = {'intact', 'burning', 'fractured', 'burning_fractured'}
LEVELS = ('LOD0', 'LOD1', 'LOD2')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(path):
    with path.open('rb') as source:
        return hashlib.file_digest(source, 'sha256').hexdigest()


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def check_file(root, entry):
    path = (root / entry['file']).resolve(strict=True)
    require(path.is_relative_to(root.resolve()) and path.suffix == '.glb', f'模型路径无效：{path}')
    require(digest(path) == entry['sha256'], f'模型与 Blender 回执指纹不符：{path}')
    return entry['sha256']


def indexed(rows, key, name):
    records = {key(row): row for row in rows}
    require(len(records) == len(rows), f'{name} 存在重复记录。')
    return records


def crowd_motion_samples(variants, *, mother_library):
    if mother_library:
        keys = {recipe.key for recipe in sample_recipes()}
        require(keys <= variants.keys(), '群演母型交接缺少十套指定动作样本。')
    else:
        keys = {asset for asset, variant in variants.items() if variant['pose_check'] is not None}
        require(len(keys) == 5 and len({variants[asset]['recipe']['faction'] for asset in keys}) == 5,
                '群演交接缺少五个门派的动作样本。')
    return {asset: variants[asset]['levels'][0]['sha256'] for asset in sorted(keys)}


def bind_crowd_motion(report, expected, handoff):
    rows = indexed(report['rows'], lambda row: row['asset'], '群演动作样本')
    require(rows.keys() == expected.keys(), 'Unity 动作回执须覆盖指定的全部群演样本。')
    for asset, row in rows.items():
        require(row['sourceSha256'] == expected[asset], f'Unity 动作回执与 Blender 模型指纹不符：{asset}')
    report['blenderReportSha256'] = digest(handoff)
    report['assetSha256s'] = expected


def crowd_landmark_sample(root):
    asset = 'man-lean-huangfeng-oval-1'
    handoff = root / 'crowd-report.json'
    source = read(handoff)
    require(bool(source.get('mother_inputs')), '合体群演须使用写实母型库。')
    variants = indexed(source['variants'], lambda row: row['recipe']['key'], '群演')
    level = variants[asset]['levels'][0]
    require(level['file'] == f'variants/{asset}/LOD0.glb', '合体群演模型路径不符。')
    sha = check_file(root, level)
    player = read(root / 'unity-player-motion-check.json')
    require(player['standalone'] and player['graphics'] == 'Metal' and player['passed'] and player['motionPassed'],
            '合体群演须先通过独立 Metal 动作验收。')
    row = indexed(player['rows'], lambda item: item['asset'], '群演动作样本')[asset]
    require(player['blenderReportSha256'] == digest(handoff) and player['assetSha256s'][asset] == sha
            and row['sourceSha256'] == sha and row['motion']['passed'], '合体群演与独立 Metal 回执指纹不符。')
    return root / level['file'], sha, level['triangles']


def verify_crowd_library(root, variants, *, mother_library=False):
    report = read(root / 'unity-library-check' / 'unity-library-check.json')
    expected_count = len(variants) * len(LEVELS)
    require(report['passed'] and report['tested'] == report['passedCount'] == expected_count
            and report['blenderReportSha256'] == digest(root / 'crowd-report.json'),
            '群演全库基础蒙皮回执未通过或 Blender 交接指纹已变。')
    levels = indexed(report['levels'], lambda level: level['lod'], '群演全库档位')
    require(levels.keys() == set(LEVELS), '群演全库基础蒙皮回执缺少档位。')
    for index, lod in enumerate(LEVELS):
        level = levels[lod]
        rows = indexed(level['rows'], lambda row: row['asset'], f'群演 {lod}')
        require(level['passed'] and level['passedCount'] == len(variants) and rows.keys() == variants.keys(),
                f'群演 {lod} 的 Unity 回执须覆盖每套输入。')
        for asset, row in rows.items():
            source = variants[asset]['levels'][index]
            require(row['passed'] and row['sourceSha256'] == source['sha256']
                    and row['triangles'] == source['triangles'],
                    f'群演 {lod} 的 Unity 回执与 Blender 交接不符：{asset}')
            if mother_library:
                skinned_meshes = row.get('skinnedMeshes', 0)
                require(type(skinned_meshes) is int and 1 <= skinned_meshes <= 6,
                        f'群演 {lod} 的母型蒙皮网格数量无效：{asset}')
                require(row.get('baseMeshFound') and row.get('toesMapped')
                        and row.get('allRequired') and row.get('isHuman') and row.get('isValid'),
                        f'群演 {lod} 的母型主网格或鞋尖映射未通过：{asset}')
    return expected_count


def crowd(root, *, require_library=False):
    handoff = root / 'crowd-report.json'
    report = read(handoff)
    mother_library = bool(report.get('mother_inputs'))
    variants = indexed(report['variants'], lambda variant: variant['recipe']['key'], '群演')
    require(report['count'] == len(variants) == 120, '群演清单应有 120 套。')
    models = {}
    for asset, variant in variants.items():
        levels = variant['levels']
        require([row['file'] for row in levels] == [f'variants/{asset}/{lod}.glb' for lod in LEVELS],
                f'{asset} 的三档文件不齐。')
        for row in levels:
            require(row['topology_ok'] and row['unweighted'] == 0 and row['skin_count'] == 1
                    and all(row['toe_weights'].get(bone, 0) > 0 for bone in ('Left_Toes', 'Right_Toes')),
                    f'{asset} 缺少拓扑或骨骼机检通过记录。')
            check_file(root, row)
        models[asset] = levels[0]['sha256']
    player = read(root / 'unity-player-motion-check.json')
    require(player['standalone'] and player['graphics'] == 'Metal' and player['passed'] and player['motionPassed'],
            '群演独立实机动作未通过。')
    samples = indexed(player['rows'], lambda row: row['asset'], '群演实机')
    if mother_library:
        expected = crowd_motion_samples(variants, mother_library=True)
        require(player.get('blenderReportSha256') == digest(handoff)
                and player.get('assetSha256s') == expected and samples.keys() == expected.keys(),
                '群演实机须覆盖十套母型样本并绑定当前 Blender 交接。')
    else:
        require(len(samples) == 5 and {variants[asset]['recipe']['faction'] for asset in samples} ==
                {variant['recipe']['faction'] for variant in variants.values()}, '群演实机缺少五个门派的样本。')
    require(all(row['motion']['passed'] and row['sourceSha256'] == models[asset] for asset, row in samples.items()),
            '群演实机样本与当前资产不符。')
    results = {'套数': len(variants), '模型档数': sum(len(variant['levels']) for variant in variants.values()),
               '独立包通过样本': len(samples)}
    if require_library:
        results['Unity 基础蒙皮通过档数'] = verify_crowd_library(root, variants, mother_library=mother_library)
    return results


def breakage(root):
    output = root / 'unity-breakage-buildings'
    inputs = output / 'inputs.json'
    player = read(output / 'unity-report.json')
    require(player['standalonePlayer'] and player['graphicsDevice'] == 'Metal' and player['status'] == 'PASS'
            and player['inputSha256'] == digest(inputs), '四态件独立包回执失败或输入指纹变化。')
    expected = {}
    for name in ('rock', 'tree', 'shed', 'pillar'):
        source = root / f'{name}-breakage'
        report = read(source / 'breakage_report.json')
        kind = report['kind']
        for index, states in enumerate((report['states'], *(report['lods'][lod] for lod in LEVELS[1:]))):
            require(set(states) == STATES, f'{kind} 第 {index} 档缺少四态模型。')
            for state, row in states.items():
                expected[kind, state, index] = check_file(source, row)
        expected[kind, 'collision', None] = check_file(source, report['collision'])
    actual = indexed(read(inputs), lambda row: (row['asset'], row['state'], row.get('level')), '四态件实机输入')
    require({key: row['sha256'] for key, row in actual.items()} == expected, '四态件 Blender 和实机版本不符。')
    assets = indexed(player['assets'], lambda row: row['asset'], '四态件实机')
    require(set(assets) == {key[0] for key in expected} and all(row['pass'] for row in assets.values()),
            '实机回执没有覆盖全部四态件。')
    return {'样件': len(assets), '四态外观模型': len(expected) - len(assets), '实体碰撞模型': len(assets)}


def props(root):
    output = root / 'unity-anchor-check-spirit-pouch'
    inputs = output / 'inputs.json'
    checked = read(output / 'unity-prop-anchor-check.json')
    pouches = indexed(checked['spiritPouches'], lambda row: row['lod'], '灵兽袋实机')
    require(pouches.keys() == set(range(len(LEVELS))) and all(row['passed'] for row in pouches.values()),
            '灵兽袋须通过三档放出和重复触发拦截。')
    require(checked['passed'] and checked['manifestSha256'] == digest(inputs), '法宝 Unity 回执失败或输入有变化。')
    manifest = read(inputs)
    def key(row):
        return row['asset'], row['lod']
    unity_inputs = indexed(manifest['models'], key, '法宝 Unity 输入')
    unity_results = indexed(checked['levels'], key, '法宝 Unity 回执')
    models = {}
    for receipt in sorted(root.glob('*/asset_report.json')):
        report = read(receipt)
        asset = report['asset_id']
        require(asset == receipt.parent.name and asset not in models, f'法宝资产编号无效：{receipt}')
        models[asset] = report
    checked_assets = {key[0] for key in unity_inputs}
    require('spirit-pouch' in checked_assets and
            models['spirit-pouch']['shape_provenance'] == ['小说补全', '自由视角补全'],
            '灵兽袋形体必须明确标记小说及自由视角来源。')
    expected = {(asset, index) for asset in checked_assets for index in range(len(LEVELS))}
    require(set(unity_inputs) == set(unity_results) == expected, '法宝 Unity 验收应覆盖每件的三个档位。')
    for asset in sorted(checked_assets):
        report_lods = models[asset]['lods']
        require([lod['file'] for lod in report_lods] == [f'{lod}.glb' for lod in LEVELS], f'{asset} 缺少三档。')
        for index, row in enumerate(report_lods):
            sha = check_file(root / asset, row)
            entry = asset, index
            require(all(result['sourceSha256'] == sha and result['triangles'] == row['triangles']
                        for result in (unity_inputs[entry], unity_results[entry])), f'{asset} 第 {index} 档的 Unity 交接不符。')
    outside = []
    for asset in sorted(models.keys() - checked_assets):
        report = models[asset]
        for row in report.get('lods') or (report,):
            check_file(root / asset, row)
        outside.append(asset)

    formation_id = 'dageng-sword-array-ep159'
    formation = manifest['formationRig']
    anchor = models[formation_id]
    require(formation['path'] == f"Assets/Props/{formation_id}/{anchor['file']}"
            and formation['sourceSha256'] == anchor['sha256'], '大庚剑阵挂点与 Unity 输入不符。')
    formations = indexed(checked['swordFormations'], lambda row: row['lod'], '飞剑实机')
    require(set(formations) == set(range(len(LEVELS))) and all(
        row['instances'] == row['relocatedSwords'] == 72 and row['maximumPlacementErrorM'] < .001
        for row in formations.values()), '大庚剑阵三档须完整驱动 72 柄飞剑。')
    outside.remove(formation_id)
    return {'道具园通过件数': len(checked_assets), '通过档数': len(expected), '飞剑阵挂点': 1,
            '另有模型回执未与道具园绑定': outside}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=ROOT)
    parser.add_argument('--crowd-root', type=Path, help='显式指定待复核群演库目录')
    parser.add_argument('--crowd-library', action='store_true', help='逐档核对群演全库 Unity 基础蒙皮回执')
    parser.add_argument('--spirit-pouch', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    kit = args.root.resolve() / 'assets/production/s4_common_kit'
    crowd_root = args.crowd_root.resolve() if args.crowd_root else kit / 'crowd'
    try:
        results = {'群演': crowd(crowd_root, require_library=args.crowd_library),
                   '四态件': breakage(kit),
                   '法宝': props(kit / 'props')}
    except (KeyError, OSError, TypeError, ValueError) as error:
        parser.exit(1, f'资产交接复核失败：{error}\n')
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
