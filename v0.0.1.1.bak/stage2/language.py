"""中文真值的离线绑定与基于实际命中的动作队列。"""

from copy import deepcopy
from dataclasses import dataclass
import json
from pathlib import Path

from stage2.layouts import REGION_NAMES


SPELLS = frozenset({"sword_qi", "lightning"})
AIM_SELECTORS = frozenset({"aim", "recent_aim"})
TERMINAL_CAST_EVENTS = frozenset({"spell_hit", "spell_miss"})


class LanguageRequestError(ValueError):
    def __init__(self, reason, message):
        super().__init__(message)
        self.reason = reason


@dataclass(frozen=True)
class BindingContext:
    world_id: str
    region_id: str
    aim_target: str | None = None
    aim_ray: tuple[float, float, float] | None = None
    valid_targets: frozenset[str] | None = None
    region_ids: tuple[str, ...] = tuple(REGION_NAMES)


@dataclass(frozen=True)
class HitCondition:
    spell: str
    target: str
    action_id: str | None = None


@dataclass(frozen=True)
class BoundRequest:
    world_id: str
    request_id: int
    submitted_tick: int
    region_ids: tuple[str, ...]
    valid_targets: frozenset[str] | None
    steps: tuple[dict | HitCondition, ...]


@dataclass(frozen=True)
class _Waiting:
    request: BoundRequest
    registered_tick: int
    condition: HitCondition
    continuation: tuple[dict | HitCondition, ...]


def load_language_cases():
    with Path(__file__).with_name("language_cases.json").open(encoding="utf-8") as source:
        return json.load(source)


def _resolve_target(target, submitted, opened):
    if target == "aim":
        return submitted.aim_target, submitted.aim_ray
    if target == "recent_aim":
        if opened is None or opened.world_id != submitted.world_id:
            raise LanguageRequestError("missing_aim_snapshot", "没有本世界打开输入时的准星记录")
        return opened.aim_target, opened.aim_ray
    if target is None or isinstance(target, str) and target:
        return target, None
    raise LanguageRequestError("invalid_target", "无法绑定目标")


def bind_request(actions, *, request_id, submitted_tick, submitted, opened=None):
    """Bind an audited action template against captured input snapshots."""
    if type(request_id) is not int or request_id < 0:
        raise LanguageRequestError("invalid_request_id", "请求编号必须是非负整数")
    if type(submitted_tick) is not int or submitted_tick < 0:
        raise LanguageRequestError("invalid_tick", "请求提交步必须是非负整数")
    if submitted.region_id not in submitted.region_ids:
        raise LanguageRequestError("invalid_region", "提交位置不在有效区域")
    steps = []
    current_casts = {}
    for index, template in enumerate(actions):
        action = deepcopy(template)
        kind = action.get("kind")
        if kind == "set_weather":
            if "scope_ids" in action:
                raise LanguageRequestError("invalid_scope", "模板应使用作用范围，区域由绑定时确定")
            scope = action.get("scope")
            if scope == "current":
                action["scope"] = "region"
                action["region_id"] = submitted.region_id
            elif scope == "region":
                if action.get("region_id") not in submitted.region_ids:
                    raise LanguageRequestError("invalid_region", "指定区域不存在")
            elif scope != "global":
                raise LanguageRequestError("invalid_scope", "天气动作需要有效的作用范围")
        elif kind in {"cast", "wait_for_hit"}:
            spell = action.get("spell")
            if spell not in SPELLS:
                raise LanguageRequestError("invalid_spell", "术法不在参考规则内")
            selector = action.get("target")
            target, ray = _resolve_target(selector, submitted, opened)
            if kind == "wait_for_hit":
                if target is None:
                    raise LanguageRequestError("empty_aim", "等待命中需要绑定具体目标")
                cast_index = action.get("cast_index")
                action_id = None
                if cast_index is not None:
                    cast = current_casts.get(cast_index) if type(cast_index) is int else None
                    if cast is None or (cast["spell"], cast["target"]) != (spell, target):
                        raise LanguageRequestError("invalid_cast_reference", "等待条件与前置施法不一致")
                    action_id = cast["action_id"]
                steps.append(HitCondition(spell, target, action_id))
                current_casts.clear()
                continue
            action["target"] = target
            action["action_id"] = f"{request_id}:{index}"
            if selector in AIM_SELECTORS:
                for field in ("direction", "aim", "aim_ray"):
                    action.pop(field, None)
            if ray is not None:
                action["aim_ray"] = list(ray)
            current_casts[index] = action
        elif kind == "summon":
            target = action.get("target")
            if not isinstance(target, str) or not target or target in AIM_SELECTORS:
                raise LanguageRequestError("invalid_target", "召唤需要绑定明确的角色")
        else:
            raise LanguageRequestError("unsupported_action", "动作不在参考规则内")
        steps.append(action)
    if steps and isinstance(steps[-1], HitCondition):
        raise LanguageRequestError("missing_continuation", "等待命中后缺少后续动作")
    return BoundRequest(
        submitted.world_id,
        request_id,
        submitted_tick,
        tuple(submitted.region_ids),
        frozenset(submitted.valid_targets) if submitted.valid_targets is not None else None,
        tuple(steps),
    )


