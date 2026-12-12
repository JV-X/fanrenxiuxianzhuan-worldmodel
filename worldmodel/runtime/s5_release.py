"""检查 Unity 离线包中的 S5-4 验收回执和实际权重。"""

import json


ACCEPTANCE_CHECKS = frozenset({
    "candidate_binding", "frozen_exams", "data_isolation", "total_parameters", "weight_size",
    "step_activation", "routing", "main_loop_p99", "conservation", "burn_return", "cold_pond",
})
_CLUSTERS = tuple("GABCDT")


def parse_acceptance(raw):
    report = json.loads(raw)
    checks = report.get("candidate") if isinstance(report, dict) else None
    if (not isinstance(checks, dict) or checks.keys() != ACCEPTANCE_CHECKS
            or (report.get("stage"), report.get("mode"), report.get("status")) != ("S5-4", "candidate", "passed")
            or any(not isinstance(check, dict) or check.get("status") != "passed" for check in checks.values())):
        raise ValueError("M2 离线包需要 S5-4 的 11 项通过回执")
    if checks["main_loop_p99"].get("realtime") is not True:
        raise ValueError("M2 离线包的 S5-4 回执须通过真实 24 Hz 主循环测量")
    checksums = checks["candidate_binding"].get("checksums")
    if not isinstance(checksums, dict) or checksums.keys() != set(_CLUSTERS):
        raise ValueError("S5-4 回执未绑定六簇权重")
    for cluster in _CLUSTERS:
        value = checksums[cluster]
        digest = value.get("sha256") if isinstance(value, dict) else None
        if (not isinstance(digest, str) or len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest)
                or type(value.get("bytes")) is not int or value["bytes"] <= 0):
            raise ValueError(f"S5-4 回执中的权重指纹无效（{cluster}）")
    return checksums


def accepted_weights(path):
    return parse_acceptance(path.read_bytes())


def verify_loaded_weights(expected, actual):
    for cluster in _CLUSTERS:
        received = actual.get(cluster, {})
        if any(expected[cluster][key] != received.get(key) for key in ("sha256", "bytes")):
            raise ValueError(f"离线候选实际权重与 S5-4 回执不符（{cluster}）")
