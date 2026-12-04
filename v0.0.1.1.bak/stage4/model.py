"""实体图动态模型，使用 MLX 逐世界步预测状态和剑气事件。"""

from functools import cached_property
from pathlib import Path

import mlx.core as mx
import mlx.nn as nn
import numpy as np

from stage2.dataset import ACTION_COLUMNS, CATEGORY_CODES, ENTITY_COLUMNS, REGIONS, WEATHER_COLUMNS
from stage2.layouts import ENTITY_KINDS
from .fire_features import FIRE_INPUT_SCALES, FIRE_SIZE


HISTORY = 4
SLOTS = len(ENTITY_KINDS)
E = {name: index for index, (name, _) in enumerate(ENTITY_COLUMNS)}
A = {name: index for index, (name, _) in enumerate(ACTION_COLUMNS)}
W = {name: index for index, (name, _) in enumerate(WEATHER_COLUMNS)}
PHASES = CATEGORY_CODES["phase"]
KINDS = CATEGORY_CODES["kind"]
ACTIONS = CATEGORY_CODES["action"]
POSITION = tuple(E[f"position.{axis}"] for axis in "xyz")
VELOCITY = tuple(E[f"velocity.{axis}"] for axis in "xyz")
RATIO_FIELDS = ("injury", "moisture", "fire")
DYNAMIC = (*POSITION, *VELOCITY, *(E[key] for key in RATIO_FIELDS), E["heat"], E["fire_exposure"])
DELTA_SCALE = (0.5, 0.5, 0.5, 2, 2, 2, 0.025, 0.025, 0.03, 0.08, 0.5)
FLAG_NAMES = ("alive", "veiled", "burning", "scorched")
FLAGS = tuple(E[key] for key in FLAG_NAMES)
W_DYNAMIC = (*range(W["target.wind.z"] + 1), W["rain_history"])
W_SCALE = (0.06,) * 4 + (0.5,) * 4 + (0.25,) * 3 + (2,) * 3 + (0.05,)
E_SCALE = {"米": 24.0, "米/秒": 16.0, "世界步": 120.0, "0–3": 3.0}
A_SCALE = {"米": 24.0, "米/秒": 20.0, "度": 180.0, "实体槽位": SLOTS - 1}
WEATHER_SCALE = {"米/秒": 8.0, "世界步": 360.0, "雨强·秒": 20.0}
ACTION_FEATURES = 2 * len(A) + len(ACTIONS)
CAST_FEATURES = 10
FIRE_RELATIONS = 6
PINE_SLOTS = [list(ENTITY_KINDS).index(key) for key in ("pine-1", "pine-2")]


def _mlp(inputs, outputs, hidden):
    return nn.Sequential(nn.Linear(inputs, hidden), nn.GELU(), nn.Linear(hidden, outputs))


def _vec(prefix):
    return [A[f"{prefix}.{axis}"] for axis in "xyz"]


def _scale(values, valid, columns, scales):
    divisors = mx.array([scales.get(unit, 1) for _, unit in columns], dtype=mx.float32)
    return mx.where(valid, mx.clip(values / divisors, -12, 12), 0)


def _onehot(values, mask, width):
    return (values[..., None] == mx.arange(width)).astype(mx.float32) * mask[..., None]


def _action_features(values, valid):
    scaled = _scale(values, valid, ACTION_COLUMNS, A_SCALE)
    kinds = _onehot(values[..., A["kind"]], valid[..., A["kind"]], len(ACTIONS))
    return mx.concatenate([scaled, valid.astype(mx.float32), kinds], axis=-1).sum(axis=-2)


