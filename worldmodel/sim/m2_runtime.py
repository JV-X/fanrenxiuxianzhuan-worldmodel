"""参考领域与世界时钟的接线。旧区块的自然物理回放不重复调用这里。"""

from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING

from worldmodel.schema.protocol import Event
from worldmodel.schema.units import chunk_at
from worldmodel.sim.cultivation_environment import sample_field
from worldmodel.sim.geometry import add, box_contact, scale, subtract
from worldmodel.sim.m2_cast_queue import CastQueue, validate_cast_intent

if TYPE_CHECKING:
    from worldmodel.schema.ledger import CultivationLedger, WorldRecords
    from worldmodel.schema.protocol import Action
    from worldmodel.schema.world_state import WorldState


_COMPONENTS = {
    "atmosphere": ("m2_atmosphere", "Atmosphere"),
    "ecology": ("m2_ecology", "Ecology"),
    "magic": ("m2_magic", "MagicState"),
    "materials": ("m2_materials", "Materials"),
    "player_sense": ("m2_player_sense", "PlayerSense"),
    "relics": ("m2_relics", "Relics"),
    "resources": ("m2_resources", "Resources"),
    "society": ("m2_society", "Society"),
}
_ACTION_DOMAINS = ("relics", "resources", "society", "player_sense")


def _domain(name: str):
    module, _ = _COMPONENTS[name]
    return import_module(f"worldmodel.sim.{module}")


@dataclass(frozen=True, slots=True)
class SceneAction:
    domain: str
    data: dict


