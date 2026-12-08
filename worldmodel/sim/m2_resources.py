"""修仙资源、掌天瓶、丹药与地火炼丹的参考结算。"""

from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from math import dist, floor, fsum

from worldmodel.chunks.macro_map import macro_climate
from worldmodel.chunks.m2_geography import permission_zone_at
from worldmodel.schema.cultivation_field import CultivationField
from worldmodel.schema.cultivation_ledger import CultivationLedger, identity_key
from worldmodel.schema.protocol import Event
from worldmodel.schema.units import AIR_CELL_M, Position, TICK_RATE, chunk_at
from worldmodel.schema.world_state import Ambient, Entity, WorldState, air_layer, finite_number, vector3
from worldmodel.sim.cultivation_environment import sample_field
from worldmodel.sim.stage_a_environment import _sun_and_moon


_REACH = 2.
_PILL_COOLDOWN = 2 * TICK_RATE
_DEFAULT_FIELD = CultivationField.from_dict({})


@dataclass(frozen=True, slots=True)
class Recipe:
    ingredient: str
    temperature: tuple[float, float]
    ticks: int
    recovery: float


_RECIPES = {
    "healing_pill": Recipe("spirit_herb", (160., 200.), 2 * TICK_RATE, 30.),
    "mana_pill": Recipe("spirit_herb", (210., 250.), 2 * TICK_RATE, 25.),
}
_ACTION_FIELDS = {
    "harvest_herb": frozenset(),
    "apply_green_liquid": frozenset(),
    "use_pill": frozenset(),
    "set_furnace_heat": frozenset({"temperature"}),
    "start_alchemy": frozenset({"recipe"}),
    "mine_vein": frozenset({"tool", "amount"}),
    "seal_goods": frozenset({"sealed"}),
    "exchange_goods": frozenset({"item", "amount", "side"}),
}
ACTIONS = frozenset(_ACTION_FIELDS)


def _object(value: object, label: str, fields: set[str] | None = None) -> dict:
    if not isinstance(value, dict) or (fields is not None and value.keys() - fields):
        raise ValueError(f"{label} 的字段不合法")
    return value