def _cast_geometry(batch):
    records, valid = batch["actions"][:, -1], batch["action_valid"][:, -1]
    cast = (records[..., A["kind"]] == ACTIONS["cast"]) & valid[..., A["kind"]]
    present = mx.any(cast, axis=-1)
    slot = mx.argmax(cast, axis=-1)
    actions = mx.take_along_axis(records, slot[:, None, None], axis=1)[:, 0]
    masks = mx.take_along_axis(valid, slot[:, None, None], axis=1)[:, 0]
    entities = batch["entity"][:, -1]
    positions = entities[..., list(POSITION)]
    caster = mx.where(masks[:, A["caster"]], actions[:, A["caster"]], 0).astype(mx.int32)
    target = mx.where(masks[:, A["target"]], actions[:, A["target"]], 0).astype(mx.int32)
    source = mx.take_along_axis(positions, caster[:, None, None], axis=1)[:, 0]
    aimed = mx.take_along_axis(positions, target[:, None, None], axis=1)[:, 0]
    direction = actions[:, _vec("direction")]
    aim = actions[:, _vec("aim")]
    origin = source + mx.array([0, 0.42, 0])
    ray = mx.where(masks[:, A["direction.x"]][:, None], direction,
                   mx.where(masks[:, A["aim.x"]][:, None], aim - origin, aimed - source))
    length = mx.sqrt(mx.sum(mx.square(ray), axis=-1, keepdims=True) + 1e-8)
    unit = ray / length
    delta = positions - source[:, None, :]
    projection = mx.sum(delta * unit[:, None, :], axis=-1)
    distance_sq = mx.sum(mx.square(delta), axis=-1)
    lateral = mx.sqrt(mx.maximum(distance_sq - mx.square(projection), 0) + 1e-6)
    requested = _onehot(target, masks[:, A["target"]], SLOTS)
    spell = _onehot(actions[:, A["spell"]], masks[:, A["spell"]], 2)
    effort = mx.where(masks[:, A["effort"]], actions[:, A["effort"]], 0.65)
    broadcast = lambda val: mx.broadcast_to(val[:, None], requested.shape)
    features = mx.stack(
        [requested, broadcast(effort), broadcast(spell[:, 0]), broadcast(spell[:, 1]), projection / 16,
         lateral / 4, mx.sqrt(distance_sq + 1e-8) / 16, broadcast(masks[:, A["direction.x"]]),
         broadcast(masks[:, A["aim.x"]]), broadcast(present)], axis=-1,
    )
    return mx.clip(features, -12, 12) * present[:, None, None], present, effort


def _balanced_mean(values, valid, weights=1):
    return mx.sum(mx.where(valid, values * weights, 0)) / mx.maximum(mx.sum(valid * weights), 1)


def _fire_geometry(current, positions, setup):
    origins = positions + mx.stack([mx.zeros_like(setup[..., 4]), setup[..., 4], mx.zeros_like(setup[..., 4])], -1)
    pines = positions[:, PINE_SLOTS] + mx.array([0, 1.10, 0])
    nearest = mx.argmin(mx.sum(mx.square(pines[:, None] - origins[:, :, None]), axis=-1), axis=-1)
    nearest = mx.take_along_axis(pines, nearest[..., None], axis=1)
    target = mx.clip(setup[..., 5].astype(mx.int32) - 1, 0, SLOTS - 1)
    target = mx.take_along_axis(positions, target[..., None], axis=1) + mx.array([0, 0.42, 0])
    default = mx.where(setup[..., 5:6] > 0, target, nearest)
    aim = mx.where(setup[..., 12:13] > 0, setup[..., 6:9], default)
    axes = mx.where(setup[..., 13:14] > 0, setup[..., 9:12], aim - origins)
    axes /= mx.sqrt(mx.sum(mx.square(axes), axis=-1, keepdims=True) + 1e-6)
    pine = current[..., E["kind"]] == KINDS["pine"]
    receiver = positions + pine[..., None] * mx.array([0, 1.10, 0])
    offset = receiver[:, :, None] - origins[:, None]
    projection = mx.sum(offset * axes[:, None], axis=-1)
    lateral = mx.sqrt(mx.maximum(mx.sum(mx.square(offset), axis=-1) - mx.square(projection), 0) + 1e-6)
    reach, radius = setup[:, None, :, 2], setup[:, None, :, 1]
    proximity = mx.exp(-mx.square(lateral / (radius + 0.45)))
    envelope = mx.sigmoid(projection * 2) * mx.sigmoid((reach - projection) * 2)
    candidate = proximity * envelope * setup[:, None, :, 0] * (reach > 0)
    alive = current[..., E["alive"]] > 0.5
    stage = current[..., E["phase"]]
    casting = candidate * ((stage == PHASES["casting"]) & alive)[:, None, :]
    charging = candidate * ((stage == PHASES["charging"]) & alive)[:, None, :]
    return mx.stack([casting.sum(-1), casting.max(-1), charging.sum(-1), charging.max(-1),
                     candidate.sum(-1), candidate.max(-1)], axis=-1)


