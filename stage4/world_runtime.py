"""让完整世界 F 在同一时钟内自主发布下一步世界。"""

from collections import defaultdict
from copy import deepcopy

from stage2.encounters import EncounterPlayback
from stage2.language import LanguageQueue, LanguageRequestError, bind_request, bind_shortcut
from stage2.simulator import _context, _group_actions, _valid_targets, fingerprint, visible_entities

from .runtime import TICK_RATE, _snapshot, _starting_world
from .world_atmosphere import advance_atmosphere, advance_smoke
from .world_control import WorldControl
from .world_events import _publish_summons, publish_story, story_features
from .world_fire import ENTITY_SLOTS, FIRE_ACTIVE, fire_candidates, publish_fire
from .world_memory import DeferredPines
from .world_motion import advance_motion
from .world_spell import cast_spell
from .world_story_fit import encounter_predictions, summon_predictions
from .world_thermal import apply_thermal


RULES_VERSION = "stage4-full-world-v1"
LANGUAGE_ACTIONS = {"language_capture", "language_request", "shortcut"}
WORLD_ACTIONS = {"cast", "summon", "set_weather", "steer", "navigate", "look", "aim_fire", "wait", "noop"}


class _LanguageControl:
    def __init__(self, world_id):
        self.queue = LanguageQueue()
        self.queue.advance(world_id=world_id, tick=0)
        self.captured = {}
        self.future = defaultdict(list)

    def ready(self, world, actions, tick, emit):
        for action in actions:
            kind = action["kind"]
            if kind not in LANGUAGE_ACTIONS:
                yield action
                continue
            request_id = action["request_id"]
            if kind == "language_capture" or request_id not in self.captured:
                opened = action.get("opened_context")
                context = _context(world, action)
                capture = (tick, context, _context(world, opened) if opened is not None else None)
                if kind == "language_capture":
                    self.captured[request_id] = capture
                    continue
            else:
                capture = self.captured.pop(request_id)
            submitted_tick, context, opened = capture
            try:
                if kind == "shortcut":
                    request = bind_shortcut(action["template"], request_id=request_id, tick=tick, context=context)
                else:
                    request = bind_request(action["template"], request_id=request_id, submitted_tick=submitted_tick,
                                           submitted=context, opened=opened)
            except LanguageRequestError as error:
                emit(tick, "language_rejected", [], request_id=request_id, reason=error.reason, message=str(error))
                continue
            yield from self.queue.submit(request, world_id=world["world_id"], tick=tick,
                                         valid_targets=_valid_targets(world))


def _active_lines(world, weights, cache):
    key = tuple((name, tuple(actor["position"]), actor.get("phase"), actor["alive"],
                 tuple(actor.get("fire_aim") or ()), tuple(actor.get("fire_direction") or ()))
                for name, actor in world["entities"].items())
    if cache.get("key") == key:
        return cache["values"]
    values = fire_candidates(world)
    for slot, entity_id in enumerate(ENTITY_SLOTS):
        source = world["entities"].get(entity_id, {})
        values[slot, FIRE_ACTIVE] *= source.get("phase") == "casting"
    values[:, 6] *= weights["radius_scale"]
    values[:, 7] *= weights["effort_scale"]
    cache.update(key=key, values=values)
    return values


