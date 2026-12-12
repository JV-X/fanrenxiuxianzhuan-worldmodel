"""用正式服务对照两处燃烧区共享的跨区水路。"""

from collections import defaultdict
from dataclasses import asdict
import json
from math import isclose
from pathlib import Path
from tempfile import TemporaryDirectory

from worldmodel.schema.units import CHUNK_SIZE_M, SURFACE_CELLS, chunk_at
from worldmodel.schema.world_state import Entity


_PREFIX = "m2:spillway:"
_FIRE = frozenset({"ventilation_close", "ventilation_open", "ignition", "extinguish", "burnout", "fracture"})
_ROUTES = ("present", "north-first", "south-first", "split", "cold-north", "cold-south")


def _point(coord, x, y, z):
    return [coord[0] * CHUNK_SIZE_M + x, y, coord[1] * CHUNK_SIZE_M + z]


def _identity(side, item):
    return f"{_PREFIX}{side}:{item}"


def _fixtures(side, coord, gate_z):
    def make(name, material, x, y, z, **extra):
        return asdict(Entity(_identity(side, name), material, _point(coord, x, y, z), **extra))

    rock_z = gate_z + 43.
    return [
        make("door", "metal", 35., .5, gate_z, kind="vented_container", static=True, solid=False,
             half=(.65, .55, .65)),
        make("ember", "dry_wood", 35., .5, gate_z, kind="fuel", static=True, solid=False, temp=475.,
             half=(.2, .2, .2), container_id=_identity(side, "door"), burning=True, fire_intensity=.85, fuel=.05),
        make("tender", "flesh", 33.3, .875, gate_z, kind="character", static=True, solid=False,
             half=(.32, .875, .32)),
        make("log", "dry_wood", 51., .5, gate_z + 21., static=True, fuel=.01),
        make("rock", "rock", 92., .5, rock_z, kind="trial_rock", static=True, integrity=.1, mass=95.),
        make("rock-ember", "dry_wood", 92., 1.2, rock_z, kind="rock_fuel", static=True, solid=False,
             attached_to=_identity(side, "rock"), half=(.16, .08, .16), burning=True, temp=470.,
             fire_intensity=.76, fuel=.09),
        make("projectile", "rock", 63., 1.2, rock_z, kind="projectile", mass=100., half=(.28, .28, .28),
             vel=(90., 0., 0.)),
    ]


def _water_key(row):
    return tuple(row[field] for field in ("tick", "kind", "from_region", "to_region", "position", "source", "target"))


def _same_water(left, right):
    return len(left) == len(right) and all(
        _water_key(expected) == _water_key(observed)
        and isclose(expected["strength"], observed["strength"], rel_tol=1e-12, abs_tol=1e-15)
        for expected, observed in zip(left, right, strict=True)
    )


def _same_fragments(reference, actual):
    return reference.keys() == actual.keys() and all(
        all(isclose(left, right, rel_tol=0., abs_tol=1e-9)
            for left, right in zip(position, actual[identity], strict=True))
        for identity, position in reference.items()
    )


