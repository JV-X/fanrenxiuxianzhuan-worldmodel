"""参考领域与世界时钟的接线。旧区块的自然物理回放不重复调用这里。"""

from dataclasses import dataclass
from importlib import import_module
from typing import TYPE_CHECKING

from worldmodel.schema.protocol import Event
from worldmodel.schema.units import chunk_at
from worldmodel.sim.cultivation_environment import SpiritDraw, allocate_spirit
from worldmodel.sim.geometry import add, box_contact, scale, subtract
from worldmodel.sim.m2_cast_queue import CastQueue, validate_cast_intent
from worldmodel.sim.m2_formation_signals import emit_formation_pulse
from worldmodel.sim.m2_item_custody import release_dead_carriers
from worldmodel.sim import m2_initiation, m2_retreat
from worldmodel.sim.m2_ecology import reserved_wildlife_identity
from worldmodel.sim.m2_signals import emit_notice
from worldmodel.sim.m2_spell_field import apply_field_cast, validate_field_cast

if TYPE_CHECKING:
    from worldmodel.schema.ledger import CultivationLedger, WorldRecords
    from worldmodel.schema.protocol import Action
    from worldmodel.schema.world_state import WorldState


_COMPONENTS = {
    "atmosphere": ("m2_atmosphere", "Atmosphere"),
    "caves": ("m2_caves", "Caves"),
    "ecology": ("m2_ecology", "Ecology"),
    "magic": ("m2_magic", "MagicState"),
    "materials": ("m2_materials", "Materials"),
    "player_sense": ("m2_player_sense", "PlayerSense"),
    "relics": ("m2_relics", "Relics"),
    "resources": ("m2_resources", "Resources"),
    "sea_weather": ("m2_sea_weather", "SeaWeather"),
    "society": ("m2_society", "Society"),
}
_ACTION_DOMAINS = ("relics", "resources", "society", "player_sense")
_CARGO_MOTION = {"pickup", "drop", "throw", "move", "run", "crouch", "jump", "fly", "land", "waypoint", "push"}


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
        self.matter_thermal = None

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
                if (not saved and component.temporary_fields
                        or any(not field.active_at(world.tick) for field in component.temporary_fields.values())):
                    raise ValueError("临时术法场只能从匹配世界时点的存档恢复")
                world.magic_state = component
            else:
                if name == "sea_weather":
                    world.sea_weather = component
                if name in {"ecology", "resources", "relics"}:
                    component_tick = component.tick if name == "ecology" else component.last_tick
                    if component_tick != world.tick:
                        raise ValueError(f"{name} 的结算时间不等于当前世界步")
                if name == "relics" and not saved and any(
                    row["active"] and row["disc"] is not None for row in component.formations.values()
                ):
                    raise ValueError("千音幻化阵须在开局后登记阵盘和操作者再开启")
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
        relics = self.components.get("relics")
        if relics is not None and next(relics.inoperable_formations(world, ledger), None) is not None:
            raise ValueError("运行中的千音幻化阵与存档中的阵盘状态不一致")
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
            if creature.born_at is not None:
                before = ledger.inspect(identity, creature.born_at - 1)
                born = ledger.inspect(identity, creature.born_at)
                if before is not None or born is None or born["kind"] != "creature" or not born["alive"]:
                    raise ValueError(f"新生灵兽 {identity} 与出生流水不一致")
        for identity, drop in ecology.drops().items():
            death = drop["death_tick"]
            x, _, z = drop["position"]
            if (ledger.inspect(identity, death - 1) is not None
                    or ledger.inspect(identity, death) != {
                        "kind": "item", "region": chunk_at(x, z), "holder": None,
                    }):
                raise ValueError(f"生态掉落 {identity} 与死亡当步的流水不一致")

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
                if isinstance(identity, str) and identity.startswith(("m2:player-breakthrough:", m2_retreat.MILESTONE_PREFIX)):
                    raise ValueError("突破里程碑由修为结算写入账本")
                if identity == m2_initiation.IDENTITY:
                    raise ValueError("引气里程碑由修为结算写入账本")
                if isinstance(identity, str) and identity.startswith("m2:relic:break:"):
                    raise ValueError("破阵里程碑由阵法结算写入账本")
                if (isinstance(identity, str) and raw.get("kind") in ("spawn_creature", "spawn_item", "milestone")
                        and reserved_wildlife_identity(identity)):
                    raise ValueError("生态新生和掉落由推演写入账本")

        validated = []
        field_actions: dict[str, int] = {}
        for action in actions:
            if not isinstance(action, dict) or not isinstance(action.get("kind"), str):
                raise ValueError("修仙场景动作缺少 kind")
            kind = action["kind"]
            if kind == "set_retreat" or (kind == "breakthrough" and "actor" in action):
                if ecology is None:
                    raise ValueError("修士闭关需要已配置的生态场景")
                validated.append(SceneAction("retreat", m2_retreat.validate_action(action)))
                continue
            if kind in ("breakthrough", m2_initiation.ACTION):
                if action.keys() != {"kind"}:
                    raise ValueError(f"{kind} 不接受额外字段")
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
            if kind == "cast_field" and world.magic_state is not None:
                data = validate_field_cast(action)
                identity = data["source_id"]
                if identity in field_actions:
                    previous = validated[field_actions[identity]].data
                    if previous | {"strength": data["strength"]} != data:
                        raise ValueError("同一步同来源的术法场须有一致的通道、范围和时长")
                    previous["strength"] = max(previous["strength"], data["strength"])
                else:
                    field_actions[identity] = len(validated)
                    validated.append(SceneAction("field_magic", data))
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
        relics = self.components.get("relics")
        if relics is not None and relics.stored:
            # 在写入回放历史之前拒绝对储物袋内物品的普通搬运动作。
            actions = tuple(action for action in actions
                            if action.target not in relics.stored or action.kind not in _CARGO_MOTION)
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
        practice = world.cultivation_practice
        player = world.entities.get("player")
        if practice is None or player is None:
            return {"kind": "breakthrough", "applied": False, "reason": "requirements_not_met"}
        cost, reason = m2_retreat.breakthrough_cost(
            world, player.pos, realm=practice.realm, mana=practice.mana, progress=practice.progress,
            ready=player.health > 0 and player.stance == "ground",
        )
        if reason is not None:
            return {"kind": "breakthrough", "applied": False, "reason": reason}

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
                player_impulse: float = 0., player_breath: float | None = None) -> tuple[dict, ...]:
        ledger = records.cultivation
        self._sync_player_identity(world, ledger)
        release_dead_carriers(world, ledger)
        relics = self.components.get("relics")
        sense = self.components.get("player_sense")
        resources = self.components.get("resources")
        player_draw = None
        if player_breath is not None:
            if resources is not None:
                player_draw = resources.player_breath(world, ledger, player_breath)
            else:
                practice = world.cultivation_practice
                if practice.realm > 0 and (practice.mana < practice.mana_cap or practice.progress < 1):
                    player_draw = SpiritDraw(world.entities["player"].pos, player_breath, player_breath, practice.breathe)

        results = relics.close_inoperable_formations(world, ledger) if relics is not None else []

        def settle_breathing(npc_draws):
            if player_draw is not None:
                npc_draws.append(player_draw)
            if resources is not None:
                resources.allocate_breathing(world, npc_draws)
            else:
                allocate_spirit(world, npc_draws)
            if sense is not None:
                results.extend(sense.advance(world, ledger))

        ecology = self.components.get("ecology")
        if ecology is not None:
            events = ecology.step(world, sounds=(*records.transients.values(), *natural_events),
                                  offscreen=records.offscreen, allocate_breaths=settle_breathing)
            if events:
                batch = ledger.prepare(world.tick, events)
                ledger.commit(world.tick, batch)
                fallen = set()
                for event in batch.events.values():
                    if event.kind == "kill_creature":
                        fallen.add(event.identity)
                    elif event.kind == "spawn_creature" and event.identity.endswith(":nascent_soul"):
                        body = event.identity.removesuffix(":nascent_soul")
                        if body in fallen:
                            emit_notice(world, records, natural_events, "nascent_soul_escape", body,
                                        event.event_id, ecology.creatures[event.identity].position)
        else:
            settle_breathing([])
        if resources is not None:
            resources.advance(world, ledger, natural_events=natural_events)

        if world.magic_state is not None:
            _domain("magic").advance_magic(world)

        def release_spell(world, spell):
            player = world.entities.get("player")
            target = world.entities.get(spell["target"])
            if relics is not None and player is not None and target is not None:
                delta = subtract(spell.get("aim", target.pos), player.pos)
                contact = box_contact(player.pos, delta, target.pos, target.half)
                if contact is not None:
                    endpoint = add(player.pos, scale(delta, contact.fraction))
                    if relics.formation_occlusion(player.pos, endpoint, tick=world.tick)["physical"] >= 1.:
                        return {"applied": False, "reason": "blocked", "spell": spell["spell"], "target": target.id}
            magic = _domain("magic")
            thermal = self.matter_thermal if self.matter_thermal is not None else magic.reference_thermal
            result = magic.apply_magic(world, spell, thermal=thermal)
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
            # 同一步的上一动作可能已经损坏阵盘，后续动作要读取更新后的阵面。
            if relics is not None:
                results.extend(relics.close_inoperable_formations(world, ledger))
            if action.domain == "society":
                social_actions.append(action.data)
            elif action.domain == "retreat":
                result = m2_retreat.apply(world, ledger, ecology, action.data)
                results.append(result)
                if result.get("realm") == 4:
                    actor = ecology.creatures[result["actor"]]
                    emit_notice(world, records, natural_events, "nascent_soul_omen", actor.id,
                                result["event_id"], actor.position)
            elif action.domain == "practice":
                result = (m2_initiation.apply(world, ledger, health_before=health_before)
                          if action.data["kind"] == m2_initiation.ACTION else self._breakthrough(world, ledger))
                results.append(result)
                if result.get("realm") == 4:
                    emit_notice(world, records, natural_events, "nascent_soul_omen", "player",
                                result["event_id"], world.entities["player"].pos)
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
            elif action.domain == "field_magic":
                pending = self.casting is not None and self.casting.pending is not None
                result = apply_field_cast(world, action.data, busy=pending)
                results.append(result)
                if result["applied"]:
                    field = world.magic_state.temporary_fields[result["source_id"]]
                    event = Event(world.tick, "spell_field", "player", result["source_id"], field.source.position,
                                  field.source.strength, field.end_tick - world.tick)
                    if records.emit(event):
                        natural_events.append(event)
                    if sense is not None:
                        sense.note_attack(world)
            elif action.domain == "relics":
                result = relics.apply(world, ledger, action.data, landing_entities=landing_entities)
                results.append(result)
                if result.get("signal_energy"):
                    formation = action.data["formation"]
                    emit_formation_pulse(world, records, natural_events, formation, relics.formations[formation])
                elif result.get("applied") and result["kind"] == "break_formation":
                    formation = action.data["formation"]
                    emit_notice(world, records, natural_events, "formation_break", formation,
                                result["event_id"], relics.formations[formation]["position"])
                elif result.get("applied") and result["kind"] == "teleport":
                    emit_notice(world, records, natural_events, "portal_travel", "player",
                                result["event_id"], world.entities["player"].pos)
            elif action.domain == "player_sense":
                results.append(sense.apply(world, ledger, action.data, offscreen=records.offscreen))
            else:
                results.append(self.components[action.domain].apply(world, ledger, action.data))

        if relics is not None:
            results.extend(relics.advance(world, ledger))
        materials = self.components.get("materials")
        if materials is not None:
            materials.after_actions(world, ledger, results)
        if actions or self.casting is not None or world.magic_state is not None:
            self._sync_player_identity(world, ledger)
            release_dead_carriers(world, ledger)
        society = self.components.get("society")
        if society is not None:
            results.extend(society.advance(world, ledger))
            results.extend({"kind": "flight_permission", **society.check_flight(world, ledger, actor)}
                           for actor in rejected_flights)
            results.extend(society.apply(world, ledger, action) for action in social_actions)
        return tuple(results)
