"""将网络预测的下一步提交为现有世界快照和事件。"""

from collections import Counter
from itertools import combinations

import numpy as np

from stage2.actions import EFFORTS, MAX_PINE_HEAT, _bounds, _fire_axis, _ground_limit, _segment_distance_squared, _steer
from stage2.encounters import _close, commit_mo_jiao_death
from stage2.layouts import ENTITY_KINDS, height_at, region_at
from stage2.weather import apply_weather
from .neural_world_data import (
    ACTIVE, ALIVE, BEASTS, BEAST_SUCCESSOR, BURNING, CAST, DEATH_ENCOUNTER, DEATH_ORDINARY, ENTITY_IDS, EVENT, FIRE, GraphCodec, INDEX,
    PHASES, PINES, REGIONS, SCALARS, SCORCHED, STEPS, VEILED, WEATHER,
)
from .runtime import _publish_combat, _view_after_actions
from .world_motion import _advance_player, _advance_route

def _position(initial, value):
    width = len(initial["terrain"]["heights"][0]) - 1
    depth = len(initial["terrain"]["heights"]) - 1
    x0, z0 = initial["terrain"]["origin_xz"]
    dx = initial["terrain"]["spacing"]
    x, y, z = value
    return [float(np.clip(x, x0, x0 + width * dx)), float(np.clip(y, -32, 140)),
            float(np.clip(z, z0, z0 + depth * dx))]


def integrate_motion(world, actor, velocity, *, goal=None, limit=96., clearance=0., ground_patrol=False):
    start = np.asarray(actor["position"], dtype=np.float64)
    velocity = np.asarray(velocity, dtype=np.float64)
    if goal is not None:
        offset = np.asarray(goal, dtype=np.float64) - start
        if ground_patrol:
            offset[1] = 0
            velocity[1] = 0
        remaining = float(np.linalg.norm(offset))
        distance = min(remaining, min(float(np.linalg.norm(velocity)), limit) / 24)
        movement = offset * (distance / remaining) if remaining else np.zeros(3)
    else:
        speed = float(np.linalg.norm(velocity))
        movement = velocity * (min(speed, limit) / speed / 24) if speed else np.zeros(3)
    xyz = _position(world, start + movement)
    floor = height_at(world, xyz) + clearance
    xyz[1] = floor if ground_patrol else max(floor, xyz[1])
    return xyz