def _wet_seam(request, inputs):
    origin = tuple(inputs["origin"])
    ticks = inputs["total_ticks"]
    cx, cz = origin
    spots = {"north": (cx, cz - 1), "south": (cx, cz + 1)}
    gates = {"north": 22., "south": 30.}
    ports = {"north": (98., 2., 126.), "south": (22., 126., 2.)}
    player = _point(origin, 64., .875, 102.)
    areas = {origin, *spots.values()}
    actions = defaultdict(list)

    for offset, (side, coord) in zip((0, 5), spots.items(), strict=True):
        x, donor_z, spot_z = ports[side]
        actions[12 + offset].append({"kind": "water", "position": _point(origin, x, .5, donor_z), "amount": 18.})
        actions[3 + offset].append({"kind": "close_door", "target": _identity(side, "door"),
                                    "source": _identity(side, "tender")})
        actions[19 + offset].append({"kind": "open_door", "target": _identity(side, "door"),
                                     "source": _identity(side, "tender")})
        actions[ticks // 2 + 13 + offset].append({"kind": "water", "position": _point(coord, x, .5, spot_z),
                                                 "amount": 10.})
        actions[ticks // 2 + 28 + offset].append({"kind": "fire", "position": _point(coord, 47., .5, gates[side] + 21.),
                                                 "vector": [5., 0., 0.], "amount": 520.})

    def arrival(coord, tick):
        frame = request(op="teleport", position=_point(coord, 64., .875, 102.), active_radius=0)["snapshot"]
        return frame, frame["tick"] == tick and frame["current_chunk"] == list(coord)

    def tick_to(cursor, target):
        while cursor < target:
            count = min(240, target - cursor)
            frame = request(op="step", ticks=count)["snapshot"]
            cursor += count
            if frame["tick"] != cursor + 1:
                raise ValueError("水道考题的世界时钟与步骤不符")
        return cursor

    def water_grid(coord):
        return request(op="chunk_surface", coord=list(coord))["chunk"]["water_depth"]

    def fragments(frame, coord):
        return {row["id"]: row["pos"] for row in frame["entities"]
                if row["id"].startswith(_PREFIX) and ":debris:" in row["id"]
                and chunk_at(row["pos"][0], row["pos"][2]) == coord}

    def saved(path):
        request(op="save", path=str(path))
        return json.loads(path.read_bytes())

    def both_offscreen(data):
        return set(spots.values()) <= {tuple(coord) for coord, _ in data["records"]["offscreen"]}

    with TemporaryDirectory() as directory:
        initial = Path(directory, "spillway-initial.json")
        archive = Path(directory, "spillway-observation.json")
        request(op="start", flat_ground=0., active_radius=1, position=player,
                m2_entities=[entity for side, coord in spots.items() for entity in _fixtures(side, coord, gates[side])])
        data = saved(initial)
        chunks = {tuple(chunk["coord"]): chunk for chunk in data["world"]["chunks"]}
        # 南北两段内侧是错位浅脊，接缝仍同高并允许向回流动。
        for coord, col in ((spots["north"], 24), (origin, 5)):
            height = [[0.] * (SURFACE_CELLS + 1) for _ in range(SURFACE_CELLS + 1)]
            height[-3][col - 1:col + 2] = [.35, .35, .35]
            chunks[coord]["height"] = height
        initial.write_text(json.dumps(data, allow_nan=False), encoding="utf-8")

        results = []
        for mode in _ROUTES:
            request(op="load", path=str(initial), active_radius=1)
            frame = request(op="step")["snapshot"]
            path_valid = frame["tick"] == 1
            offscreen = mode != "present"
            cold = mode.startswith("cold-")
            cold_path_valid = True
            if offscreen:
                departure, valid = arrival(origin, 1)
                path_valid &= valid and departure["active_chunks"] == [list(origin)] and both_offscreen(saved(archive))
            cursor = 0
            boundaries = {*actions, ticks + 1}
            if mode == "split":
                boundaries.add(ticks // 2)
            for boundary in sorted(boundaries):
                cursor = tick_to(cursor, boundary - 1)
                if boundary <= ticks:
                    frame = request(op="step", actions=actions.get(boundary, []))["snapshot"]
                    cursor = boundary
                    path_valid &= frame["tick"] == cursor + 1
                if mode == "split" and cursor == ticks // 2:
                    for coord in (*spots.values(), origin):
                        _, valid = arrival(coord, cursor + 1)
                        path_valid &= valid
                    path_valid &= both_offscreen(saved(archive))

            if cold:
                cold_path_valid = both_offscreen(saved(archive))
                loaded = request(op="load", path=str(archive), active_radius=0)["snapshot"]
                cold_path_valid &= loaded["tick"] == ticks + 1 and loaded["active_chunks"] == [list(origin)]
            paths = tuple(spots.values())
            if mode in {"south-first", "cold-south"}:
                paths = tuple(reversed(paths))
            grids = {origin: water_grid(origin)}
            particles = {}
            for coord in paths:
                if offscreen:
                    frame, valid = arrival(coord, ticks + 1)
                    path_valid &= valid
                grids[coord] = water_grid(coord)
                particles.update(fragments(frame, coord))
            records = saved(archive)["records"]
            water = [row for row in records["crossings"] if row["kind"] == "water"
                     and (tuple(row["from_region"]) in areas or tuple(row["to_region"]) in areas)]
            fire = sorted((row["tick"], row["kind"], row["source"], row["target"])
                          for row in records["events"] if row["kind"] in _FIRE and row["source"].startswith(_PREFIX))
            results.append((water, fire, grids, particles, path_valid, cold_path_valid))

    water, fire, grids, particles, _, _ = results[0]
    same_clock = len(results) == len(_ROUTES) and all(route[4] for route in results)
    water_both_ways = all(all(any(row["from_region"] == list(a) and row["to_region"] == list(b) for row in water)
                              for a, b in ((origin, coord), (coord, origin))) for coord in spots.values())
    reference_fire = all({kind for _, kind, source, _ in fire if source.startswith(f"{_PREFIX}{side}:")} == _FIRE
                         and all(_identity(side, f"rock:debris:{index}") in particles for index in range(3))
                         for side in spots)
    depth_error = max(abs(expected - actual) for route in results[1:] for coord in areas
                      for left, right in zip(grids[coord], route[2][coord], strict=True)
                      for expected, actual in zip(left, right, strict=True))
    return {
        "seam_uses_six_routes_with_real_departures": same_clock,
        "seam_reference_water_moves_both_ways": water_both_ways,
        "seam_reference_fire_chains_and_fragments": reference_fire,
        "seam_keeps_every_water_crossing": all(_same_water(water, route[0]) for route in results[1:]),
        "seam_keeps_every_fire_event": all(fire == route[1] for route in results[1:]),
        "seam_water_depth_error_m": depth_error,
        "seam_keeps_fragments": all(_same_fragments(particles, route[3]) for route in results[1:]),
        "seam_both_first_cold_returns_are_offscreen": all(route[5] for route in results[-2:]),
    }


SCENARIOS = {"timeskip_wet_seam": _wet_seam}
COMPLETE_RULE_CRITERIA = {}
WET_SEAM_CRITERIA = {"timeskip_wet_seam": (
    ("seam_uses_six_routes_with_real_departures", "eq", True),
    ("seam_reference_water_moves_both_ways", "eq", True),
    ("seam_reference_fire_chains_and_fragments", "eq", True),
    ("seam_keeps_every_water_crossing", "eq", True),
    ("seam_keeps_every_fire_event", "eq", True),
    ("seam_water_depth_error_m", "le", 1e-10),
    ("seam_keeps_fragments", "eq", True),
    ("seam_both_first_cold_returns_are_offscreen", "eq", True),
)}