def bind_shortcut(actions, *, request_id, tick, context):
    return bind_request(actions, request_id=request_id, submitted_tick=tick,
                        submitted=context, opened=context)


class LanguageQueue:
    """Sequence bound requests and release effects on actual world events."""

    def __init__(self):
        self.feedback = []
        self._world_id = None
        self._seen_requests = set()
        self._seen_events = set()
        self._weather_requests = {}
        self._waiting = []

    def _report(self, request, tick, reason, **details):
        self.feedback.append({
            "world_id": request.world_id,
            "request_id": request.request_id,
            "tick": tick,
            "reason": reason,
            **details,
        })

    def advance(self, *, world_id, tick, valid_targets=None):
        if self._world_id != world_id:
            for wait in self._waiting:
                self._report(wait.request, tick, "world_changed")
            self._world_id = world_id
            self._seen_requests.clear()
            self._seen_events.clear()
            self._weather_requests.clear()
            self._waiting.clear()
        elif valid_targets is not None:
            for wait in self._waiting[:]:
                if wait.condition.target not in valid_targets:
                    self._waiting.remove(wait)
                    self._report(wait.request, tick, "invalid_target", target=wait.condition.target)

    def submit(self, request, *, world_id, tick, valid_targets=None):
        self.advance(world_id=world_id, tick=tick, valid_targets=valid_targets)
        if request.world_id != world_id:
            self._report(request, tick, "wrong_world")
            return ()
        if tick < request.submitted_tick:
            self._report(request, tick, "before_submission")
            return ()
        if request.request_id in self._seen_requests:
            self._report(request, tick, "duplicate_request")
            return ()
        self._seen_requests.add(request.request_id)
        targets = request.valid_targets if valid_targets is None else valid_targets
        return self._release(request, request.steps, tick, targets, immediate=True)

    def cancel(self, request_id, *, world_id, tick):
        if world_id != self._world_id:
            return False
        for wait in self._waiting:
            if wait.request.request_id == request_id:
                self._waiting.remove(wait)
                self._report(wait.request, tick, "canceled")
                return True
        return False

    def observe(self, event, *, world_id, valid_targets=None):
        if world_id != self._world_id or event.get("world_id", world_id) != world_id:
            return ()
        kind = event.get("kind")
        if kind not in TERMINAL_CAST_EVENTS:
            return ()
        tick = event["tick"]
        details = event["details"]
        spell = details.get("spell")
        target = details.get("target")
        action_id = details.get("action_id")
        event_key = (tick, kind, spell, target, action_id)
        if event_key in self._seen_events:
            return ()
        self._seen_events.add(event_key)
        ready = []
        for wait in self._waiting[:]:
            condition = wait.condition
            if tick < wait.registered_tick or spell != condition.spell:
                continue
            if condition.action_id is not None and action_id != condition.action_id:
                continue
            if kind != "spell_hit" or target != condition.target:
                if condition.action_id is not None:
                    self._waiting.remove(wait)
                    self._report(wait.request, tick, "cast_did_not_hit_target", action_id=action_id)
                continue
            self._waiting.remove(wait)
            self._report(wait.request, tick, "condition_released", event_id=event.get("event_id"),
                         action_id=action_id, target=target)
            ready.extend(self._release(wait.request, wait.continuation, tick, valid_targets, immediate=False))
        return tuple(ready)

    def _release(self, request, steps, tick, valid_targets, *, immediate):
        ready = []
        for index, step in enumerate(steps):
            if isinstance(step, HitCondition):
                if valid_targets is not None and step.target not in valid_targets:
                    self._report(request, tick, "invalid_target", target=step.target)
                else:
                    self._waiting.append(_Waiting(request, tick, step, steps[index + 1:]))
                break
            if step["kind"] == "set_weather":
                ready.extend(self._ready_weather(request, step, tick, immediate))
                continue
            if step["kind"] == "cast" and step["target"] is not None:
                if valid_targets is not None and step["target"] not in valid_targets:
                    self._report(request, tick, "invalid_target", target=step["target"])
                    continue
            ready.append(deepcopy(step))
        return tuple(ready)

    def _ready_weather(self, request, action, tick, immediate):
        regions = request.region_ids if action["scope"] == "global" else (action["region_id"],)
        ready_regions = []
        for region in regions:
            latest = self._weather_requests.get(region, -1)
            if immediate and request.request_id < latest:
                self._report(request, tick, "superseded_weather", region_id=region)
                continue
            self._weather_requests[region] = max(latest, request.request_id)
            ready_regions.append(region)
        if len(ready_regions) == len(regions):
            return [deepcopy(action)]
        return [dict(deepcopy(action), scope="region", region_id=region) for region in ready_regions]