class NeuralTransition:
    def __init__(self, model, initial, effects=None):
        self.consistent = getattr(model, "uses_consistent_state", False)
        self.local_patrol = getattr(model, "uses_local_patrol", False)
        self.effects = effects
        self.flight_weights = effects.flight_weights() if effects is not None else None
        self.codec = GraphCodec(initial, consistent=self.consistent, calibrated_patrol=self.local_patrol)
        self.contacts = set()
        self.predict_numpy = getattr(model, "inference_numpy", None)
        self.integrates_motion = getattr(model, "uses_local_weather", False)
        if self.predict_numpy is None:
            self.predict = model.inference
        self.last_inputs = None
        self.last_actions = ()

    def validate_actions(self, actions):
        _view_after_actions(None, actions)

    def _network(self, inputs):
        if self.predict_numpy is not None:
            prediction = self.predict_numpy({key: value[None] for key, value in inputs.items()})
            return {key: value[0] for key, value in prediction.items()}
        import mlx.core as mx

        return {key: np.asarray(value[0]) for key, value in self.predict(
            {key: mx.array(value[None]) for key, value in inputs.items()}
        ).items()}

    def __call__(self, world, supplied, tick, emit):
        actions = tuple(supplied)
        self.last_actions = actions
        inputs = self.codec.inputs(world, actions, tick)
        self.last_inputs = inputs
        output = self._network(inputs)
        if any(not np.isfinite(value).all() for value in output.values()):
            raise RuntimeError(f"神经网络 F 在第 {tick} 步输出非有限数值")
        state = inputs["state"].copy()
        state[FIRE, :11] = inputs["context"][FIRE, 34:45]
        for pine in PINES:
            node = INDEX[f"smoke-{pine}"]
            if not inputs["bits"][node, ACTIVE]:
                state[node, :3] = state[INDEX[pine], :3]
        state += np.clip(output["delta"], -40., 40.) * STEPS
        flags = output["bits"] > 0.
        phases = output["phase"].argmax(axis=-1)

        def publish(kind, ids, **details):
            emit(tick, kind, ids, **details)

        start = world["entities"]["han-li"]["position"]
        hits, arrivals = self._action_events(world, actions, inputs, output, tick, emit, publish)
        player_alive_before_exposure = world["entities"]["han-li"]["alive"]
        world["view"] = _view_after_actions(world.get("view"), actions)
        self._weather(world, state, output["events"], tick, publish, context=inputs["context"])
        if self.effects is not None:
            self.effects.advance_moisture(world)
            self._entities(world, state, flags, phases, output, arrivals, hits, tick, publish)
            self._fire(world, state, flags, tick, start, publish)
            deaths = output["death"].argmax(axis=-1)
            self._story(world, flags, deaths[INDEX["mo-jiao"]] == DEATH_ENCOUNTER, publish)
        elif self.local_patrol:
            pending = []

            def defer(kind, ids, **details):
                pending.append((kind, ids, details))

            self._entities(world, state, flags, phases, output, arrivals, hits, tick, defer)
            self._fire(world, state, flags, tick, start, defer,
                       player_alive_before_exposure=player_alive_before_exposure)
            priorities = {"beast_phase": 0, "fire_started": 1, "fire_ended": 2, "fire_contact": 3,
                          "fire_contact_ended": 4, "pine_ignited": 6, "pine_extinguished": 6}
            for kind, ids, details in sorted(pending, key=lambda item: priorities.get(
                item[0], 5 if item[0] == "entity_death" and item[1] == ["han-li"] else 7
            )):
                publish(kind, ids, **details)
        else:
            self._entities(world, state, flags, phases, output, arrivals, hits, tick, publish)
            self._fire(world, state, flags, tick, start, publish)
        self._smoke(world, state, flags, tick)

    def _action_events(self, world, actions, inputs, output, tick, emit, publish):
        arrivals, hits = {}, {}
        multiplicity = Counter(action.get("spell", "sword_qi") for action in actions if action["kind"] == "cast")
        for action in actions:
            kind = action["kind"]
            if kind == "set_weather":
                apply_weather(world, action, publish)
            elif kind == "steer":
                _steer(world, action)
            elif kind == "cast" and action.get("spell", "sword_qi") in CAST:
                spell = action.get("spell", "sword_qi")
                decision = output
                if multiplicity[spell] > 1 or (self.local_patrol and arrivals):
                    context = inputs["context"].copy()
                    slot = CAST.index(spell)
                    context[:, 52 + slot * 10:62 + slot * 10] = 0.
                    context[:, 80 + slot] = 0.
                    self.codec.encode_cast(context, world["entities"], action)
                    decision = self._network({**inputs, "context": context})
                score = decision["events"][:len(ENTITY_IDS), EVENT[spell]].copy()
                caster = action.get("caster", "han-li")
                for index, key in enumerate(ENTITY_IDS):
                    actor = world["entities"].get(key, {})
                    if (key == caster or not actor.get("alive") or
                            (self.effects is not None and not actor.get("present", True)) or
                            actor["injury"] + hits.get(key, (0., False))[0] >= 1.):
                        score[index] = -100.
                selected = int(np.argmax(score))
                hit = selected if score[selected] > 0. and world["entities"].get(caster, {}).get("alive") else None
                damage = 0. if hit is None else decision["damage"][hit, CAST.index(spell)]
                interrupted = hit is not None and decision["events"][hit, EVENT[spell + "_interrupt"]] > 0.
                if self.effects is not None and hit is not None:
                    actor = world["entities"][ENTITY_IDS[hit]]
                    effort = action.get("effort", .65)
                    effort = float(np.clip(EFFORTS.get(effort, 0.) if isinstance(effort, str) else effort, 0., 1.))
                    damage = self.effects.spell_damage(CAST.index(spell), effort, actor)
                    interrupted = interrupted and ENTITY_IDS[hit] in BEASTS and actor["phase"] in ("charging", "casting")
                _publish_combat(tick, ({**action, "spell": spell},),
                                {"hit": hit, "damage": damage, "interrupted": interrupted}, emit)
                if self.effects is not None and hit is not None:
                    target = ENTITY_IDS[hit]
                    if target in PINES and spell == "lightning":
                        heat = float(self.effects.spell_heat[0]) * effort * (1. - actor["moisture"])
                        actor["heat"] = min(MAX_PINE_HEAT, actor["heat"] + heat)
                        self.effects.ignite(actor, target, tick, publish)
                    if target not in PINES:
                        actor["injury"] = min(1., actor["injury"] + float(damage))
                        if actor["injury"] >= 1.:
                            self._ordinary_death(world, target, actor, tick, publish)
                        elif interrupted:
                            actor.update(phase="recovering", phase_tick=0, phase_started_tick=tick, velocity=[0.] * 3)
                            publish("beast_phase", [target], target=target, phase="recovering", started_tick=tick)
                        hits[target] = (0., interrupted)
                    continue
                if hit is not None and ENTITY_IDS[hit] not in PINES:
                    target = ENTITY_IDS[hit]
                    previous_damage, previous_interrupt = hits.get(target, (0., False))
                    total_damage = previous_damage + float(damage)
                    hits[target] = (total_damage, interrupted or previous_interrupt)
                    actor = world["entities"][target]
                    if self.local_patrol and actor["injury"] + total_damage >= 1.:
                        actor["injury"] = 1.
                        self._ordinary_death(world, target, actor, tick, publish)
            elif kind == "summon":
                target = action.get("target")
                if target not in ("nangong-wan", "mo-jiao"):
                    publish("summon_rejected", [], target_id=target, reason="unknown_target")
                    continue
                actor = world["entities"].get(target)
                player = world["entities"]["han-li"]
                scores = output["events"][INDEX[target]]
                eligible = player["alive"] and (actor is None or actor["alive"])
                if eligible and scores[EVENT["summon_arrival"]] > max(0., scores[EVENT["summon_rejected"]]):
                    xyz = np.asarray(player["position"]) + output["arrival"][INDEX[target]] * 2
                    position = _position(world, xyz)
                    if position[1] < height_at(world, position):
                        position[1] = height_at(world, position)
                    arrivals[target] = position
                    if self.local_patrol:
                        if actor is None:
                            actor = {"role": target, "kind": ENTITY_KINDS[target], "alive": True, "phase": "idle",
                                     "phase_tick": 0, "injury": 0., "direction": [0., 0., -1.]}
                            world["entities"][target] = actor
                        actor.update(position=position, region=region_at(world, position), velocity=[0., 0., 0.])
                    publish("summon_arrival", ["han-li", target], target_id=target, position=position)
                else:
                    reason = "dead" if actor is not None and not actor["alive"] else (
                        "no_caster" if not player["alive"] else "no_contact")
                    publish("summon_rejected", [target] if reason == "dead" else [], target_id=target, reason=reason)
        return hits, arrivals

    def _weather(self, world, state, events, tick, emit, *, context=None):
        for key in REGIONS:
            index = INDEX[key]
            row = state[index]
            weather = world["weather"][key]
            for column, field in enumerate(WEATHER):
                prior, target = weather[field], weather["target"][field]
                weather[field] = float(np.clip(row[column], min(prior, target), max(prior, target)))
            weather["wind"] = [float(np.clip(value * 8, min(old, goal), max(old, goal)))
                               for value, old, goal in zip(row[4:7], weather["wind"], weather["target"]["wind"], strict=True)]
            weather["rain_history"] = float(max(weather["rain_history"], row[7] * 12))
            if weather["rain"] > 1e-6:
                weather["last_rain_tick"] = tick
            last = weather.get("last_rain_tick")
            weather["recent_rain"] = bool(last is not None and tick - last <= 360)
            intensity = weather["rain"] * weather["thunder"]
            lightning = (intensity > 0. and float(context[index, 33]) < self.effects.lightning[0] * intensity
                         if self.effects is not None else
                         events[index, EVENT["weather_lightning"]] > 0. and weather["rain"] > 0.)
            if tick % 24 == 0 and lightning:
                emit("weather_lightning", [], region_id=key, source="weather",
                     intensity=intensity)

    def _entities(self, world, state, flags, phases, output, arrivals, hits, tick, emit):
        entities = world["entities"]
        deaths = output["death"].argmax(axis=-1) if self.consistent else None
        encounter = (deaths[INDEX["mo-jiao"]] == DEATH_ENCOUNTER if self.consistent
                     else output["events"][INDEX["mo-jiao"], EVENT["mo_jiao_encounter"]] > 0.)
        ordered_ids = (*ENTITY_IDS[:4], *sorted(BEASTS), *PINES) if self.consistent else ENTITY_IDS
        for key in ordered_ids:
            actor = entities.get(key)
            if actor is None:
                if key not in arrivals:
                    continue
                actor = {"role": key, "kind": ENTITY_KINDS[key], "alive": True, "phase": "idle", "phase_tick": 0,
                         "velocity": [0., 0., 0.], "direction": [0., 0., -1.], "injury": 0.}
                actors_position = arrivals[key]
                actor.update(position=actors_position, region=region_at(world, actors_position))
                entities[key] = actor
            if not actor["alive"] or (self.effects is not None and key in PINES):
                continue
            j = INDEX[key]
            row = state[j]
            prior, old_phase = actor["injury"], actor["phase"]
            if self.effects is not None and key in BEASTS:
                self.effects.recover_beast(key, actor)
            waiting = key == "han-li" and key not in self.codec.routes and not any(actor["velocity"])
            controls = actor.get("flight_controls", {})
            waiting = waiting and (controls.get("brake") or not any((
                controls.get("throttle"), controls.get("strafe"), controls.get("lift"), any(controls.get("velocity", ())),
            )))
            route = self.codec.routes.get(key)
            if self.effects is not None and route is not None and key not in PINES:
                _advance_route(world, actor, route)
            elif self.effects is not None and key == "han-li":
                _advance_player(world, actor, self.flight_weights, _bounds(world))
            elif not waiting and key not in PINES and (key == "han-li" or key in BEASTS or route is not None):
                prior_position = actor["position"]
                velocity = np.clip(row[3:6] * 32, -96, 96)
                if self.integrates_motion and route:
                    if self.consistent:
                        velocity = (float(output["route_fraction"][j]) * route["speed"], 0., 0.)
                    position = integrate_motion(world, actor, velocity, goal=route["destination"],
                                                limit=route["speed"], clearance=route.get("terrain_clearance", .55))
                elif self.integrates_motion and key in BEASTS:
                    if old_phase == "patrol":
                        points = actor.get("patrol_points") or self.codec.patrol_points.get(key, ())
                        goal = points[actor.get("patrol_index", 0) % len(points)] if points else None
                        ground = key.startswith("fox-")
                        if self.local_patrol:
                            velocity = (float(output["patrol_speed"][BEASTS.index(key)]), 0., 0.)
                            if goal is not None:
                                goal = list(goal)
                                if not ground:
                                    goal[1] = max(goal[1], height_at(world, goal) + 2.5)
                                if output["beast_advance"][j] >= 0:
                                    velocity = (0., 0., 0.)
                        position = integrate_motion(world, actor, velocity, goal=goal, limit=1.75 if ground else 3.8,
                                                    clearance=.55 if ground else 2.5, ground_patrol=ground)
                    else:
                        position = prior_position
                elif self.integrates_motion:
                    position = integrate_motion(world, actor, velocity, clearance=.55)
                else:
                    position = _position(world, row[:3] * 32)
                    if position[1] < height_at(world, position):
                        position[1] = height_at(world, position)
                if self.integrates_motion:
                    velocity = (np.asarray(position) - prior_position) * 24
                direction = row[6:9]
                if self.codec.routes.get(key, {}).get("auto_face"):
                    direction = np.asarray(position) - prior_position
                if (key != "han-li" or self.codec.routes.get(key, {}).get("auto_face")) and np.linalg.norm(direction) > 1e-6:
                    actor["direction"] = (direction / np.linalg.norm(direction)).tolist()
                actor.update(position=position, velocity=velocity.tolist(),
                             region=region_at(world, position))
            if key in arrivals:
                actor.update(position=arrivals[key], velocity=[0., 0., 0.], region=region_at(world, arrivals[key]))
            for column, field in enumerate(SCALARS, 9):
                if self.effects is not None and field in ("injury", "fire_exposure"):
                    continue
                if field in actor or field == "fire_exposure":
                    high = MAX_PINE_HEAT if field == "heat" else 8. if field == "fire_exposure" else 1.
                    actor[field] = float(np.clip(row[column], 0., high))
            damage, interrupted = hits.get(key, (0., False))
            if damage:
                actor["injury"] = min(1., prior + damage)
            silent_encounter = key == "mo-jiao" and encounter
            ordinary = ((deaths[j] == DEATH_ORDINARY and actor["injury"] >= .95) if self.consistent
                        else not flags[j, ALIVE] and not silent_encounter)
            if self.effects is None and (actor["injury"] >= 1. or ordinary):
                self._ordinary_death(world, key, actor, tick, emit)
                continue
            phase = "recovering" if interrupted and key in BEASTS else PHASES[phases[j]]
            if self.consistent and key in BEASTS and not interrupted:
                navigates_during_patrol = old_phase == "patrol" and key in self.codec.routes
                advance = output["beast_advance"][j] >= 0 and not navigates_during_patrol
                phase = BEAST_SUCCESSOR.get(old_phase, old_phase) if advance else old_phase
            if phase == "dead":
                phase = old_phase
            actor["phase"] = phase
            if self.effects is None or actor.get("phase_started_tick") != tick:
                actor["phase_tick"] = actor.get("phase_tick", 0) + 1 if phase == old_phase else 0
            if key in BEASTS and phase != old_phase:
                actor["phase_started_tick"] = tick
                if not self.consistent or key not in self.codec.routes:
                    actor["velocity"] = [0., 0., 0.]
                if old_phase == "patrol" and phase == "charging":
                    actor["patrol_index"] = actor.get("patrol_index", 0) + 1
                emit("beast_phase", [key], target=key, phase=phase, started_tick=tick)
            if key in PINES and self.effects is None:
                was_burning = actor.get("burning", False)
                actor["burning"] = bool(flags[j, BURNING])
                actor["scorched"] = bool(actor.get("scorched") or flags[j, SCORCHED] or actor["burning"])
                if was_burning != actor["burning"]:
                    emit("pine_ignited" if actor["burning"] else "pine_extinguished", [key], target=key, at_tick=tick)
        if self.effects is None:
            self._story(world, flags, encounter, emit)

    @staticmethod
    def _ordinary_death(world, key, actor, tick, emit):
        if key == "mo-jiao":
            commit_mo_jiao_death(world, key, "ordinary", emit)
        else:
            actor.update(alive=False, phase="dead", death_cause="ordinary", death_tick=tick, velocity=[0., 0., 0.])
            emit("entity_death", [key], target_id=key, death_cause="ordinary", death_tick=tick)

    def _story(self, world, flags, encounter, emit):
        entities = world["entities"]
        trio = tuple(entities.get(key, {}) for key in ("han-li", "nangong-wan", "mo-jiao"))
        if encounter and all(actor.get("alive") and actor.get("present", True) for actor in trio) and all(
            _close(left["position"], right["position"]) for left, right in combinations(trio, 2)
        ):
            commit_mo_jiao_death(world, "mo-jiao", "encounter", emit)
        player = entities["han-li"]
        witch = entities.get("zi-ling", {})
        if (player["alive"] and witch.get("alive") and witch.get("present", True) and witch.get("veiled")
                and not flags[INDEX["zi-ling"], VEILED] and _close(player["position"], witch["position"])):
            witch["veiled"] = False
            emit("veil_removed", ["han-li", "zi-ling"], target_id="zi-ling")

    def _fire(self, world, state, flags, tick, player_start, emit, *, player_alive_before_exposure=None):
        previous = world["fire_streams"]
        streams = {}
        for key in sorted(BEASTS) if self.consistent else BEASTS:
            stream = f"fire-{key}"
            index = INDEX[stream]
            actor = world["entities"].get(key, {})
            active = actor.get("phase") == "casting" if self.consistent else flags[index, ACTIVE]
            if not active or not actor.get("alive") or (self.consistent and not actor.get("present", True)):
                if not self.consistent and stream in previous:
                    emit("fire_ended", [key], source=key, stream_id=stream, ended_tick=tick)
                continue
            started = previous.get(stream, {}).get("started_tick", tick)
            if self.effects is not None:
                streams[stream] = self._current_stream(world, key, actor, previous.get(stream), started)
            else:
                row = state[index]
                start = row[:3] * 32
                streams[stream] = {"source": key, "start": start.tolist(), "end": (start + row[3:6] * 16).tolist(),
                                   "intended_end": (start + row[6:9] * 16).tolist(), "radius": float(max(0., row[9] * 2)),
                                   "effort": float(max(0., row[10] * 2)), "started_tick": started}
            if stream not in previous:
                emit("fire_started", [key], source=key, stream_id=stream, started_tick=tick)
        if self.consistent:
            for stream in sorted(previous.keys() - streams.keys()):
                key = previous[stream]["source"]
                emit("fire_ended", [key], source=key, stream_id=stream, ended_tick=tick)
        world["fire_streams"] = streams
        if self.effects is not None:
            self.effects.advance_fire(world, player_start, streams, tick, emit)
            return
        player = world["entities"]["han-li"]
        if player_alive_before_exposure is False:
            return
        alive_during_contact = player["alive"] if player_alive_before_exposure is None else player_alive_before_exposure
        contacts = set()
        if player.get("fire_exposure", 0.) > (0. if self.local_patrol else .02) and alive_during_contact:
            contacts = {key for key, stream in streams.items() if stream["effort"] > 0 and
                        _segment_distance_squared(player_start, player["position"], stream["start"], stream["end"])
                        < stream["radius"] ** 2}
        for stream in sorted(contacts - self.contacts):
            source = streams[stream]["source"]
            emit("fire_contact", ["han-li", source], source=source, target="han-li", stream_id=stream,
                 exposure=player["fire_exposure"] / len(contacts))
        for stream in sorted(self.contacts - contacts):
            source = stream.removeprefix("fire-")
            emit("fire_contact_ended", ["han-li", source], source=source, target="han-li", stream_id=stream)
        player["active_fire_streams"] = sorted(contacts)
        self.contacts = contacts

    def _current_stream(self, world, key, actor, previous, started):
        if key in self.codec.fire_aims:
            field, aim = self.codec.fire_aims[key]
            actor = {**actor, field: aim}
            actor.pop("fire_aim" if field == "fire_direction" else "fire_direction", None)
        start, heading = _fire_axis(world, actor)
        crow = key.startswith("crow")
        reach = max(0., actor.get("fire_reach", 20. if crow else 13.))
        intended = [a + b * reach for a, b in zip(start, heading, strict=True)]
        start = list(start)
        if previous and previous["start"] == start and previous["intended_end"] == intended:
            end = previous["end"]
        else:
            length = _ground_limit(world, start, heading, reach)
            end = [a + b * length for a, b in zip(start, heading, strict=True)]
        return {"source": key, "start": start, "end": end, "intended_end": intended,
                "radius": actor.get("fire_radius", .90 if crow else .72),
                "effort": actor.get("fire_effort", 1.45 if crow else 1.75), "started_tick": started}

    def _smoke(self, world, state, flags, tick):
        clouds = {}
        for key in PINES:
            index = INDEX[f"smoke-{key}"]
            row = state[index]
            position = (row[:3] * 32).tolist()
            region = region_at(world, position)
            if flags[index, ACTIVE] and region and row[3] > 0.:
                count = max(1, min(48, round(float(row[4]) * 16)))
                density = min(1., float(row[3]))
                for i in range(count):
                    identity = f"smoke:{key}:{i}"
                    clouds[identity] = {"id": identity, "source_id": key, "region_id": region,
                                        "density": density, "position": position,
                                        "started_tick": world["smoke"].get(identity, {}).get("started_tick", tick)}
        world["smoke"] = clouds