def _action_move_mask(batch):
    rows = np.concatenate([batch["actions"][0, -1], batch["commands"][0]])
    valid = np.concatenate([batch["action_valid"][0, -1], batch["command_valid"][0]])
    changed = np.zeros(SLOTS, dtype=bool)
    for record, known in zip(rows, valid, strict=True):
        if not known[A["kind"]]:
            continue
        kind = int(record[A["kind"]])
        if kind in {ACTIONS["steer"], ACTIONS["navigate"]}:
            slot = int(record[A["entity"]]) if known[A["entity"]] and kind == ACTIONS["navigate"] else 0
            changed[slot] = True
        elif kind == ACTIONS["summon"] and known[A["target"]]:
            changed[int(record[A["target"]])] = True
    return changed


class DynamicsF(nn.Module):
    def __init__(self):
        super().__init__()
        hidden = 56
        entity_input = HISTORY * (2 * len(E) + len(PHASES)) + len(KINDS) + len(REGIONS) + 2 * len(W) + FIRE_SIZE
        global_input = (HISTORY + 1) * ACTION_FEATURES + HISTORY
        self.node = _mlp(entity_input, hidden, hidden)
        self.context = _mlp(global_input, hidden, hidden)
        self.query, self.key, self.value = (nn.Linear(hidden, hidden) for _ in range(3))
        self.mix = _mlp(3 * hidden + CAST_FEATURES + FIRE_RELATIONS, hidden, hidden)
        self.delta_head = _mlp(hidden, len(DYNAMIC), hidden)
        self.phase = nn.Linear(hidden, len(PHASES))
        self.flags = nn.Linear(hidden, len(FLAGS))
        self.hit = _mlp(hidden + CAST_FEATURES, 1, hidden)
        self.miss = _mlp(2 * hidden, 1, hidden)
        self.combat = _mlp(hidden + CAST_FEATURES, 2, hidden)
        self.weather = _mlp(2 * len(W) * HISTORY + 2 * hidden + len(REGIONS), len(W_DYNAMIC), hidden)

    def __call__(self, batch):
        raw, valid = batch["entity"], batch["entity_valid"]
        weather, weather_valid = batch["weather"], batch["weather_valid"]
        current, known = raw[:, -1], valid[:, -1]
        setup = batch.get("fire_setup", mx.zeros((raw.shape[0], SLOTS, FIRE_SIZE)))
        scaled = _scale(raw, valid, ENTITY_COLUMNS, E_SCALE)
        phase = _onehot(raw[..., E["phase"]], valid[..., E["phase"]], len(PHASES))
        past = mx.concatenate([scaled, valid.astype(mx.float32), phase], axis=-1).transpose(0, 2, 1, 3)
        past = past.reshape(past.shape[0], SLOTS, -1)
        region = _onehot(current[..., E["region"]], known[..., E["region"]], len(REGIONS))
        kind = _onehot(current[..., E["kind"]], known[..., E["kind"]], len(KINDS))
        weather_frames = mx.concatenate(
            [_scale(weather, weather_valid, WEATHER_COLUMNS, WEATHER_SCALE), weather_valid.astype(mx.float32)], axis=-1,
        )
        neighborhood = region @ weather_frames[:, -1]
        node = self.node(mx.concatenate([past, kind, region, neighborhood, setup / mx.array(FIRE_INPUT_SCALES)], axis=-1))
        action_history = _action_features(batch["actions"], batch["action_valid"])
        ongoing = _action_features(batch["commands"], batch["command_valid"])
        context = self.context(mx.concatenate([action_history.reshape(action_history.shape[0], -1), ongoing,
                                               batch["history_valid"].astype(mx.float32)], axis=-1))
        position = current[..., list(POSITION)]
        separation = position[:, :, None] - position[:, None, :]
        distance = mx.sqrt(mx.sum(mx.square(separation), axis=-1) + 1e-6)
        scores = self.query(node) @ self.key(node).transpose(0, 2, 1) / (node.shape[-1] ** 0.5)
        scores = scores - distance / 12 + mx.where(known[:, None, :, E["kind"]], 0, -30)
        neighbor = mx.softmax(scores, axis=-1) @ self.value(node)
        pointing, cast, effort = _cast_geometry(batch)
        expanded = mx.broadcast_to(context[:, None], node.shape)
        fire = _fire_geometry(current, position, setup)
        mixed = self.mix(mx.concatenate([node, neighbor, expanded, pointing, fire], axis=-1))

        world = mx.mean(mixed, axis=1)
        joint = mx.concatenate([world, context], axis=-1)
        region_context = mx.broadcast_to(joint[:, None], (joint.shape[0], len(REGIONS), joint.shape[-1]))
        region_index = mx.broadcast_to(mx.eye(len(REGIONS))[None], (joint.shape[0], len(REGIONS), len(REGIONS)))
        memory = weather_frames.transpose(0, 2, 1, 3).reshape(joint.shape[0], len(REGIONS), -1)
        weather_delta = self.weather(mx.concatenate([memory, region_context, region_index], axis=-1))

        aimed = mx.concatenate([mixed, pointing], axis=-1)
        raw_combat = self.combat(aimed)
        hit = self.hit(aimed)[..., 0]
        legal_body = known[..., E["alive"]] & (current[..., E["alive"]] > 0.5)
        hit = mx.where(legal_body, hit, -25)
        return {
            "delta": self.delta_head(mixed), "phase": self.phase(mixed), "flags": self.flags(mixed),
            "weather_delta": weather_delta, "hit": mx.concatenate([hit, self.miss(joint)], axis=-1),
            "damage": mx.sigmoid(raw_combat[..., 0]) * mx.clip(effort[:, None], 0, 1),
            "interrupt": raw_combat[..., 1], "cast": cast,
        }

    def objective(self, batch):
        output = self(batch)
        current, nxt = batch["entity"][:, -1], batch["next_entity"]
        delta = nxt[..., list(DYNAMIC)] - current[..., list(DYNAMIC)]
        target = mx.concatenate([delta[..., :6], delta[..., 6:7] - batch["damage"][..., None],
                                 delta[..., 7:-1], nxt[..., E["fire_exposure"]:E["fire_exposure"] + 1]], axis=-1)
        scaled_delta = mx.clip(target / mx.array(DELTA_SCALE), -8, 8)
        dynamic_valid = batch["next_entity_valid"][..., list(DYNAMIC)]
        movement = _balanced_mean(nn.losses.huber_loss(output["delta"], scaled_delta, reduction="none"),
                                  dynamic_valid, 1 + 2 * (mx.abs(scaled_delta) > 0.05))
        fire_exposure = _balanced_mean(nn.losses.huber_loss(output["delta"][..., -1], scaled_delta[..., -1],
                                                           reduction="none"), dynamic_valid[..., -1],
                                       1 + 3 * (scaled_delta[..., -1] > 0.10))

        phases = nxt[..., E["phase"]].astype(mx.int32)
        phase_loss = nn.losses.cross_entropy(output["phase"], phases, reduction="none")
        phases_changed = phases != current[..., E["phase"]]
        activity = _balanced_mean(phase_loss, batch["next_entity_valid"][..., E["phase"]],
                                  1 + 12 * phases_changed)
        flag_values = nxt[..., list(FLAGS)]
        changed_flags = flag_values != current[..., list(FLAGS)]
        flags = _balanced_mean(nn.losses.binary_cross_entropy(output["flags"], flag_values, with_logits=True,
                                                              reduction="none"),
                               batch["next_entity_valid"][..., list(FLAGS)], 1 + 14 * changed_flags)

        wd = (batch["next_weather"][..., list(W_DYNAMIC)] - batch["weather"][:, -1][..., list(W_DYNAMIC)]) / mx.array(W_SCALE)
        weather = _balanced_mean(nn.losses.huber_loss(output["weather_delta"], wd, reduction="none"),
                                 batch["next_weather_valid"][..., list(W_DYNAMIC)], 1 + 3 * (mx.abs(wd) > 0.02))
        hit_mask = batch["hits"] > 0.5
        target = mx.where(mx.any(hit_mask, axis=-1), mx.argmax(hit_mask, axis=-1), SLOTS)
        hits = _balanced_mean(nn.losses.cross_entropy(output["hit"], target, reduction="none"), output["cast"])
        damage = _balanced_mean(mx.square((output["damage"] - batch["damage"]) * 5), hit_mask)
        interrupted = _balanced_mean(nn.losses.binary_cross_entropy(output["interrupt"], batch["interrupted"].astype(mx.float32),
                                                                    with_logits=True, reduction="none"), hit_mask)
        return (2 * movement + 0.7 * fire_exposure + 0.8 * activity + 0.6 * flags + weather + 1.8 * hits
                + 2 * damage + 0.8 * interrupted)

    @cached_property
    def _inference(self):
        return mx.compile(self.__call__)

    def predict(self, batch):
        values = {key: mx.array(value) for key, value in batch.items()}
        output = self._inference(values)
        mx.eval(output)
        e = np.array(batch["entity"][0, -1], copy=True)
        ev = np.array(batch["entity_valid"][0, -1], copy=True)
        w = np.array(batch["weather"][0, -1], copy=True)
        wv = np.array(batch["weather_valid"][0, -1], copy=True)
        prior = e.copy()
        face = np.array(output["phase"][0])
        predicted = face.argmax(axis=-1)
        old = e[:, E["phase"]].astype(int)
        stable = face[np.arange(SLOTS), old] + 0.45 > face.max(axis=-1)
        phase = np.where(stable, old, predicted)
        hit, damage, interrupted = None, 0.0, False

        if output["cast"][0].item():
            winner = output["hit"][0].argmax().item()
            if winner < SLOTS:
                hit = winner
                damage = float(output["damage"][0, hit].item())
                interrupted = output["interrupt"][0, hit].item() > 0

        delta = np.clip(np.array(output["delta"][0]), -8, 8) * DELTA_SCALE
        beasts = np.isin(prior[:, E["kind"]], [KINDS[key] for key in ("fire_fox", "fire_crow", "fox", "crow")])
        pines = prior[:, E["kind"]] == KINDS["pine"]
        motion = _action_move_mask(batch) | (beasts & ((old == PHASES["patrol"]) | (phase == PHASES["patrol"])))
        motion |= np.linalg.norm(prior[:, list(VELOCITY)], axis=-1) > 1e-6
        delta[:, :6] *= (motion & ~pines)[:, None]
        delta[beasts, 6] = np.minimum(delta[beasts, 6], 0)
        delta_indices = list(DYNAMIC[:-1])
        e[:, delta_indices] += delta[:, :-1].astype(np.float32) * ev[:, delta_indices]
        receivers = pines.copy()
        receivers[0] = True
        ev[receivers, E["fire_exposure"]] = ev[receivers, E["kind"]]
        e[receivers, E["fire_exposure"]] = delta[receivers, -1]
        e[:, list(POSITION)] = np.clip(e[:, list(POSITION)], [-42, -5, -42], [42, 140, 42])
        e[:, list(VELOCITY)] = np.clip(e[:, list(VELOCITY)], -96, 96)
        for key in RATIO_FIELDS:
            e[:, E[key]] = np.clip(e[:, E[key]], 0, 1)
        e[:, E["heat"]] = np.clip(e[:, E["heat"]], 0, 3)
        e[:, E["fire_exposure"]] = np.clip(e[:, E["fire_exposure"]], 0, 8)
        if hit is not None:
            e[hit, E["injury"]] = min(1, e[hit, E["injury"]] + damage)
            if interrupted:
                phase[hit] = PHASES["recovering"]
        for position, key in enumerate(FLAG_NAMES):
            previous = prior[:, E[key]] > 0.5
            confidence = np.array(output["flags"][0, :, position])
            updated = np.where(confidence > 1.15, True, np.where(confidence < -1.15, False, previous))
            if key in {"alive", "veiled"}:
                updated = previous & updated
            elif key == "scorched":
                updated = previous | updated
            e[:, E[key]] = updated
        e[:, E["phase"]] = np.where(e[:, E["alive"]] < 0.5, PHASES["dead"], phase)
        e[beasts, E["phase_tick"]] = np.where(old[beasts] == e[beasts, E["phase"]], prior[beasts, E["phase_tick"]] + 1, 0)

        w[:, list(W_DYNAMIC)] += (np.clip(np.array(output["weather_delta"][0]), -8, 8) * W_SCALE).astype(np.float32)
        w[:, :8] = np.clip(w[:, :8], 0, 1)
        w[:, W["rain_history"]] = np.maximum(0, w[:, W["rain_history"]])
        return {"entity": e, "entity_valid": ev, "weather": w, "weather_valid": wv,
                "hit": hit, "damage": damage, "interrupted": interrupted}

    def save(self, path):
        self.save_weights(str(path))

    @classmethod
    def load(cls, path):
        path = Path(path)
        if not path.is_file():
            raise FileNotFoundError(f"缺少 F 权重：{path}")
        model = cls()
        model.load_weights(str(path), strict=True)
        model.eval()
        mx.eval(model.parameters())
        return model