def _key(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{label} 须为首尾无空白的非空字符串")
    return value


def _count(value: object, label: str, *, minimum: int = 0, maximum: int | None = None) -> int:
    if type(value) is not int or value < minimum or (maximum is not None and value > maximum):
        raise ValueError(f"{label} 须为有效范围内的整数")
    return value


def _number(value: object, label: str, low: float, high: float) -> float:
    if not finite_number(value) or not low <= value <= high:
        raise ValueError(f"{label} 必须在 {low} 至 {high} 之间")
    return float(value)


def _fraction(value: object, label: str) -> float:
    return _number(value, label, 0., 1.)


def _clamp(value: float) -> float:
    return min(1., max(0., value))


def _position(data: dict) -> Position:
    return vector3(data.get("position"))


def validate_action(action: object) -> dict:
    data = _object(action, "资源动作")
    kind = data.get("kind")
    if not isinstance(kind, str) or kind not in ACTIONS:
        raise ValueError("未知资源动作类型")
    if data.keys() != {"kind", "target"} | _ACTION_FIELDS[kind]:
        raise ValueError(f"{kind} 的资源动作字段不匹配")
    target = _key(data["target"], "target") if kind == "use_pill" else identity_key(data["target"])
    result = {"kind": kind, "target": target}
    if kind == "set_furnace_heat":
        result["temperature"] = _number(data["temperature"], "temperature", 0., 1200.)
    elif kind == "start_alchemy":
        result["recipe"] = _key(data["recipe"], "recipe")
    elif kind == "mine_vein":
        result["tool"] = identity_key(data["tool"])
        result["amount"] = _count(data["amount"], "amount", minimum=1)
    elif kind == "seal_goods":
        if type(data["sealed"]) is not bool:
            raise ValueError("sealed 须为布尔值")
        result["sealed"] = data["sealed"]
    elif kind == "exchange_goods":
        if data["side"] not in ("buy", "sell"):
            raise ValueError("side 须为 buy 或 sell")
        result.update(item=_key(data["item"], "item"), side=data["side"],
                      amount=_count(data["amount"], "amount", minimum=1))
    return result


@dataclass(slots=True)
class Plant:
    position: Position
    item: str = "spirit_herb"
    progress: float = 0.
    growth_ticks: int = 90 * TICK_RATE
    regrow_ticks: int = 60 * TICK_RATE
    site_suitability: float = 1.
    generation: int = 0
    regrow_at: int | None = None

    @classmethod
    def from_dict(cls, site_id: str, raw: object) -> "Plant":
        data = _object(raw, "灵草", set(cls.__dataclass_fields__) | {"identity"})
        plant = cls(
            _position(data), _key(data.get("item", "spirit_herb"), "item"),
            _fraction(data.get("progress", 0.), "progress"),
            _count(data.get("growth_ticks", 90 * TICK_RATE), "growth_ticks", minimum=1, maximum=2**53),
            _count(data.get("regrow_ticks", 60 * TICK_RATE), "regrow_ticks", minimum=1),
            _fraction(data.get("site_suitability", 1.), "site_suitability"),
            _count(data.get("generation", 0), "generation"),
            None if data.get("regrow_at") is None else _count(data["regrow_at"], "regrow_at", minimum=1),
        )
        if "identity" in data and data["identity"] != plant.identity(site_id):
            raise ValueError("植株身份与生长代次不符")
        if plant.regrow_at is not None and plant.progress != 0.:
            raise ValueError("等待萌生的地块须为空")
        return plant

    def identity(self, site_id: str) -> str:
        return f"{site_id}#{self.generation}" if self.generation else site_id

    def request(self, world: WorldState) -> tuple[float, float]:
        if self.regrow_at is not None:
            if world.tick >= self.regrow_at:
                self.regrow_at = None
                self.generation += 1
            return 0., 0.
        if self.progress == 1. or self.site_suitability == 0.:
            return 0., 0.
        ambient, wetness = _site_conditions(world, self.position)
        warmth = _clamp(1. - abs(ambient.temp - 20.) / 25.)
        water = _clamp(max(wetness, ambient.rain) / .6)
        light = _clamp((ambient.light - .05) / .95)
        if not light * water * warmth:
            return 0., 0.
        spirit = _site_spirit(world, self.position)
        return spirit, min((1. - self.progress) * self.growth_ticks,
                           spirit * light * water * warmth * self.site_suitability)

    def grow(self, spirit: float) -> None:
        gain = spirit / self.growth_ticks
        self.progress = min(1., self.progress + gain)
        if gain > 0. and self.progress >= 1. - 1e-12:
            self.progress = 1.


@dataclass(slots=True)
class Tree:
    position: Position
    growth_ticks: int
    regrow_ticks: int
    progress: float = 0.
    root_health: float = 1.
    root_protection: float = .35
    char_scar: float = 0.
    trunk_char: float = 0.
    generation: int = 0
    burned_out: bool = False
    regrow_at: int | None = None

    @classmethod
    def from_dict(cls, site_id: str, raw: object) -> "Tree":
        data = _object(raw, "灵木", set(cls.__dataclass_fields__) | {"identity"})
        tree = cls(
            _position(data),
            _count(data.get("growth_ticks", 5 * 60 * TICK_RATE), "growth_ticks", minimum=1, maximum=2**53),
            _count(data.get("regrow_ticks", 60 * TICK_RATE), "regrow_ticks", minimum=1),
            _fraction(data.get("progress", 0.), "progress"),
            _fraction(data.get("root_health", 1.), "root_health"),
            _fraction(data.get("root_protection", .35), "root_protection"),
            _fraction(data.get("char_scar", 0.), "char_scar"),
            _fraction(data.get("trunk_char", 0.), "trunk_char"),
            _count(data.get("generation", 0), "generation"),
            data.get("burned_out", False),
            None if data.get("regrow_at") is None else _count(data["regrow_at"], "regrow_at", minimum=1),
        )
        if "identity" in data and data["identity"] != tree.identity(site_id):
            raise ValueError("灵木身份与生长代次不符")
        if (type(tree.burned_out) is not bool or tree.trunk_char > tree.char_scar
                or tree.burned_out != (tree.trunk_char == 1.)
                or (tree.burned_out and tree.progress != 0.)
                or (tree.regrow_at is not None) != (tree.burned_out and tree.root_health > 0.)):
            raise ValueError("灵木的焦痕、根系和萌生时点不一致")
        return tree

    def identity(self, site_id: str) -> str:
        return f"{site_id}#{self.generation}" if self.generation else site_id

    def advance(self, site_id: str, world: WorldState, burned: set[str]) -> None:
        if self.burned_out:
            if self.regrow_at is None or world.tick < self.regrow_at:
                return
            self.generation += 1
            self.trunk_char = 0.
            self.burned_out = False
            self.regrow_at = None
        identity = self.identity(site_id)
        body = world.entities.get(identity)
        burned_out = identity in burned or (body is not None and body.fuel == 0.)
        damage = 1. if burned_out else body.char_level if body is not None else self.trunk_char
        if damage > self.trunk_char:
            self.root_health = max(0., self.root_health - (damage - self.trunk_char) * (1. - self.root_protection))
            self.trunk_char = damage
            self.char_scar = max(self.char_scar, damage)
        if burned_out or self.trunk_char == 1.:
            self.burned_out = True
            self.progress = 0.
            self.regrow_at = world.tick + self.regrow_ticks if self.root_health > 0. else None
            return
        if self.root_health > 0. and self.progress < 1.:
            ambient, wetness = _site_conditions(world, self.position)
            water = _clamp(max(wetness, ambient.rain) / .6)
            self.progress = min(1., self.progress + water * self.root_health / self.growth_ticks)
        x, _, z = self.position
        if self.generation and self.progress > 0. and body is None and chunk_at(x, z) in world.chunks:
            world.add(Entity(identity, "live_wood", self.position, mass=3., half=(.15, .35, .15),
                             kind="spirit_tree", static=True, solid=False, char_level=self.trunk_char,
                             fuel=1. - self.trunk_char))


@dataclass(slots=True)
class Bottle:
    identity: str
    owner: str = "m2:player"
    charge_ticks: int = 45 * TICK_RATE
    charge: float = 0.
    drops: int = 0
    drops_generated: int = 0

    @classmethod
    def from_dict(cls, raw: object) -> "Bottle":
        data = _object(raw, "掌天瓶", set(cls.__dataclass_fields__))
        drops = _count(data.get("drops", 0), "drops")
        charge = _fraction(data.get("charge", float(min(drops, 1))), "charge")
        generated = _count(data.get("drops_generated", drops), "drops_generated")
        if drops not in (0, 1) or drops != int(charge == 1.) or generated < drops:
            raise ValueError("掌天瓶液滴与月华积累不符")
        owner = data.get("owner", "m2:player")
        if owner != "m2:player":
            raise ValueError("掌天瓶由当前玩家持有时才可使用")
        return cls(identity_key(data.get("identity")), owner,
                   _count(data.get("charge_ticks", 45 * TICK_RATE), "charge_ticks", minimum=1, maximum=2**53),
                   charge, drops, generated)

    def held(self, ledger: CultivationLedger, tick: int) -> bool:
        state = ledger.inspect(self.identity, tick)
        return state is not None and state["kind"] == "item" and state["holder"] == self.owner

    def advance(self, world: WorldState, ledger: CultivationLedger) -> None:
        if self.drops or not self.held(ledger, world.tick):
            return
        player = _active_player(world, ledger)
        if player is None:
            return
        phase = (world.tick % world.day_ticks) / world.day_ticks
        if .25 <= phase <= .75:
            return
        moonlight = sample_field(_field(world), world, player.pos)["moonlight"]
        if moonlight <= 0.:
            return
        self.charge += moonlight / self.charge_ticks
        if self.charge >= 1. - 1e-12:
            self.charge = 1.
            self.drops = 1
            self.drops_generated += 1


@dataclass(slots=True)
class Batch:
    number: int
    recipe: str
    elapsed: int = 0
    in_window: int = 0

    @classmethod
    def from_dict(cls, raw: object) -> "Batch":
        data = _object(raw, "炼丹过程", set(cls.__dataclass_fields__))
        recipe = _key(data.get("recipe"), "recipe")
        elapsed = _count(data.get("elapsed", 0), "elapsed")
        in_window = _count(data.get("in_window", 0), "in_window")
        if recipe not in _RECIPES or not in_window <= elapsed < _RECIPES[recipe].ticks:
            raise ValueError("炼丹过程与配方时长不符")
        return cls(_count(data.get("number"), "number", minimum=1), recipe, elapsed, in_window)


@dataclass(slots=True)
class BatchResult:
    number: int
    recipe: str
    quality: float
    quantity: int

    @classmethod
    def from_dict(cls, raw: object) -> "BatchResult":
        data = _object(raw, "炼丹结果", set(cls.__dataclass_fields__) | {"ingredients"})
        recipe = _key(data.get("recipe"), "recipe")
        quality = _fraction(data.get("quality"), "quality")
        quantity = _count(data.get("quantity"), "quantity")
        if recipe not in _RECIPES or quantity != int(quality >= .5):
            raise ValueError("炼丹产物与配方或品质不符")
        result = cls(_count(data.get("number"), "number", minimum=1), recipe, quality, quantity)
        if "ingredients" in data and data["ingredients"] != result.ingredients():
            raise ValueError("炼丹投料与配方不符")
        return result

    def ingredients(self) -> dict:
        return {_RECIPES[self.recipe].ingredient: 1}


@dataclass(slots=True)
class Furnace:
    position: Position
    temperature: float = 20.
    batch: Batch | None = None
    last_batch: BatchResult | None = None

    @classmethod
    def from_dict(cls, raw: object) -> "Furnace":
        data = _object(raw, "地火炉", set(cls.__dataclass_fields__))
        batch = Batch.from_dict(data["batch"]) if data.get("batch") is not None else None
        last_batch = BatchResult.from_dict(data["last_batch"]) if data.get("last_batch") is not None else None
        if batch is not None and batch.number != (last_batch.number + 1 if last_batch else 1):
            raise ValueError("炼丹批次号不连续")
        return cls(_position(data), _number(data.get("temperature", 20.), "temperature", 0., 1200.), batch,
                   last_batch)

    def to_dict(self) -> dict:
        data = asdict(self)
        if self.last_batch is not None:
            data["last_batch"]["ingredients"] = self.last_batch.ingredients()
        return data

    def advance(self) -> BatchResult | None:
        batch = self.batch
        if batch is None:
            return None
        recipe = _RECIPES[batch.recipe]
        low, high = recipe.temperature
        batch.elapsed += 1
        batch.in_window += int(low <= self.temperature <= high)
        if batch.elapsed < recipe.ticks:
            return None
        quality = batch.in_window / recipe.ticks
        self.last_batch = BatchResult(batch.number, batch.recipe, quality, int(quality >= .5))
        self.batch = None
        return self.last_batch


@dataclass(slots=True)
class Vein:
    position: Position
    stock: int
    quality: float = 1.
    minimum_strength: int = 1
    item: str = "spirit_ore"

    @classmethod
    def from_dict(cls, raw: object) -> "Vein":
        data = _object(raw, "矿脉", set(cls.__dataclass_fields__))
        return cls(_position(data), _count(data.get("stock"), "stock"),
                   _fraction(data.get("quality", 1.), "quality"),
                   _count(data.get("minimum_strength", 1), "minimum_strength", minimum=1),
                   _key(data.get("item", "spirit_ore"), "item"))


@dataclass(slots=True)
class Tool:
    strength: int
    durability: int

    @classmethod
    def from_dict(cls, raw: object) -> "Tool":
        data = _object(raw, "矿具", set(cls.__dataclass_fields__))
        return cls(_count(data.get("strength"), "strength", minimum=1, maximum=2**53),
                   _count(data.get("durability"), "durability"))


@dataclass(slots=True)
class Perishable:
    position: Position
    decay_ticks: int = 5 * 60 * TICK_RATE
    quality: float = 1.
    sealed: bool = False

    @classmethod
    def from_dict(cls, raw: object) -> "Perishable":
        data = _object(raw, "易腐物资", set(cls.__dataclass_fields__) | {"color"})
        sealed = data.get("sealed", False)
        if type(sealed) is not bool:
            raise ValueError("sealed 须为布尔值")
        item = cls(_position(data), _count(data.get("decay_ticks", 5 * 60 * TICK_RATE), "decay_ticks",
                                         minimum=1, maximum=2**53),
                   _fraction(data.get("quality", 1.), "quality"), sealed)
        if "color" in data and data["color"] != item.color():
            raise ValueError("易腐物资的色泽与现有品质不符")
        return item

    def color(self) -> str:
        if self.quality <= .2:
            return "spoiled"
        return "darkening" if self.quality < .75 else "fresh"

    def advance(self, world: WorldState) -> None:
        if self.quality == 0.:
            return
        ambient, _ = _site_conditions(world, self.position)
        warmth = .25 + _clamp(ambient.temp / 32.)
        moisture = .25 + _clamp(ambient.humidity)
        exposure = .15 if self.sealed else 1.
        self.quality = max(0., self.quality - warmth * moisture * exposure / self.decay_ticks)


def _stock(raw: object, label: str, *, minimum: int = 0) -> dict[str, int]:
    return {_key(item, label): _count(quantity, label, minimum=minimum)
            for item, quantity in _object(raw, label).items()}


def _qualities(raw: object, stock: dict[str, int]) -> dict[str, float]:
    quality = {_key(item, "丹药"): _number(value, "丹药品质", .5, 1.)
               for item, value in _object(raw, "pill_quality").items()}
    if any(item not in _RECIPES or not stock.get(item) for item in quality):
        raise ValueError("丹药品质须对应已有的丹药库存")
    return quality


def _add_stock(stock: dict[str, int], qualities: dict[str, float], item: str, quantity: int, quality: float = 1.) -> None:
    total = stock[item] = stock.get(item, 0) + quantity
    if item in _RECIPES:
        current = qualities.get(item, 1.)
        qualities[item] = current + (quality - current) * (quantity / total)


def _remove_stock(stock: dict[str, int], qualities: dict[str, float], item: str, quantity: int) -> float:
    quality = qualities.get(item, 1.)
    stock[item] -= quantity
    if stock[item] == 0:
        qualities.pop(item, None)
    return quality


@dataclass(slots=True)
class Market:
    position: Position
    coins: int
    stock: dict[str, int]
    prices: dict[str, int]
    pill_quality: dict[str, float] = field(default_factory=dict)
    trades: int = 0

    @classmethod
    def from_dict(cls, raw: object) -> "Market":
        data = _object(raw, "货摊", set(cls.__dataclass_fields__))
        stock = _stock(data.get("stock", {}), "货摊库存")
        prices = _stock(data.get("prices", {}), "货摊价格", minimum=1)
        if stock.keys() - prices.keys():
            raise ValueError("货摊库存须对应已挂牌价格")
        return cls(_position(data), _count(data.get("coins", 0), "货摊零钱"), stock, prices,
                   _qualities(data.get("pill_quality", {}), stock), _count(data.get("trades", 0), "trades"))


def _field(world: WorldState) -> CultivationField:
    return world.cultivation_field or _DEFAULT_FIELD


def _component(world: WorldState, name: str):
    scene = world.cultivation_runtime
    return scene.components.get(name) if scene is not None else None


def _site_spirit(world: WorldState, position: Position) -> float:
    atmosphere = _component(world, "atmosphere")
    base = _field(world).sample(position, moon_phase=0., rain=0., roof=0.)["spirit"]
    return base if atmosphere is None else _clamp(base + atmosphere.sample(world, position)["spirit"])


def _air_cell(world: WorldState, position: Position) -> tuple[int, int, int]:
    x, y, z = position
    coord = chunk_at(x, z)
    chunk = world.chunks.get(coord) or world.passive_chunks.get(coord)
    ground = chunk.ground(x, z)[0] if chunk is not None else world.flat_ground or 0.
    return floor(x / AIR_CELL_M), air_layer(y - ground), floor(z / AIR_CELL_M)


def _site_conditions(world: WorldState, position: Position) -> tuple[Ambient, float]:
    x, altitude, z = position
    coord = chunk_at(x, z)
    if coord in world.chunks:
        return world.ambient(position), world.surface(x, z).wetness
    if coord in world.offscreen_coords:
        snapshot = world.chunk(coord)
        cover = _clamp(world.ambient(position).roof)
        wetness = world.surface(x, z).wetness
        temperature, humidity = snapshot.base_temp, snapshot.base_humidity
    else:
        # 未访问区域使用参考气候，资源结算无需提前加载区块。
        climate = macro_climate(world.key, x, z) if world.key.generator_version >= 2 and world.flat_ground is None else None
        temperature, humidity = (climate.temperature_c, climate.humidity) if climate is not None else (20., .4)
        cover, wetness = 0., humidity * .5
    # 地形、遮挡和土壤底值取区块留存数据，天空和逐步天气持续使用当前时钟。
    sun, warmth = _sun_and_moon(world.tick, world.day_ticks)
    weather = world.local_weather.get(coord, world.weather)
    rain = weather.rain * (1. - cover)
    light = max(.05, sun * (1. - cover) * (1. - .42 * weather.rain - .20 * weather.storm))
    temperature += 4. * warmth - .006 * altitude
    temperature += (16. - temperature) * .8 * cover
    humidity = _clamp(humidity + .61 * rain)
    return Ambient(rain=rain, temp=temperature, humidity=humidity, light=light, roof=cover), wetness


def _near(player: Entity, position: Position) -> bool:
    return dist(player.pos, position) <= _REACH


def _trade_permission(world: WorldState, player: Entity, position: Position) -> bool:
    player_zone = permission_zone_at(player.pos)
    if player_zone != permission_zone_at(position):
        return False
    if player_zone != "tainan_market":
        return True
    society = _component(world, "society")
    actor = society.actors.get(player.id) if society is not None else None
    return actor is not None and actor.trader


def _active_player(world: WorldState, ledger: CultivationLedger) -> Entity | None:
    player = world.entities.get("player")
    if player is None or player.health <= 0. or player.integrity <= 0.:
        return None
    identity = ledger.inspect("m2:player", world.tick)
    if identity is not None and (identity["kind"] != "creature" or not identity["alive"]):
        return None
    return player


def _result(action: dict, reason: str | None = None, **data) -> dict:
    result = {"kind": action["kind"], "target": action["target"], "ok": reason is None, **data}
    if reason is not None:
        result["reason"] = reason
    return result


@dataclass(slots=True)
class Resources:
    last_tick: int = 0
    plants: dict[str, Plant] = field(default_factory=dict)
    bottle: Bottle | None = None
    inventory: dict[str, int] = field(default_factory=dict)
    disabled_pills: tuple[str, ...] = ()
    pill_cooldown_until: int = 0
    pill_quality: dict[str, float] = field(default_factory=dict)
    furnaces: dict[str, Furnace] = field(default_factory=dict)
    veins: dict[str, Vein] = field(default_factory=dict)
    tools: dict[str, Tool] = field(default_factory=dict)
    perishables: dict[str, Perishable] = field(default_factory=dict)
    trees: dict[str, Tree] = field(default_factory=dict)
    coins: int = 0
    markets: dict[str, Market] = field(default_factory=dict)
    _breathing_growth: list[tuple[Plant, float]] | None = field(default=None, init=False, repr=False)

    @classmethod
    def from_dict(cls, raw: object) -> "Resources":
        data = _object(raw, "资源状态", {name for name, spec in cls.__dataclass_fields__.items() if spec.init})
        inventory = _stock(data.get("inventory", {}), "玩家库存")
        disabled_pills = data.get("disabled_pills", [])
        if not isinstance(disabled_pills, list) or any(
            not isinstance(pill, str) or pill not in _RECIPES for pill in disabled_pills
        ) or len(disabled_pills) != len(set(disabled_pills)):
            raise ValueError("disabled_pills 必须是不同的已知丹药")
        plants = {identity_key(key): Plant.from_dict(key, config) for key, config in
                  _object(data.get("plants", {}), "plants").items()}
        trees = {identity_key(key): Tree.from_dict(key, config) for key, config in
                 _object(data.get("trees", {}), "trees").items()}
        if plants.keys() & trees.keys() or any("#" in key for key in plants.keys() | trees.keys()):
            raise ValueError("植株和灵木须用不同且不含 # 的地块编号")
        last_tick = _count(data.get("last_tick", 0), "last_tick")
        if any(site.regrow_at is not None and site.regrow_at <= last_tick
               for sites in (plants, trees) for site in sites.values()):
            raise ValueError("资源状态存在已经到期而未结算的萌生")
        bottle = Bottle.from_dict(data["bottle"]) if data.get("bottle") is not None else None
        groups = {name: {identity_key(key): parse(config) for key, config in
                         _object(data.get(name, {}), name).items()}
                  for name, parse in {"furnaces": Furnace.from_dict, "veins": Vein.from_dict, "tools": Tool.from_dict,
                                      "perishables": Perishable.from_dict, "markets": Market.from_dict}.items()}
        return cls(last_tick=last_tick, plants=plants, bottle=bottle, inventory=inventory,
                   disabled_pills=tuple(disabled_pills),
                   pill_cooldown_until=_count(data.get("pill_cooldown_until", 0), "pill_cooldown_until"),
                   pill_quality=_qualities(data.get("pill_quality", {}), inventory), trees=trees,
                   coins=_count(data.get("coins", 0), "玩家零钱"), **groups)

    def to_dict(self) -> dict:
        return {
            "last_tick": self.last_tick,
            "plants": {key: {**asdict(plant), "identity": plant.identity(key)} for key, plant in self.plants.items()},
            "bottle": asdict(self.bottle) if self.bottle is not None else None,
            "inventory": dict(self.inventory),
            "disabled_pills": list(self.disabled_pills),
            "pill_cooldown_until": self.pill_cooldown_until,
            "pill_quality": dict(self.pill_quality),
            "furnaces": {key: furnace.to_dict() for key, furnace in self.furnaces.items()},
            "veins": {key: asdict(vein) for key, vein in self.veins.items()},
            "tools": {key: asdict(tool) for key, tool in self.tools.items()},
            "perishables": {key: {**asdict(item), "color": item.color()} for key, item in self.perishables.items()},
            "trees": {key: {**asdict(tree), "identity": tree.identity(key)} for key, tree in self.trees.items()},
            "coins": self.coins,
            "markets": {key: asdict(market) for key, market in self.markets.items()},
        }

    def _share_spirit(
        self, world: WorldState, player: Entity | None = None, local_spirit: float = 0.,
    ) -> tuple[list[tuple[Plant, float]], float]:
        cells: dict[tuple[int, int, int], list[tuple[Plant | None, float, float]]] = {}
        if player is not None and local_spirit > 0.:
            cells[_air_cell(world, player.pos)] = [(None, local_spirit, local_spirit)]
        for plant in self.plants.values():
            supply, demand = plant.request(world)
            if demand > 0.:
                cells.setdefault(_air_cell(world, plant.position), []).append((plant, supply, demand))
        growth = []
        absorbed = 0.
        for requests in cells.values():
            total = fsum(demand for _, _, demand in requests)
            available = max(supply for _, supply, _ in requests)
            share = min(1., available / total)
            for plant, _, demand in requests:
                if plant is None:
                    absorbed = demand * share
                else:
                    growth.append((plant, demand * share))
        return growth, absorbed

    def breathe(self, world: WorldState, ledger: CultivationLedger, local_spirit: float) -> None:
        if world.tick == self.last_tick or self._breathing_growth is not None:
            return
        if world.tick != self.last_tick + 1:
            raise ValueError("吐纳须与资源使用同一世界步")
        practice = world.cultivation_practice
        player = _active_player(world, ledger)
        if player is None or practice is None or practice.realm == 0:
            return
        if practice.mana == practice.mana_cap and practice.progress == 1.:
            return
        self._breathing_growth, absorbed = self._share_spirit(world, player, _clamp(local_spirit))
        practice.breathe(absorbed)

    def advance(self, world: WorldState, ledger: CultivationLedger, *, natural_events: Iterable[Event] = ()) -> None:
        if world.tick == self.last_tick:
            return
        if world.tick != self.last_tick + 1:
            raise ValueError("资源须按连续世界步结算")
        growth = self._breathing_growth
        if growth is None:
            growth, _ = self._share_spirit(world)
        for plant, amount in growth:
            plant.grow(amount)
        self._breathing_growth = None
        if self.trees:
            burned = {event.target for event in natural_events if event.kind == "burnout" and event.tick == world.tick}
            for site_id, tree in self.trees.items():
                tree.advance(site_id, world, burned)
        if self.bottle is not None:
            self.bottle.advance(world, ledger)
        for furnace in self.furnaces.values():
            finished = furnace.advance()
            if finished is not None and finished.quantity:
                self._store(finished.recipe, finished.quantity, finished.quality)
        for item in self.perishables.values():
            item.advance(world)
        self.last_tick = world.tick

    def apply(self, world: WorldState, ledger: CultivationLedger, action: dict) -> dict:
        data = validate_action(action)
        if world.tick != self.last_tick:
            raise ValueError("资源动作须在当前世界步完成时间结算后执行")
        player = _active_player(world, ledger)
        if player is None:
            return _result(data, "player_unavailable")
        kind = data["kind"]
        if kind in ("harvest_herb", "apply_green_liquid"):
            return self._plant_action(world, ledger, player, data)
        if kind == "use_pill":
            return self._use_pill(world, player, data)
        if kind in ("start_alchemy", "set_furnace_heat"):
            return self._furnace_action(player, data)
        if kind == "seal_goods":
            item = self.perishables.get(data["target"])
            if item is None or not _near(player, item.position):
                return _result(data, "goods_unavailable")
            item.sealed = data["sealed"]
            return _result(data, sealed=item.sealed)
        if kind == "exchange_goods":
            return self._exchange(world, player, data)
        return self._mine(player, data)

    def _store(self, item: str, quantity: int, quality: float = 1.) -> None:
        _add_stock(self.inventory, self.pill_quality, item, quantity, quality)

    def _exchange(self, world: WorldState, player: Entity, data: dict) -> dict:
        market = self.markets.get(data["target"])
        if (market is None or not _near(player, market.position)
                or chunk_at(player.pos[0], player.pos[2]) != chunk_at(market.position[0], market.position[2])):
            return _result(data, "market_unavailable")
        if not _trade_permission(world, player, market.position):
            return _result(data, "market_permission_denied")
        item, quantity, side = data["item"], data["amount"], data["side"]
        price = market.prices.get(item)
        if price is None:
            return _result(data, "item_unlisted")
        total = price * quantity
        buying = side == "buy"
        seller_stock = market.stock if buying else self.inventory
        buyer_coins = self.coins if buying else market.coins
        if seller_stock.get(item, 0) < quantity:
            return _result(data, "insufficient_stock")
        if buyer_coins < total:
            return _result(data, "insufficient_coins")
        if buying:
            quality = _remove_stock(market.stock, market.pill_quality, item, quantity)
            self._store(item, quantity, quality)
            self.coins -= total
            market.coins += total
            next_price = price + quantity
        else:
            quality = _remove_stock(self.inventory, self.pill_quality, item, quantity)
            _add_stock(market.stock, market.pill_quality, item, quantity, quality)
            self.coins += total
            market.coins -= total
            next_price = max(1, price - quantity)
        market.prices[item] = next_price
        market.trades += 1
        return _result(data, item=item, side=side, quantity=quantity, price=price, total=total, next_price=next_price,
                       trade=market.trades)

    def _plant_action(self, world: WorldState, ledger: CultivationLedger, player: Entity, data: dict) -> dict:
        target = data["target"]
        site_id = target.partition("#")[0]
        plant = self.plants.get(site_id)
        if plant is None or plant.regrow_at is not None or plant.identity(site_id) != target:
            return _result(data, "plant_unavailable")
        if not _near(player, plant.position):
            return _result(data, "out_of_reach")
        if data["kind"] == "harvest_herb":
            if plant.progress < 1.:
                return _result(data, "plant_immature")
            plant.progress = 0.
            plant.regrow_at = world.tick + plant.regrow_ticks
            self._store(plant.item, 1)
            return _result(data, item=plant.item, quantity=1, regrow_at=plant.regrow_at)
        bottle = self.bottle
        if plant.progress == 1.:
            return _result(data, "plant_mature")
        if bottle is None or not bottle.drops or not bottle.held(ledger, world.tick):
            return _result(data, "dose_unavailable")
        bottle.drops = 0
        bottle.charge = 0.
        plant.progress = min(1., plant.progress + .5)
        return _result(data, dose=f"{bottle.identity}#drop:{bottle.drops_generated}", progress=plant.progress)

    def _use_pill(self, world: WorldState, player: Entity, data: dict) -> dict:
        item = data["target"]
        recipe = _RECIPES.get(item)
        if recipe is None or item in self.disabled_pills or not self.inventory.get(item, 0):
            return _result(data, "pill_unavailable")
        if world.tick < self.pill_cooldown_until:
            return _result(data, "pill_cooldown")
        practice = world.cultivation_practice
        effect = recipe.recovery * self.pill_quality.get(item, 1.)
        if item == "healing_pill":
            recovered = min(effect, max(0., 100. - player.health))
            player.health += recovered
        elif practice is not None:
            recovered = min(effect, max(0., practice.mana_cap - practice.mana))
            practice.mana += recovered
        else:
            recovered = 0.
        if recovered <= 0.:
            return _result(data, "no_recovery_capacity")
        _remove_stock(self.inventory, self.pill_quality, item, 1)
        self.pill_cooldown_until = world.tick + _PILL_COOLDOWN
        return _result(data, recovered=recovered, cooldown_until=self.pill_cooldown_until)

    def _furnace_action(self, player: Entity, data: dict) -> dict:
        furnace = self.furnaces.get(data["target"])
        if furnace is None or not _near(player, furnace.position):
            return _result(data, "furnace_unavailable")
        if data["kind"] == "set_furnace_heat":
            furnace.temperature = data["temperature"]
            return _result(data, temperature=furnace.temperature)
        name = data["recipe"]
        recipe = _RECIPES.get(name)
        if recipe is None or not self.inventory.get(recipe.ingredient, 0) or furnace.batch is not None:
            return _result(data, "batch_unavailable")
        self.inventory[recipe.ingredient] -= 1
        number = furnace.last_batch.number + 1 if furnace.last_batch is not None else 1
        furnace.batch = Batch(number, name)
        return _result(data, batch=number, ingredients={recipe.ingredient: 1}, duration_ticks=recipe.ticks)

    def _mine(self, player: Entity, data: dict) -> dict:
        vein = self.veins.get(data["target"])
        tool = self.tools.get(data["tool"])
        if vein is None or not vein.stock or not _near(player, vein.position):
            return _result(data, "vein_unavailable")
        if tool is None or not tool.durability or tool.strength < vein.minimum_strength:
            return _result(data, "tool_unavailable")
        quantity = min(vein.stock, data["amount"], max(1, int(tool.strength * vein.quality)))
        vein.stock -= quantity
        tool.durability -= 1
        self._store(vein.item, quantity)
        return _result(data, item=vein.item, quantity=quantity, quality=vein.quality, remaining=vein.stock)