class CultivationRuntime:
    def __init__(self, components: dict, *, geography: bool = False, geography_seafloor: bool = True,
                 casting: CastQueue | None = None) -> None:
        self.components = components
        self.geography = geography
        self.geography_seafloor = geography_seafloor
        self.casting = casting

    @classmethod
    def from_dict(cls, world: "WorldState", data: object, *, saved: bool = False) -> "CultivationRuntime":
        if not isinstance(data, dict) or data.keys() - (_COMPONENTS.keys() | {"geography", "geography_seafloor", "casting"}):
            raise ValueError("m2_world 含未知参考领域")
        geography = data.get("geography", False)
        if type(geography) is not bool:
            raise ValueError("geography 必须为布尔值")
        geography_seafloor = data.get("geography_seafloor", not saved)
        if "geography_seafloor" in data and (not saved or not geography or type(geography_seafloor) is not bool):
            raise ValueError("存档中的海床配置不匹配")
        if "casting" in data and (not saved or "magic" not in data):
            raise ValueError("casting 只有已保存的施法场景可以恢复")
        casting = CastQueue.from_dict(data["casting"]) if "casting" in data else None
        if casting is not None and casting.pending is not None and casting.pending.release_tick <= world.tick:
            raise ValueError("存档仍有已到期的前摇")
        components = {}
        for name, config in data.items():
            if name in {"geography", "geography_seafloor", "casting"}:
                continue
            if not saved and name == "society" and isinstance(config, dict) and "state" in config:
                raise ValueError("开局不能注入已结算的事件状态")
            component = getattr(_domain(name), _COMPONENTS[name][1]).from_dict(config)
            if name == "magic":
                world.magic_state = component
            else:
                if name in {"ecology", "resources", "relics"}:
                    component_tick = component.tick if name == "ecology" else component.last_tick
                    if component_tick != world.tick:
                        raise ValueError(f"{name} 的结算时间不等于当前世界步")
                if name == "ecology" and not saved and any(
                    creature.registered or creature.death_tick is not None for creature in component.creatures.values()
                ):
                    raise ValueError("开局不能注入已登记或死亡的生态生物")
                components[name] = component
        return cls(components, geography=geography, geography_seafloor=geography_seafloor, casting=casting)

    def to_dict(self, world: "WorldState") -> dict:
        state = {name: component.to_dict() for name, component in self.components.items()}
        if self.geography:
            state["geography"] = True
            state["geography_seafloor"] = self.geography_seafloor
        if self.casting is not None:
            state["casting"] = self.casting.to_dict()
        if world.magic_state is not None:
            state["magic"] = world.magic_state.to_dict()
        return state

    def validate_loaded(self, world: "WorldState", ledger: "CultivationLedger") -> None:
        ecology = self.components.get("ecology")
        if ecology is None:
            return
        for identity, creature in ecology.creatures.items():
            state = ledger.inspect(identity, world.tick)
            if not creature.registered:
                if state is not None:
                    raise ValueError(f"未登记的生态生物 {identity} 已占用全局身份")
                continue
            region = chunk_at(creature.position[0], creature.position[2])
            if (state is None or state["kind"] != "creature"
                    or state["alive"] != creature.alive or state["region"] != region):
                raise ValueError(f"生态生物 {identity} 与全局流水不一致")

    def prepare(self, world: "WorldState", actions: object, manual_events: object) -> tuple[SceneAction, ...]:
        if not isinstance(actions, list):
            raise ValueError("m2_actions 必须为对象数组")
        ecology = self.components.get("ecology")
        if ecology is not None and isinstance(manual_events, list):
            reserved = ecology.creatures.keys() | {f"{identity}:nascent_soul" for identity in ecology.creatures}
            if any(isinstance(raw, dict) and (
                isinstance(raw.get("identity"), str) and raw["identity"] in reserved
                or isinstance(raw.get("event_id"), str) and raw["event_id"].startswith("ecology:")
            ) for raw in manual_events):
                raise ValueError("生态管理的生物由推演写入账本")
        if isinstance(manual_events, list):
            society = _domain("society") if "society" in self.components else None
            for raw in manual_events:
                if not isinstance(raw, dict):
                    continue
                if society and any(society.owned_identity(raw.get(key)) for key in ("identity", "event_id")):
                    raise ValueError("城池和秘境里程碑由社会规则写入账本")
                event_id, identity = raw.get("event_id"), raw.get("identity")
                if isinstance(event_id, str) and event_id.startswith(("relic:", "practice:", "runtime:")):
                    raise ValueError("修仙结算的保留事件编号")
                if isinstance(identity, str) and identity.startswith("m2:player-breakthrough:"):
                    raise ValueError("突破里程碑由修为结算写入账本")

        validated = []
        for action in actions:
            if not isinstance(action, dict) or not isinstance(action.get("kind"), str):
                raise ValueError("修仙场景动作缺少 kind")
            kind = action["kind"]
            if kind == "breakthrough":
                if action.keys() != {"kind"}:
                    raise ValueError("breakthrough 不接受额外字段")
                validated.append(SceneAction("practice", dict(action)))
                continue
            if kind == "begin_cast" and world.magic_state is not None:
                validate_cast_intent(action)
                validated.append(SceneAction("casting", dict(action)))
                continue
            if kind == "cast" and world.magic_state is not None:
                _domain("magic").validate_magic(action)
                validated.append(SceneAction("magic", dict(action)))
                continue
            for name in _ACTION_DOMAINS:
                if name in self.components and kind in _domain(name).ACTIONS:
                    prepared = _domain(name).validate_action(action)
                    validated.append(SceneAction(name, prepared if prepared is not None else dict(action)))
                    break
            else:
                raise ValueError(f"当前场景不支持修仙动作 {kind}")
        return tuple(validated)

    def restrict_natural(self, world: "WorldState", actions: tuple["Action", ...]) -> tuple[tuple["Action", ...], tuple[str, ...]]:
        society = self.components.get("society")
        if society is None:
            return actions, ()
        allowed, denied = [], []
        for action in actions:
            if action.kind in {"fly", "waypoint"} and society.flight_restriction(world, action.target):
                denied.append(action.target)
            else:
                allowed.append(action)
        return tuple(allowed), tuple(dict.fromkeys(denied))

    @staticmethod
    def _breakthrough(world: "WorldState", ledger: "CultivationLedger") -> dict:
        practice, field = world.cultivation_practice, world.cultivation_field
        player = world.entities.get("player")
        if (practice is None or field is None or player is None or player.health <= 0
                or player.stance != "ground" or practice.progress < 1 or not 1 <= practice.realm < 4):
            return {"kind": "breakthrough", "applied": False, "reason": "requirements_not_met"}
        cost = practice.mana_cap * .5
        if practice.mana < cost:
            return {"kind": "breakthrough", "applied": False, "reason": "insufficient_mana"}
        if sample_field(field, world, player.pos)["spirit"] < .4:
            return {"kind": "breakthrough", "applied": False, "reason": "spirit_too_low"}

        new_realm = practice.realm + 1
        identity = f"m2:player-breakthrough:{new_realm}"
        if ledger.inspect(identity, world.tick) is not None:
            return {"kind": "breakthrough", "applied": False, "reason": "already_recorded"}
        region = chunk_at(player.pos[0], player.pos[2])
        event_id = f"practice:breakthrough:{new_realm}"
        batch = ledger.prepare(world.tick, [
            {"kind": "milestone", "event_id": event_id, "identity": identity, "region": region},
        ])
        practice.mana -= cost
        practice.realm = new_realm
        practice.progress = 0.
        practice.meditating = False
        ledger.commit(world.tick, batch)
        return {"kind": "breakthrough", "applied": True, "realm": new_realm, "event_id": event_id}

    @staticmethod
    def _sync_player_identity(world: "WorldState", ledger: "CultivationLedger") -> None:
        identity = "m2:player"
        state = ledger.inspect(identity, world.tick)
        player = world.entities.get("player")
        if state is None or state.get("kind") != "creature" or not state["alive"] or player is None:
            return
        region = chunk_at(player.pos[0], player.pos[2])
        events = []
        if region != state["region"]:
            events.append({"kind": "move_creature", "event_id": f"runtime:player:{world.tick}:move",
                           "identity": identity, "region": region})
        if player.health <= 0 or player.integrity <= 0:
            events.append({"kind": "kill_creature", "event_id": f"runtime:player:{world.tick}:death",
                           "identity": identity})
        if events:
            ledger.commit(world.tick, ledger.prepare(world.tick, events))

    @staticmethod
    def _note_spell(world: "WorldState", records: "WorldRecords", result: dict) -> None:
        if result.get("applied"):
            identities = {result["target"], *result.get("effects", {}).get("charges", {})}
            for identity in identities:
                entity = world.entities.get(identity)
                if entity is not None:
                    records.influenced_regions.add(chunk_at(entity.pos[0], entity.pos[2]))

    def advance_environment(self, world: "WorldState") -> None:
        atmosphere = self.components.get("atmosphere")
        if atmosphere is not None:
            atmosphere.step(world)
        materials = self.components.get("materials")
        if materials is not None:
            materials.advance(world, atmosphere)

    def advance(self, world: "WorldState", records: "WorldRecords", actions: tuple[SceneAction, ...],
                natural_events=(), rejected_flights=(), *, health_before: float = 0.,
                player_impulse: float = 0.) -> tuple[dict, ...]:
        ledger = records.cultivation
        self._sync_player_identity(world, ledger)
        sense = self.components.get("player_sense")
        results = sense.advance(world, ledger) if sense is not None else []
        ecology = self.components.get("ecology")
        if ecology is not None:
            events = ecology.step(world, sounds=(*records.transients.values(), *natural_events),
                                  offscreen=records.offscreen)
            if events:
                ledger.commit(world.tick, ledger.prepare(world.tick, events))
        resources = self.components.get("resources")
        if resources is not None:
            resources.advance(world, ledger, natural_events=natural_events)

        if world.magic_state is not None:
            _domain("magic").advance_magic(world)
        relics = self.components.get("relics")

        def release_spell(world, spell):
            player = world.entities.get("player")
            target = world.entities.get(spell["target"])
            if relics is not None and player is not None and target is not None:
                delta = subtract(spell.get("aim", target.pos), player.pos)
                contact = box_contact(player.pos, delta, target.pos, target.half)
                if contact is not None:
                    endpoint = add(player.pos, scale(delta, contact.fraction))
                    if relics.formation_occlusion(player.pos, endpoint)["physical"] >= 1.:
                        return {"applied": False, "reason": "blocked", "spell": spell["spell"], "target": target.id}
            result = _domain("magic").apply_magic(world, spell)
            self._note_spell(world, records, result)
            if sense is not None and result.get("applied"):
                sense.note_attack(world)
            return result

        if self.casting is not None:
            results.extend(self.casting.advance(world, health_before=health_before, impact=player_impulse,
                                                release_spell=release_spell))
        social_actions = []

        def landing_entities(world, coord):
            saved = records.offscreen.get(coord)
            return saved.entities.values() if saved is not None else world.initial_entities(coord).values()

        for action in actions:
            if action.domain == "society":
                social_actions.append(action.data)
            elif action.domain == "practice":
                result = self._breakthrough(world, ledger)
                results.append(result)
                if result.get("realm") == 4:
                    omen = Event(world.tick, "nascent_soul_omen", "player", result["event_id"],
                                 world.entities["player"].pos, ttl=120)
                    if records.emit(omen):
                        natural_events.append(omen)
            elif action.domain == "casting":
                if self.casting is None:
                    self.casting = CastQueue()
                results.append(self.casting.begin(world, action.data))
            elif action.domain == "magic":
                if self.casting is not None and self.casting.pending is not None:
                    results.append({"applied": False, "reason": "busy", "spell": action.data["spell"],
                                    "target": action.data["target"]})
                    continue
                results.append(release_spell(world, action.data))
            elif action.domain == "relics":
                results.append(relics.apply(world, ledger, action.data, landing_entities=landing_entities))
            elif action.domain == "player_sense":
                results.append(sense.apply(world, ledger, action.data, offscreen=records.offscreen))
            else:
                results.append(self.components[action.domain].apply(world, ledger, action.data))

        if relics is not None:
            results.extend(relics.advance(world, ledger))
        materials = self.components.get("materials")
        if materials is not None:
            materials.after_actions(world, ledger, results)
        society = self.components.get("society")
        if society is not None:
            results.extend(society.advance(world, ledger))
            results.extend({"kind": "flight_permission", **society.check_flight(world, ledger, actor)}
                           for actor in rejected_flights)
            results.extend(society.apply(world, ledger, action) for action in social_actions)
        return tuple(results)
