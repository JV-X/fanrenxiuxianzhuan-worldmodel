"""构建、复跑驮亭角兽独立 Metal 后台验收。"""

import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[4]
TOOLS = Path(__file__).resolve().parent
SOURCE = ROOT / 'unity-client'
AREA = ROOT / 'assets/production/s4_batch3_mulan/beasts/armored-pavilion-beast'
NAMES = ('LOD0', 'LOD1', 'LOD2')
BUNDLE = 'PavilionBeast.app'


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def contract(pack):
    report = json.loads((pack / 'blender-report.json').read_text())
    files, digests, bones = [], [], []
    for name in NAMES:
        row = report['levels'][name]
        file = f'{name}.glb'
        if row['file'] != file or row['sha256'] != sha(pack / file):
            raise ValueError(f'{name} 与 Blender 成品回执不符。')
        files.append(file)
        digests.append(row['sha256'])
        bones.append(len(row['bones']))
    return {'files': files, 'sha256': digests, 'bones': bones}


def build(pack, project, review, manifest):
    lab = project / 'Assets/PavilionBeast'
    editor = project / 'Assets/Editor'
    lab.mkdir(parents=True, exist_ok=True)
    editor.mkdir(parents=True, exist_ok=True)
    for relative in ('Packages', 'ProjectSettings', 'Assets/Settings'):
        subprocess.run(['rsync', '-a', '--exclude', 'PackageManagerSettings.asset',
                        f'{SOURCE / relative}/', f'{project / relative}/'], check=True)
    shutil.copy2(SOURCE / 'Assets/Settings.meta', project / 'Assets/Settings.meta')
    shutil.copy2(TOOLS / 'PavilionBeastBuild.cs', editor)
    shutil.copy2(TOOLS / 'PavilionBeastTrial.cs', lab)
    for pattern in ('S4Beast*', 'S0MoJiaoMotion.cs*', 'S0Ragdoll.cs*'):
        for path in (SOURCE / 'Assets/Scripts').glob(pattern):
            shutil.copy2(path, lab)
    for file, digest in zip(manifest['files'], manifest['sha256'], strict=True):
        shutil.copy2(pack / file, lab / file)
        if sha(lab / file) != digest:
            raise ValueError(f'{file} 在准备构建时已改变。')
    inputs = json.dumps(manifest, ensure_ascii=False, indent=2) + '\n'
    (lab / 'inputs.json').write_text(inputs)
    log = review / 'unity-editor.log'
    try:
        subprocess.run(['unity', 'run', str(project), '--timeout', '600', '--log-file', str(log),
                        '--no-tail', '--', '-nographics', '-job-worker-count', '2', '-executeMethod',
                        'PavilionBeastBuild.Build', '-beastApp', str(project.parent / BUNDLE)], check=True)
    finally:
        if log.exists():
            log.write_bytes(re.sub(rb'(?mi)(^-accessToken\r?\n)[^\r\n]+', rb'\g<1>[redacted]', log.read_bytes()))
    (project.parent / 'build-receipt.json').write_text(json.dumps({
        'inputs': manifest, 'player_sha256': sha(executable(project)),
    }, ensure_ascii=False, indent=2) + '\n')


def executable(project):
    return project.parent / BUNDLE / 'Contents/MacOS/PavilionBeast'


def play(project, review, manifest):
    receipt = json.loads((project.parent / 'build-receipt.json').read_text())
    player = executable(project)
    if manifest != receipt['inputs'] or sha(player) != receipt['player_sha256']:
        raise ValueError('独立 Player 与本轮三档指纹不符。')
    report = review / 'unity-report.json'
    report.unlink(missing_ok=True)
    for capture in review.glob('LOD[0-2]-*.png'):
        capture.unlink()
    result = subprocess.run([str(player), '-batchmode', '-force-metal', '-job-worker-count', '2',
                             '-logFile', str(review / 'unity-player.log'), '-beastOutput', str(review)], timeout=230)
    if not report.is_file():
        raise ValueError(f'Player 未写回执，退出码 {result.returncode}。')
    verdict = json.loads(report.read_text())
    if result.returncode or verdict['status'] != 'PASS':
        raise ValueError(verdict['failure'] or f'Player 退出码 {result.returncode}。')
    if (json.loads(verdict['inputText']) != manifest or verdict['graphics'] != 'Metal' or not verdict['batchMode']
            or not verdict['standalone'] or [row['name'] for row in verdict['levels']] != list(NAMES)
            or [row['sha256'] for row in verdict['levels']] != manifest['sha256']):
        raise ValueError('Metal 回执的本地运行状态或模型指纹无效。')
    images = [review / filename for level in verdict['levels'] for row in level['visibility']
              for filename in (row['file'], row['file'].replace('.png', '-without-pavilion.png'))]
    if len(images) != 54 or not all(path.stat().st_size > 10240 for path in images):
        raise ValueError('Metal 实拍有缺失或内容不完整。')
    summary = {
        'player_sha256': sha(player), 'report_sha256': sha(report), 'captures_sha256': {path.name: sha(path) for path in images}
    }
    (review / 'run-receipt.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n')
    print(f'三档驮亭角兽通过独立后台 Metal 验收。{report}')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('build', 'play', 'both'))
    parser.add_argument('--pack', type=Path, default=AREA / 'finished-local-v1')
    args = parser.parse_args()
    pack = args.pack.resolve()
    if pack.parent != AREA or not pack.name.startswith('finished-local-'):
        parser.error('素材包须在本地驮亭角兽目录。')
    review = pack / 'metal-review'
    review.mkdir(exist_ok=True)
    project = pack / 'metal-build/UnityCheck'
    lock = pack / '.metal-review-lock'
    try:
        lock.mkdir()
    except FileExistsError:
        parser.exit(1, f'此素材包已有另一个独立验收进程。{lock}\n')
    try:
        manifest = contract(pack)
        if args.phase in ('build', 'both'):
            build(pack, project, review, manifest)
        if args.phase in ('play', 'both'):
            play(project, review, manifest)
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
        parser.exit(1, f'驮亭角兽验收失败。{error}\n')
    finally:
        lock.rmdir()


if __name__ == '__main__':
    main()
