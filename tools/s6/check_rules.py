"""把六簇考卷与两端第八组回执逐项关联到 S6 核对表。"""
import argparse
import json
from pathlib import Path

from tools.s5.check_playthrough import verify

TABLE = Path(__file__).resolve().parents[2] / 'docs/plans/S6-世界规则与试玩核对表.md'


def review(root):
    exam = json.loads((root / 'exams.json').read_bytes())
    cases = {}
    for group in exam['m1']['groups'] + exam['m2']['papers']:
        for index, case in enumerate(group['cases'], 1):
            key = f"{group['id']}.{index}" if 'mode' in group else case['id']
            if key in cases:
                raise ValueError(f'考题编号重复 {key}')
            cases[key] = {'id': case['id'], 'passed': case['passed'] and not case['critical_errors'],
                          'checks': len(case['checks'])}
    total = sum(case['checks'] for case in cases.values())
    clients = {}
    for client in ('editor', 'player'):
        verify(root / f'{client}8', client, False)
        clients[client] = True
    cases['8.1'] = {'passed': all(clients.values()), 'clients': clients}
    rules = {}
    for row in TABLE.read_text().splitlines():
        if not row.startswith(('| M1 R', '| M2 R')):
            continue
        name, _, ids = (cell.strip() for cell in row.split('|')[1:4])
        related = {key: cases[key] for key in ids.split('、')}
        if name in rules:
            raise ValueError(f'规则编号重复 {name}')
        rules[name] = {'passed': all(case['passed'] for case in related.values()), 'cases': related}
    passed = (exam['status'] == 'passed' and total == 1198 and len(cases) == 183
              and len(rules) == 198 and all(r['passed'] for r in rules.values())
              and all(c['passed'] for c in cases.values()))
    return {'passed': passed, 'checks': total, 'rules': rules, 'clients': clients}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path)
    report = review(parser.parse_args().directory)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    raise SystemExit(int(not report['passed']))
