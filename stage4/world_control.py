"""把有序动作绑定为 F 可见的持续输入。"""

from math import cos, hypot, isfinite, sin

import numpy as np

from stage2.actions import STEERING_AXES, TICK_RATE, ZERO, _steer, _vector, _view_angles
from stage2.encounters import _find_role
from stage2.layouts import ENTITY_KINDS, region_at
from stage2.weather import CLEAR, ZERO_WIND, apply_weather


ENTITY_SLOTS = tuple(ENTITY_KINDS)
VISIBLE_DISTANCE = 21.0


def flight_target(entity, *, cruise_speed=24.0, boost_speed=72.0):
    """由当前操纵和朝向计算飞行目标速度。"""
    controls = entity.get("flight_controls", {})
    if controls.get("brake"):
        return ZERO
    if "velocity" in controls:
        return controls["velocity"]
    if not any(axis in controls for axis in STEERING_AXES):
        return entity["velocity"]

    yaw, pitch = _view_angles(entity)
    throttle, strafe, lift = (controls.get(axis, 0.0) for axis in STEERING_AXES)
    forward = throttle * cos(pitch)
    movement = (
        forward * sin(yaw) + strafe * cos(yaw),
        throttle * sin(pitch) + lift * 0.65,
        -forward * cos(yaw) + strafe * sin(yaw),
    )
    speed = boost_speed if controls.get("boost") else cruise_speed
    scale = speed / max(1.0, hypot(*movement))
    return tuple(axis * scale for axis in movement)


def _route_intent(entity, route):
    delta = tuple(goal - current for goal, current in zip(route["destination"], entity["position"], strict=True))
    distance = hypot(*delta)
    if not distance:
        return ZERO
    scale = min(TICK_RATE, route["speed"] / distance)
    return tuple(axis * scale for axis in delta)


def _set_view(world, action):
    direction = _vector(action["direction"])
    length = hypot(*direction) if direction is not None else 0.0
    fov = action.get("fov", 120)
    reach = action.get("range", VISIBLE_DISTANCE)
    if not isfinite(length) or not length or not 0 < fov <= 360 or not 0 < reach <= 128:
        raise ValueError("无效的 F 镜头朝向或视野角")
    world["view"] = {"direction": [axis / length for axis in direction], "fov": fov, "range": reach}


class WorldControl:
    def __init__(self, initial):
        self._player_id, _ = _find_role(initial["entities"], "han-li")
        self.routes = {}
        self.fire_aims = {}

    def apply(self, world, actions, tick, emit):
        """绑定本步的控制动作，事件经调用方按本步编号提交。"""
        for action in actions:
            kind = action["kind"]
            if kind == "steer":
                self._steer(world, action)
            elif kind == "navigate":
                self._navigate(world, action)
            elif kind == "look":
                _set_view(world, action)
            elif kind == "aim_fire":
                self._aim_fire(world, action)
            elif kind == "set_weather":
                self._set_weather(world, action, emit)

    def _steer(self, world, action):
        self.routes.pop(self._player_id, None)
        player = world["entities"].get(self._player_id)
        if player is None or not player.get("alive", True):
            return
        editable = {**player, "flight_controls": dict(player.get("flight_controls", {}))}
        world["entities"] = {**world["entities"], self._player_id: editable}
        _steer(world, action)

    def _navigate(self, world, action):
        entity_id = action.get("entity", self._player_id)
        destination = _vector(action["destination"])
        speed = action["speed"]
        if (entity_id not in world["entities"] or destination is None or not region_at(world, destination)
                or not 0 < speed <= 96):
            raise ValueError("无效的 F 航点")
        self.routes[entity_id] = {"terrain_clearance": 0.55, "auto_face": False, **action,
                                  "destination": list(destination)}

    def _aim_fire(self, world, action):
        source = action["source"]
        field = "direction" if "direction" in action else "aim"
        vector = _vector(action.get(field))
        if source not in world["entities"] or vector is None:
            raise ValueError("无效的 F 火流瞄准")
        entity = world["entities"][source].copy()
        entity.pop("fire_direction", None)
        entity.pop("fire_aim", None)
        entity[f"fire_{field}"] = list(vector)
        self.fire_aims[source] = {field: list(vector)}
        world["entities"] = {**world["entities"], source: entity}

    def _set_weather(self, world, action, emit):
        weather = world.get("weather", {}).copy()
        for region in world["regions"]:
            state = weather.get(region, {})
            target = {field: state.get(field, value) for field, value in CLEAR.items()}
            target["wind"] = list(state.get("wind", ZERO_WIND))
            target.update(state.get("target", {}))
            weather[region] = {**state, "target": target}

        view = {**world, "weather": weather}
        if self._player_id != "han-li" and not world.get("player_region"):
            player = world["entities"].get(self._player_id, {})
            view["player_region"] = player.get("region_id") or player.get("region")

        def publish(kind, entity_ids, **details):
            if kind == "weather_set":
                world["weather"] = weather
            emit(kind, entity_ids, **details)

        apply_weather(view, action, publish)

    def motion_hint(self, world):
        """从当前状态读取各实体的速度意图，单位为米每秒。"""
        values = np.zeros((len(ENTITY_SLOTS), 3), dtype=np.float32)
        for slot, role in enumerate(ENTITY_SLOTS):
            entity_id = self._player_id if role == "han-li" else role
            entity = world["entities"].get(entity_id)
            if entity is None or not entity.get("alive", True) or not entity.get("present", True):
                continue
            if entity_id in self.routes:
                values[slot] = _route_intent(entity, self.routes[entity_id])
            elif role == "han-li":
                values[slot] = flight_target(entity)
        return values