def _advance(weights, world, control, actions, tick, emit, fire_cache, memory):
    interrupted = []

    def bound_emit(kind, ids, **details):
        emit(tick, kind, ids, **details)

    for action in actions:
        if memory is not None:
            memory.flush(world)
        kind = action["kind"]
        if kind == "cast":
            changed = cast_spell(weights["spell"], world, action, tick, emit, weights["thermal"])
            if changed is not None:
                interrupted.append(changed)
        elif kind == "summon":
            features = story_features(world, world["entities"], [action])
            selection = summon_predictions(weights["story"], features)
            proposed = world["entities"].copy()
            _publish_summons(world, proposed, [action], {"summon": selection}, bound_emit)
            world["entities"] = proposed
        else:
            control.apply(world, [action], tick, bound_emit)

    advance_atmosphere(weights["atmosphere"], world, tick, emit)
    advance_smoke(weights["atmosphere"], world, tick)
    player_start, _ = advance_motion(weights["motion"], world, control, tick, emit, interrupted_ids=interrupted)
    lines = _active_lines(world, weights["fire"], fire_cache)
    world["fire_streams"] = publish_fire(lines, world["fire_streams"], world, tick, emit)
    visible = visible_entities(world)
    deferred = () if memory is None else memory.prepare(
        world, tick, weights["thermal"], world["fire_streams"], visible_ids=visible, moving_ids=control.routes,
    )
    apply_thermal(weights["thermal"], world, player_start, world["fire_streams"], tick, emit, skip_pines=deferred)
    features = story_features(world, world["entities"], ())
    prediction = encounter_predictions(weights["story"], features)
    if prediction["death"] or prediction["veil"]:
        proposed = world["entities"].copy()
        publish_story(world, proposed, (), prediction, tick, emit)
        world["entities"] = proposed
    return visible


def roll_world(model, initial, actions, ticks, *, keep_ticks=None, coarse=False, hide_actions=False):
    """按原世界步发布，允许静态离屏松木低频提交累计湿度。"""
    if type(ticks) is not int or ticks < 0:
        raise ValueError("完整 F 推演步数须为非负整数")
    input_actions = deepcopy(list(actions))
    if any(action["kind"] not in WORLD_ACTIONS | LANGUAGE_ACTIONS for action in input_actions):
        raise ValueError("完整 F 收到未识别的操作")
    grouped = _group_actions(input_actions, ticks)
    keep = None if keep_ticks is None else frozenset(keep_ticks)
    world = _starting_world(initial)
    control = WorldControl(world)
    snapshots, events, visibility, applied = [], [], [], []
    playback = EncounterPlayback(world["world_id"])
    language = _LanguageControl(world["world_id"])

    def emit(tick, kind, ids, **details):
        event = {"event_id": len(events) + 1, "world_id": world["world_id"], "tick": tick,
                 "kind": kind, "entity_ids": list(ids), "details": details}
        events.append(event)
        if kind == "mo_jiao_encounter":
            playback.receive_event(event)
        if kind in {"spell_hit", "spell_miss"}:
            language.future[tick + 1].extend(language.queue.observe(
                event, world_id=world["world_id"], valid_targets=_valid_targets(world),
            ))

    fire_cache = {}
    memory = DeferredPines() if coarse and model.weights is not None else None

    for tick in range(ticks + 1):
        world["tick"] = tick
        if tick == 1 and hide_actions:
            world["entities"]["han-li"].pop("flight_controls", None)
        actions_now = () if hide_actions else (*language.future.pop(tick, ()), *grouped.get(tick, ()))
        if tick and model.weights is not None:
            def bound_actions():
                for action in language.ready(world, actions_now, tick, emit):
                    applied.append({**action, "tick": tick})
                    yield action

            visible = _advance(model.weights, world, control, bound_actions(), tick, emit, fire_cache, memory)
            language.queue.advance(world_id=world["world_id"], tick=tick, valid_targets=_valid_targets(world))
        else:
            visible = visible_entities(world)
        visibility.append({"tick": tick, "visible_ids": visible})
        publish = keep is None or tick in keep or tick in (0, ticks) or events and events[-1]["tick"] == tick
        if publish and memory is not None:
            memory.flush(world)
        if events and events[-1]["tick"] == tick:
            playback.receive_snapshot({"world_id": world["world_id"], "tick": tick, "entities": world["entities"]})
        if publish:
            snapshots.append(deepcopy(_snapshot(world, tick)))

    return {"rules_version": RULES_VERSION, "initial_state_id": fingerprint(initial), "actions": input_actions,
            "applied_actions": applied, "snapshots": snapshots, "events": events, "visibility": visibility,
            "playback_starts": playback.starts, "language_feedback": language.queue.feedback,
            "step_schedule": {"fine_ticks": ticks, "coarse_ticks": 0, "coarse_requested": bool(coarse),
                              **({} if memory is None else memory.stats)},
            "tick_rate": TICK_RATE}
