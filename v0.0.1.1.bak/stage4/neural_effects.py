"""将同一步的几何、伤害和蓄热连到同一份 F 权重。"""

from dataclasses import dataclass

from stage2.actions import MAX_PINE_HEAT
from stage2.simulator import TICK_RATE

from .world_thermal import _burn_features, _dot, _exposure, _heat_features, _limit, _wet_features


FLIGHT_FIELDS = ("player.cruise_acceleration", "player.boost_acceleration", "player.brake_acceleration",
                 "player.cruise_speed", "player.cruise_injury", "player.boost_speed", "player.boost_injury")
EFFECT_SHAPES = {
    "effect_damage": (2, 2),
    "effect_player": (2,),
    "effect_heat": (4,),
    "effect_burn": (3,),
    "effect_ignition": (3,),
    "effect_lightning": (1,),
    "effect_spell_heat": (1,),
    "effect_motion": (len(FLIGHT_FIELDS) + 2,),
    "effect_wet": (4,),
}


@dataclass(frozen=True)
class LearnedEffects:
    damage: object
    player: object
    heat: object
    burn: object
    ignition: object
    lightning: object
    spell_heat: object
    motion: object
    wet: object

    def flight_weights(self):
        return dict(zip(FLIGHT_FIELDS, map(float, self.motion[:len(FLIGHT_FIELDS)]), strict=True))

    def recover_beast(self, key, actor):
        rate = self.motion[-1 if key.startswith("crow") else -2]
        actor["injury"] = max(0., actor["injury"] - float(rate) / TICK_RATE)

    def spell_damage(self, slot, effort, actor):
        if actor["kind"] == "pine":
            return 0.
        injury = actor["injury"]
        return _limit(_dot((effort, effort * injury), self.damage[slot]), 1. - injury)

    def ignite(self, tree, key, tick, emit):
        boundary = _dot((1., tree["moisture"]), self.ignition[:2])
        if not tree["burning"] and tree["heat"] >= boundary:
            tree.update(burning=True, scorched=True, fire=float(self.ignition[2]))
            emit("pine_ignited", [key], target=key, at_tick=tick)

    def advance_moisture(self, world):
        for tree in world["entities"].values():
            if tree["kind"] == "pine" and tree["region"] in world["weather"]:
                weather = world["weather"][tree["region"]]
                change = float(_dot(_wet_features(weather), self.wet)) / TICK_RATE
                tree["moisture"] = _limit(tree["moisture"] + change)

    def advance_fire(self, world, player_start, streams, tick, emit):
        player = world["entities"]["han-li"]
        if player["alive"]:
            self._advance_player(player, player_start, streams, tick, emit)
        for key, tree in sorted(world["entities"].items()):
            if tree["kind"] == "pine" and tree["alive"]:
                self._advance_tree(tree, key, streams, tick, emit)

    def _advance_player(self, player, start, streams, tick, emit):
        contacts = {}
        for key, line in streams.items():
            exposure = _exposure(line["start"], line["end"], line["radius"], line["effort"],
                                 movement=(start, player["position"]))
            if exposure > 0.:
                contacts[key] = exposure
        previous = set(player.get("active_fire_streams", ()))
        for key in sorted(contacts.keys() - previous):
            source = streams[key]["source"]
            emit("fire_contact", ["han-li", source], source=source, target="han-li",
                 stream_id=key, exposure=contacts[key])
        for key in sorted(previous - contacts.keys()):
            source = key.removeprefix("fire-")
            emit("fire_contact_ended", ["han-li", source], source=source, target="han-li", stream_id=key)
        exposure = sum(contacts.values())
        injury = _limit(player["injury"] + float(_dot((exposure, float(exposure == 0.)), self.player)) / TICK_RATE)
        player.update(fire_exposure=exposure, active_fire_streams=sorted(contacts), injury=injury)
        if injury >= 1.:
            player.update(alive=False, phase="dead", death_cause="ordinary", death_tick=tick,
                          velocity=[0.] * 3)
            emit("entity_death", ["han-li"], target_id="han-li", death_cause="ordinary", death_tick=tick)

    def _advance_tree(self, tree, key, streams, tick, emit):
        x, y, z = tree["position"]
        exposure = sum(_exposure(line["start"], line["end"], line["radius"] + .48, line["effort"],
                                 point=(x, y + 1.1, z)) for line in streams.values())
        moisture = tree["moisture"]
        rate = float(_dot(_heat_features(exposure, moisture), self.heat))
        tree.update(heat=_limit(tree["heat"] + rate / TICK_RATE, MAX_PINE_HEAT), fire_exposure=exposure)
        if tree["burning"]:
            rate = float(_dot(_burn_features(exposure, moisture), self.burn))
            tree["fire"] = _limit(tree["fire"] + rate / TICK_RATE)
            if tree["fire"] == 0.:
                tree["burning"] = False
                emit("pine_extinguished", [key], target=key, at_tick=tick)
        else:
            tree["fire"] = 0.
            self.ignite(tree, key, tick, emit)
