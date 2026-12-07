"""从 Safetensors 文件注册 S2 候选。"""

import json
from importlib import import_module
from pathlib import Path


_LEARNED_BACKENDS = {
    "A": ("model_stage_a", "StageAModel"),
    "B": ("model_stage_b", "StageB"),
    "G": ("model_chunk_g", "ChunkGenerator"),
    "T": ("model_timeskip_t", "TimeSkipModel"),
}


def register_checkpoints(specifications, initial=None, *, device="cpu", environment_device=None):
    backends = {stage: dict(operators) for stage, operators in (initial or {}).items()}
    for spec in specifications:
        try:
            public, filename = spec.split("=", 1)
            stage, name = public.split(":", 1)
            if stage not in _LEARNED_BACKENDS and stage != "C":
                raise ValueError("候选阶段必须是 A、B、C、G 或 T")
            if not name or name == "reference":
                raise ValueError("候选名称不能为空或 reference")
            operators = backends.setdefault(stage, {})
            if name in operators:
                raise ValueError("同阶段后端名称重复")
            path = Path(filename)
            if stage == "C":
                import mlx.core as mx

                operators[name] = _load_matter(path, getattr(mx, device))
            else:
                module, cls = _LEARNED_BACKENDS[stage]
                model_type = getattr(import_module(f"worldmodel.ml.{module}"), cls)
                options = {}
                if stage == "A" and environment_device is not None:
                    import mlx.core as mx

                    options["device"] = getattr(mx, environment_device)
                operators[name] = model_type.load(path, **options)
            if not callable(operators[name]):
                raise ValueError("候选权重必须返回可调用后端")
        except (ImportError, AttributeError, KeyError, OSError, ValueError, RuntimeError) as error:
            raise ValueError(f"无法加载候选权重 {spec!r}（{error}）") from error
    return backends


def _load_matter(path, device):
    from worldmodel.ml.model_stage_c import ContactModel, StageCContact

    if path.suffix != ".json":
        return StageCContact(ContactModel.load(path, device=device))
    bundle = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(bundle, dict) or bundle.get("format") != "s2-stage-c-bundle-v1"
            or set(bundle) - {"format", "contact", "transfer", "wet_heat", "combustion", "surface", "electric"}):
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
    if "combustion" in bundle:
        from worldmodel.ml.combustion import CombustionModel

        components["combustion"] = CombustionModel.load(component_path("combustion"))
    if "surface" in bundle:
        from worldmodel.ml.surface_matter import SurfaceMatterModel

        components["surface"] = SurfaceMatterModel.load(component_path("surface"))
    if "electric" in bundle:
        from worldmodel.ml.electric_matter import ElectricMatterModel

        components["electric"] = ElectricMatterModel.load(component_path("electric"))
    return StageCContact(ContactModel.load(component_path("contact"), device=device), **components)
