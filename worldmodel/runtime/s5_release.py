"""检查 Unity 离线包中的 S5-4 验收回执和实际权重。"""

import json
from hashlib import file_digest


ACCEPTANCE_CHECKS = frozenset({
    "candidate_binding", "frozen_exams", "data_isolation", "total_parameters", "weight_size",
    "step_activation", "routing", "main_loop_p99", "conservation", "burn_return", "cold_pond",
})
_CLUSTERS = tuple("GABCDT")
M1_TERRAIN_FILE = "m1-layout-g.safetensors"
M1_TERRAIN_SHA256 = "433a64861812ba944cf633d731f201c09385a3c666d309f0a3cb4d3d94c74d02"


def verify_m1_terrain(path):
    with path.open("rb") as source:
        digest = file_digest(source, "sha256").hexdigest()
    if digest != M1_TERRAIN_SHA256:
        raise ValueError("M1 第八组的原始碰撞地图权重指纹不符")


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
