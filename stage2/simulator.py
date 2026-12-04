"""统一的无图形参考世界。初态和有序动作可以独立重放。"""

from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
import json
from math import cos, dist, isfinite, radians

from .actions import apply_action, update_motion
from .encounters import EncounterPlayback, _find_role, apply_summon, update_encounters
from .language import BindingContext, LanguageQueue, LanguageRequestError, bind_request, bind_shortcut
from .layouts import region_at
from .weather import apply_weather, initialize_weather, update_weather


RULES_VERSION = "stage2-reference-v1"
TICK_RATE = 24
VISIBLE_DISTANCE = 21.0


def fingerprint(value):
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))
    return sha256(encoded.encode("utf-8")).hexdigest()


def visible_entities(world):
    _, player = _find_role(world["entities"], "han-li")
    origin = player["position"]
    view = world.get("view")
    max_distance = view["range"] if view is not None else VISIBLE_DISTANCE
    view_limit = cos(radians(view["fov"] / 2)) if view is not None else None
    visible = []
    for entity_id, entity in world["entities"].items():
        if not entity.get("present", True):
            continue
        position = entity["position"]
        distance = dist(origin, position)
        if distance > max_distance:
            continue
        if view is not None and distance:
            dot = sum(axis * (coordinate - eye) for axis, coordinate, eye in
                      zip(view["direction"], position, origin, strict=True))
            if dot < view_limit * distance - 1e-10:
                continue
        visible.append(entity_id)
    return sorted(visible)


def _context(world, values):
    _, player = _find_role(world["entities"], "han-li")
    return BindingContext(
        world["world_id"], values.get("region_id", player["region"]), values.get("aim_target"),
        values.get("aim_ray"), _valid_targets(world), tuple(world["regions"]),
    )


def _valid_targets(world):
    return frozenset(
        key for key, entity in world["entities"].items()
        if entity.get("alive", True) and entity.get("present", True)
    )


def _group_actions(actions, duration_ticks):
    groups = defaultdict(list)
    last = 0
    for action in actions:
        tick = action.get("tick")
        if type(tick) is not int or not 1 <= tick <= duration_ticks or tick < last or not isinstance(action.get("kind"), str):
            raise ValueError(f"无效或失序的动作步：{tick!r}")
        groups[tick].append(action)
        last = tick
    return groups


def _initial_world(initial):
    world = deepcopy(initial)
    world["tick"] = 0
    world["world_id"] = initial.get("world_id") or f"{world['layout_family']}:{world['seed']}"
    world["terrain_id"] = fingerprint(world["terrain"])
    world.setdefault("terrain_version", RULES_VERSION)
    world.setdefault("fire_streams", {})
    initialize_weather(world)
    return world


def resume_step(world, actions, *, routes=None):
    """以已提交的世界和已绑定动作离线生成一步监督，保留绝对步号。"""
    tick = world["tick"] + 1
    result = run(world, ({**action, "tick": tick} for action in actions), 1,
                 _resume=(world["tick"], routes or {}))
    return result["snapshots"][-1], result["events"]


