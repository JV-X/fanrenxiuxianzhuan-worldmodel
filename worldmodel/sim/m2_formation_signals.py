"""将一次启阵事件投影到按距离延迟的阵区显示通道。"""

from math import ceil, hypot

from worldmodel.schema.protocol import Event
from worldmodel.schema.units import CHUNK_SIZE_M, chunk_at


_CUE_METERS_PER_TICK = {"light_column": 128, "rune_tone": 32, "shockwave": 16}
_RECEIVER_RADIUS = 2
_DISPLAY_TICKS = 3
_MAX_DISTANCE = hypot(1., 1.) * (_RECEIVER_RADIUS + .5) * CHUNK_SIZE_M
_TTL = ceil(_MAX_DISTANCE / min(_CUE_METERS_PER_TICK.values())) + _DISPLAY_TICKS


def emit_formation_pulse(world, records, events, formation, row):
    event_id = f"relic:formation-pulse:{formation}:{world.tick}"
    event = Event(world.tick, "formation_pulse", formation, event_id, row["position"], row["signal_energy"], _TTL)
    if records.emit(event):
        events.append(event)


def _receivers(position):
    x, _, z = position
    source = chunk_at(x, z)
    cx, cz = source
    receivers = []
    for rx in range(cx - _RECEIVER_RADIUS, cx + _RECEIVER_RADIUS + 1):
        for rz in range(cz - _RECEIVER_RADIUS, cz + _RECEIVER_RADIUS + 1):
            region = rx, rz
            distance = 0. if region == source else hypot(
                (rx + .5) * CHUNK_SIZE_M - x, (rz + .5) * CHUNK_SIZE_M - z,
            )
            receivers.append((region, distance, (1. + distance / CHUNK_SIZE_M) ** -2))
    return receivers


def formation_pulses(world, records):
    pulses = []
    events = (event for event in records.transients.values() if event.kind == "formation_pulse")
    for event in sorted(events, key=lambda row: row.key):
        receivers = _receivers(event.position)
        # 所有目标区先分配同一份预算，加载窗口只影响显示。
        weight_total = sum(weight for _, _, weight in receivers) * len(_CUE_METERS_PER_TICK)
        for region, distance, weight in receivers:
            if region not in world.chunks:
                continue
            for cue, speed in _CUE_METERS_PER_TICK.items():
                arrival = event.tick + ceil(distance / speed)
                expires = arrival + _DISPLAY_TICKS
                if arrival <= world.tick < expires:
                    pulses.append({
                        "event_id": event.target, "formation": event.source, "cue": cue,
                        "region": region, "source_position": event.position, "source_tick": event.tick,
                        "arrival_tick": arrival, "expires_tick": expires, "energy": event.strength * weight / weight_total,
                    })
    return pulses


def illusion_signals(world, relics):
    fronts, illusions = {}, {}
    if relics is not None:
        for identity, row in sorted(relics.formations.items()):
            x, y, z = row["position"]
            region = chunk_at(x, z)
            if not row["active"] or not row["illusion"] or region not in world.chunks:
                continue
            fronts[identity] = {"position": row["position"], "region": region,
                                "channels": dict(row["channels"]), "disc": row["disc"]}
            illusions[f"illusion:{identity}"] = {"formation": identity, "position": (x, y, z), "region": region}
    return fronts, illusions
