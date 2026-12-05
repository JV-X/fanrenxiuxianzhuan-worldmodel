"""读取和评分 M1 正式题。读取清单不启动模拟器。"""

from argparse import ArgumentParser
from hashlib import sha256
import json
from math import isfinite
from numbers import Integral, Real
from operator import eq, ge, gt, le, lt
from pathlib import Path

from worldmodel.exams.seeds import SeedPool

MANIFEST_PATH = Path(__file__).with_name('fixtures') / 'manifest.json'
OPERATORS = {'eq': eq, 'ge': ge, 'gt': gt, 'le': le, 'lt': lt}


def load_manifest(path: Path = MANIFEST_PATH) -> dict:
    """先校验原始字节，再返回含题目、输入和判据的清单。"""
    path = Path(path)
    raw = path.read_bytes()
    expected = path.with_suffix('.sha256').read_text(encoding='ascii').strip()
    if sha256(raw).hexdigest() != expected:
        raise ValueError(f'正式题清单 SHA-256 不一致：{path}')
    manifest = json.loads(raw)
    if manifest.get('schema_version') != 1:
        raise ValueError('正式题清单版本无效')
    groups = manifest['groups']
    if [group['id'] for group in groups] != list(range(1, 9)):
        raise ValueError('正式题清单必须按顺序涵盖第 1～8 组')
    seen_ids = set()
    seen_seeds = set()
    seen_layouts = set()
    for group in groups:
        mode = 'offline' if group['id'] < 8 else 'unity'
        if group['mode'] != mode or not group['cases']:
            raise ValueError(f'正式题第 {group["id"]} 组执行方式或题目数量无效')
        for case in group['cases']:
            seed = case['seed']
            if type(seed) is not int or seed >> 61 != SeedPool.FROZEN:
                raise ValueError(f'题目 {case["id"]} 使用了冻结命名空间以外的种子')
            if case['id'] in seen_ids or seed in seen_seeds or case['layout_family'] in seen_layouts:
                raise ValueError(f'题目 {case["id"]} 的编号、种子或布局族重复')
            seen_ids.add(case['id'])
            seen_seeds.add(seed)
            seen_layouts.add(case['layout_family'])
            if mode == 'offline' and (not case['checks'] or any(
                check['op'] not in OPERATORS for check in case['checks']
            )):
                raise ValueError(f'题目 {case["id"]} 没有可执行的判据')
            if mode == 'unity' and not case['steps']:
                raise ValueError(f'题目 {case["id"]} 没有实机操作步骤')
    return manifest


def evaluate_checks(checks: list[dict], metrics: dict) -> list[dict]:
    results = []
    for check in checks:
        actual = metrics.get(check['metric'])
        if type(actual) is not bool:
            if isinstance(actual, Integral):
                actual = int(actual)
            elif isinstance(actual, Real) and isfinite(actual):
                actual = float(actual)
            else:
                actual = None
        expected = check['value']
        # bool 是 int 的子类。要求实际输出 0 时，布尔占位值同样算错。
        if type(expected) is bool:
            comparable = type(actual) is bool and check['op'] == 'eq'
        else:
            comparable = type(actual) in (int, float)
        passed = comparable and bool(OPERATORS[check['op']](actual, expected))
        results.append({**check, 'actual': actual, 'passed': passed})
    return results


def verify_scenarios(manifest: dict) -> None:
    base = Path(__file__).parent
    hashes = manifest['code_hashes']
    files = {path.name for path in base.glob('scenarios*.py')} | {Path(__file__).name}
    if set(hashes) != files:
        raise ValueError('正式题执行脚本清单与实际文件不一致')
    for name, expected in hashes.items():
        if sha256((base / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f'正式题执行脚本 SHA-256 不一致：{name}')


def grade_exam(
    group_ids: set[int] | None = None, *, stages=None, time_skip=None, generator=None,
) -> dict:
    """执行选定的正式题并逐条输出可追溯的结果。"""
    manifest = load_manifest()
    verify_scenarios(manifest)
    from worldmodel.exams.scenarios import run_case
    from worldmodel.exams.scenarios_backend import using_simulator_options

    selected = set(range(1, 9)) if group_ids is None else set(group_ids)
    if not selected or selected - set(range(1, 9)):
        raise ValueError('请选择第 1～8 组考题')
    groups = []
    for group in manifest['groups']:
        if group['id'] not in selected:
            continue
        if group['mode'] == 'unity':
            groups.append({**group, 'status': 'pending_s3'})
            continue
        cases = []
        for case in group['cases']:
            try:
                with using_simulator_options({'stages': stages, 'time_skip': time_skip, 'generator': generator}):
                    metrics = run_case(case)
                checks = evaluate_checks(case['checks'], metrics)
                case_report = {
                    'checks': checks,
                    'critical_errors': sum(check['critical'] for check in checks if not check['passed']),
                    'passed': all(check['passed'] for check in checks),
                }
                if 'evidence' in metrics:
                    case_report['evidence'] = metrics['evidence']
            except Exception as error:
                case_report = {
                    'checks': evaluate_checks(case['checks'], {}),
                    'critical_errors': 1,
                    'passed': False,
                    'execution_error': f'{type(error).__name__}: {error}',
                }
            cases.append({'id': case['id'], 'name': case['name'], **case_report})
        groups.append({
            'id': group['id'], 'name': group['name'], 'mode': group['mode'], 'cases': cases,
            'status': 'passed' if all(case['passed'] for case in cases) else 'failed',
        })
    offline = [case for group in groups if group['mode'] == 'offline' for case in group['cases']]
    passed = sum(case['passed'] for case in offline)
    complete = set(range(1, 8)) <= selected
    return {
        'schema_version': manifest['schema_version'],
        'offline_status': (
            'pending' if not offline else 'passed' if passed == len(offline) else 'failed'
        ),
        'offline_complete': complete,
        'offline_cases': len(offline),
        'passed_cases': passed,
        'pass_rate': passed / len(offline) if offline else None,
        'critical_errors': sum(case['critical_errors'] for case in offline),
        'groups': groups,
    }


def main() -> int:
    parser = ArgumentParser(description='运行 M1 正式冻结考题')
    parser.add_argument('--group', type=int, choices=range(1, 9), action='append', help='只运行指定组，可重复填写')
    parser.add_argument('--output', type=Path, help='将 JSON 报告另存到指定路径')
    args = parser.parse_args()
    try:
        report = grade_exam(None if args.group is None else set(args.group))
    except (OSError, ValueError) as error:
        parser.exit(2, f'{error}\n')
    output = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output is not None:
        args.output.write_text(output + '\n', encoding='utf-8')
    print(output)
    return int(report['offline_status'] == 'failed')


if __name__ == '__main__':
    raise SystemExit(main())
