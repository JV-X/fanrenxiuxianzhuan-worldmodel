"""M2 场景内材质状态，以实体身份保存。"""

from dataclasses import asdict, dataclass, field

from worldmodel.schema.cultivation_ledger import identity_key
from worldmodel.schema.units import DT
from worldmodel.schema.world_state import finite_number


_BRITTLE_MATERIALS = {"metal", "rock"}
_MIASMA_RATE = .5
_MAX_COLUMN_CRACKS_PER_TICK = .25


def _fraction(value):
    if not finite_number(value) or not 0. <= value <= 1.:
        raise ValueError("材质状态须在 0 至 1 之间")
    return float(value)


def _table(value):
    if not isinstance(value, dict) or any(
        not isinstance(identity, str) or not identity or identity.strip() != identity for identity in value
    ):
        raise ValueError("材质状态须按非空实体编号配置")
    return value


def _sealed_in(world, entity):
    seen = {entity.id}
    while entity.attached_to is not None or entity.container_id is not None:
        parent = world.entities.get(entity.attached_to or entity.container_id)
        if parent is None or parent.id in seen:
            break
        if parent.id == entity.container_id and parent.sealed and parent.integrity > 0.:
            return True
        seen.add(parent.id)
        entity = parent
    return False


@dataclass(slots=True)
class _Target:
    brittleness: float = 0.
    corrosion: float = 0.
    toxin: float = 0.


@dataclass(slots=True)
class _Column:
    entity: str
    rated_cost: float
    cracks: float = 0.
    revision: int = 0

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or not {"entity", "rated_cost"} <= data.keys() <= cls.__dataclass_fields__.keys():
            raise ValueError("阵柱须配置实体和额定负载")
        entity = identity_key(data["entity"])
        rated_cost = data["rated_cost"]
        revision = data.get("revision", 0)
        if not finite_number(rated_cost) or not 0. < rated_cost <= 2**31 - 1:
            raise ValueError("阵柱额定负载须为正数")
        if type(revision) is not int or not 0 <= revision <= 2**31 - 1:
            raise ValueError("无效的阵柱修葺版本")
        return cls(entity, float(rated_cost), _fraction(data.get("cracks", 0.)), revision)


@dataclass(slots=True)
class Materials:
    targets: dict[str, _Target] = field(default_factory=dict)
    resistances: dict[str, float] = field(default_factory=dict)
    columns: dict[str, _Column] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict) or data.keys() - {"targets", "resistances", "columns"}:
            raise ValueError("无效的材质领域字段")
        targets = {}
        for identity, state in _table(data.get("targets", {})).items():
            if not isinstance(state, dict) or state.keys() - _Target.__dataclass_fields__.keys():
                raise ValueError("无效的材质目标状态")
            targets[identity] = _Target(**{name: _fraction(value) for name, value in state.items()})
        resistances = {identity: _fraction(value) for identity, value in _table(data.get("resistances", {})).items()}
        columns = {identity_key(identity): _Column.from_dict(row)
                   for identity, row in _table(data.get("columns", {})).items()}
        if len({column.entity for column in columns.values()}) != len(columns):
            raise ValueError("同一阵柱实体只可用于一座阵法")
        return cls(targets, resistances, columns)

    def to_dict(self):
        return {
            "targets": {identity: asdict(state) for identity, state in sorted(self.targets.items())},
            "resistances": dict(sorted(self.resistances.items())),
            "columns": {identity: asdict(column) for identity, column in sorted(self.columns.items())},
        }

    def update_brittleness(self, world, entity, atmosphere):
        if entity.material not in _BRITTLE_MATERIALS:
            return 0.
        local_temp = (world.ambient(entity.pos).temp if atmosphere is None
                      else atmosphere.sample(world, entity.pos)["temperature_c"])
        temperature = min(entity.temp, local_temp)
        # 表温低于 -10°C 后逐渐变脆，-70°C 达到本材质的最大脆化。
        brittleness = min(1., max(0., (-10. - temperature) / 60.))
        if brittleness or entity.id in self.targets:
            self.targets.setdefault(entity.id, _Target()).brittleness = brittleness
        return brittleness

    def advance(self, world, atmosphere):
        if atmosphere is None and not self.targets:
            return
        for entity in world.entities.values():
            resistance = self.resistances.get(entity.id, 0.)
            dose_possible = atmosphere is not None and resistance < 1. and entity.integrity > 0.
            concentration = atmosphere.sample(world, entity.pos)["miasma"] if dose_possible else 0.
            exposure = concentration - resistance
            actor = entity.material == "flesh" or entity.kind in {"player", "character"}
            if exposure <= 0. or _sealed_in(world, entity) or (actor and entity.health <= 0.):
                state = self.targets.get(entity.id)
                if actor and state is not None and state.toxin > 0.:
                    state.toxin = max(0., state.toxin - .01 * DT)
                continue
            state = self.targets.setdefault(entity.id, _Target())
            dose = exposure * _MIASMA_RATE * DT
            if actor:
                state.toxin = min(1., state.toxin + dose)
            else:
                state.corrosion = min(1., state.corrosion + dose)

    def fail_overloaded_columns(self, world):
        if not self.columns:
            return
        relics = world.cultivation_runtime.components.get("relics")
        if relics is None:
            return
        for identity, column in sorted(self.columns.items()):
            formation = relics.formations.get(identity)
            if formation is None or not formation["active"] or formation["active_since"] >= world.tick:
                continue
            pillar = world.entities.get(column.entity)
            if pillar is None or pillar.material != "rock" or not pillar.static or not pillar.solid:
                continue
            load = min(formation["cost"], formation["energy"])
            excess = load - column.rated_cost
            if excess <= 0.:
                continue
            severity = min(excess, column.rated_cost) / column.rated_cost
            column.cracks = min(1., column.cracks + _MAX_COLUMN_CRACKS_PER_TICK * severity)
            if column.cracks >= 1.:
                formation.update(active=False, broken=True, energy=0)
                yield identity, pillar, column.revision

    def after_actions(self, world, _ledger, results):
        if not self.columns:
            return
        relics = world.cultivation_runtime.components.get("relics")
        if relics is None:
            return
        for identity, column in sorted(self.columns.items()):
            formation = relics.formations.get(identity)
            if formation is None or formation["revision"] == column.revision:
                continue
            was_fractured = column.cracks >= 1.
            column.revision = formation["revision"]
            column.cracks = 0.
            if not was_fractured:
                continue
            pillar = world.entities.get(column.entity)
            if pillar is not None and pillar.material == "rock" and pillar.static:
                pillar.integrity = 1.
                pillar.solid = True
                results.append({"kind": "formation_column_repaired", "formation": identity, "target": pillar.id,
                                "event_id": f"materials:repair:{identity}:{column.revision}"})
