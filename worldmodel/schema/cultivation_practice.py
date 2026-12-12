"""可存档的修为、灵力和吐纳状态。"""

from dataclasses import asdict, dataclass

from worldmodel.schema.units import DT


_MANA_CAPS = (0, 100, 250, 600, 1200)
_MANA_PER_SECOND = (0, 4, 7, 10, 14)


def mana_capacity(realm: int) -> int:
    return _MANA_CAPS[realm]


def breath_gain(realm: int, mana: float, progress: float, spirit: float) -> tuple[float, float]:
    if realm == 0:
        return mana, progress
    return (min(mana_capacity(realm), mana + _MANA_PER_SECOND[realm] * spirit * DT),
            min(1., progress + spirit * DT / 300.))


@dataclass(slots=True)
class CultivationPractice:
    realm: int = 0
    mana: float = 0.
    progress: float = 0.
    meditating: bool = False

    @property
    def mana_cap(self) -> int:
        return mana_capacity(self.realm)

    @classmethod
    def from_dict(cls, data: object) -> "CultivationPractice":
        if not isinstance(data, dict) or data.keys() - {"realm", "mana", "progress", "meditating"}:
            raise ValueError("无效的吐纳状态字段")
        realm = data.get("realm", 0)
        if type(realm) is not int or not 0 <= realm < len(_MANA_CAPS):
            raise ValueError("realm 必须为 0 至 4 的整数")
        mana = data.get("mana", 0.)
        if type(mana) not in (int, float) or not 0 <= mana <= _MANA_CAPS[realm]:
            raise ValueError("mana 超出当前境界上限")
        progress = data.get("progress", 0.)
        if type(progress) not in (int, float) or not 0 <= progress <= 1:
            raise ValueError("progress 必须在 0 至 1 之间")
        meditating = data.get("meditating", False)
        if type(meditating) is not bool:
            raise ValueError("meditating 必须为布尔值")
        return cls(realm, float(mana), float(progress), meditating)

    def to_dict(self) -> dict:
        return asdict(self)

    def breathe(self, local_spirit: float) -> None:
        self.mana, self.progress = breath_gain(self.realm, self.mana, self.progress, local_spirit)
