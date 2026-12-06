"""从 Safetensors 文件注册 S2 候选。"""

import json
from pathlib import Path


def register_checkpoints(specifications, initial=None, *, device="cpu"):
    backends = {stage: dict(operators) for stage, operators in (initial or {}).items()}
    for spec in specifications:
        try:
            public, filename = spec.split("=", 1)
            stage, name = public.split(":", 1)
            if stage != "C" or not name or name == "reference":
                raise ValueError("当前权重格式支持 C 阶段，候选名称不能是 reference")
            operators = backends.setdefault(stage, {})
            if name in operators:
                raise ValueError("同阶段后端名称重复")
            import mlx.core as mx

            operators[name] = _load_matter(Path(filename), getattr(mx, device))
        except (ImportError, AttributeError, KeyError, OSError, ValueError, RuntimeError) as error:
            raise ValueError(f"无法加载候选权重 {spec!r}（{error}）") from error
    return backends

def _load_matter(path, device):
    from worldmodel.ml.model_stage_c import ContactModel, StageCContact

    if path.suffix != ".json":
        return StageCContact(ContactModel.load(path, device=device))
    bundle = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(bundle, dict) or bundle.get("format") != "s2-stage-c-bundle-v1"
            or set(bundle) - {"format", "contact", "transfer", "wet_heat"}):
        raise ValueError("阶段 C 模型组清单格式错误")
    if not isinstance(bundle.get("contact"), str) or not bundle["contact"]:
        raise ValueError("阶段 C 模型组缺少接触模型路径")

    def component_path(key):
        value = bundle[key]
        if not isinstance(value, str) or not value:
            raise ValueError(f"阶段 C 模型组路径无效：{key}")
        return path.parent / value

    components = {}
    if "transfer" in bundle:
        from worldmodel.ml.heat_transfer import HeatTransfer

        components["transfer"] = HeatTransfer.load(component_path("transfer"))
    if "wet_heat" in bundle:
        from worldmodel.ml.wet_heat import WetHeatModel

        components["wet_heat"] = WetHeatModel.load(component_path("wet_heat"))
    return StageCContact(ContactModel.load(component_path("contact"), device=device), **components)
