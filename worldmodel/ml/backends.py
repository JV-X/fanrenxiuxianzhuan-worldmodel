"""从 Safetensors 文件注册 S2 候选。"""

from pathlib import Path


def register_checkpoints(specifications, initial=None, *, device="gpu"):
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

            from worldmodel.ml.model_stage_c import ContactModel, StageCContact

            operators[name] = StageCContact(ContactModel.load(Path(filename), device=getattr(mx, device)))
        except (ImportError, AttributeError, KeyError, OSError, ValueError, RuntimeError) as error:
            raise ValueError(f"无法加载候选权重 {spec!r}（{error}）") from error
    return backends