def run(initial, actions, duration_ticks, *, keep_ticks=None, _resume=None):
    if type(duration_ticks) is not int or duration_ticks < 0:
        raise ValueError("推演步数须为非负整数")
    input_actions = deepcopy(list(actions))
    start, active_routes = (0, {}) if _resume is None else _resume
    end = start + duration_ticks
    grouped = _group_actions(input_actions, end)
    if _resume is None:
        world = _initial_world(initial)
        identity = fingerprint(initial)
    else:
        world = {**initial, **{key: deepcopy(initial[key])
                              for key in ("entities", "weather", "fire_streams", "smoke")}}
        identity = None
    events, snapshots, visibility, applied = [], [], [], []
    queue = LanguageQueue()
    queue.advance(world_id=world["world_id"], tick=start)
    playback = EncounterPlayback(world["world_id"])
    future = defaultdict(list)
    submitted = {}
    routes = dict(active_routes)

    def emit(kind, entity_ids, **details):
        event = {
            "event_id": len(events) + 1, "world_id": world["world_id"], "tick": world["tick"],
            "kind": kind, "entity_ids": list(entity_ids), "details": details,
        }
        events.append(event)
        playback.receive_event(event)
        if kind in {"spell_hit", "spell_miss"}:
            for action in queue.observe(event, world_id=world["world_id"], valid_targets=_valid_targets(world)):
                future[world["tick"] + 1].append(action)

    def execute(action):
        kind = action["kind"]
        if kind in {"language_capture", "language_request", "shortcut"}:
            request_id = action["request_id"]
            if kind == "language_capture":
                opened = action.get("opened_context")
                submitted[request_id] = (world["tick"], _context(world, action),
                                         _context(world, opened) if opened is not None else None)
                return
            if request_id in submitted:
                tick, context, opened = submitted.pop(request_id)
            else:
                tick, context = world["tick"], _context(world, action)
                opened = action.get("opened_context")
                opened = _context(world, opened) if opened is not None else None
            try:
                if kind == "shortcut":
                    request = bind_shortcut(action["template"], request_id=request_id, tick=tick, context=context)
                else:
                    request = bind_request(action["template"], request_id=request_id, submitted_tick=tick,
                                           submitted=context, opened=opened)
            except LanguageRequestError as error:
                emit("language_rejected", [], request_id=request_id, reason=error.reason, message=str(error))
                return
            for ready in queue.submit(request, world_id=world["world_id"], tick=world["tick"], valid_targets=_valid_targets(world)):
                execute(ready)
            return
        applied.append({**action, "tick": world["tick"]})
        if kind == "summon":
            apply_summon(world, action, emit)
        elif kind == "set_weather":
            apply_weather(world, action, emit)
        elif kind in {"steer", "cast"}:
            if kind == "steer":
                player_id, _ = _find_role(world["entities"], "han-li")
                routes.pop(player_id, None)
            apply_action(world, action, emit)
        elif kind == "navigate":
            player_id, _ = _find_role(world["entities"], "han-li")
            entity_id = action.get("entity", player_id)
            destination = action["destination"]
            speed = action["speed"]
            if (entity_id not in world["entities"] or len(destination) != 3
                    or not all(isfinite(axis) for axis in destination) or not region_at(world, destination)
                    or not 0 < speed <= 96):
                raise ValueError("无效的参考航点")
            routes[entity_id] = action
        elif kind == "look":
            direction = action["direction"]
            length = dist(direction, (0, 0, 0))
            fov = action.get("fov", 120)
            reach = action.get("range", VISIBLE_DISTANCE)
            if not isfinite(length) or not length or not 0 < fov <= 360 or not 0 < reach <= 128:
                raise ValueError("无效的参考镜头朝向或视野角")
            world["view"] = {
                "direction": [axis / length for axis in direction], "fov": fov, "range": reach,
            }
        elif kind == "aim_fire":
            animal = world["entities"][action["source"]]
            animal.pop("fire_direction", None)
            animal.pop("fire_aim", None)
            if "direction" in action:
                animal["fire_direction"] = action["direction"]
            else:
                animal["fire_aim"] = action["aim"]
        elif kind != "wait":
            raise ValueError(f"未知参考动作：{kind}")

    for tick in range(start, end + 1):
        world["tick"] = tick
        if tick > start:
            for action in (*future.pop(tick, ()), *grouped.get(tick, ())):
                execute(action)
            update_weather(world, emit)
            update_motion(world, emit, routes)
            update_encounters(world, emit)
            queue.advance(world_id=world["world_id"], tick=tick, valid_targets=_valid_targets(world))
        visible = visible_entities(world)
        visibility.append({"tick": tick, "visible_ids": visible})
        publication = {"tick": tick, "world_id": world["world_id"], "entities": world["entities"]}
        if events and events[-1]["tick"] == tick:
            playback.receive_snapshot(publication)
        if keep_ticks is None or tick == start or tick in keep_ticks:
            snapshots.append(deepcopy({
                **publication, "terrain_id": world["terrain_id"], "terrain_version": world["terrain_version"],
                "regions": world["regions"], "weather": world["weather"],
                "fire_streams": world["fire_streams"], "smoke": world["smoke"],
                "view": world.get("view"),
                "visible_ids": visible, "stepped_seconds": tick / TICK_RATE,
            }))
    return {
        "rules_version": RULES_VERSION, "initial_state_id": identity, "actions": input_actions,
        "applied_actions": applied, "snapshots": snapshots, "events": events, "visibility": visibility,
        "playback_starts": playback.starts, "language_feedback": queue.feedback,
    }
