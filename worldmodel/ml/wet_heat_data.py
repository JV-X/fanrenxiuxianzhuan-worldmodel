"""用参考模拟器制作失水、温升和蒸汽监督数据。"""

from dataclasses import dataclass

import numpy as np

from worldmodel.exams.leakage import audit_against_frozen
from worldmodel.exams.seeds import SeedPool, seed_for
from worldmodel.ml.wet_heat import MATERIAL_NAMES
from worldmodel.schema.materials import MATERIALS
from worldmodel.schema.world_state import Ambient, Entity, WorldKey, WorldState
from worldmodel.sim.stage_c_matter import Contact, _spend_heat


@dataclass(frozen=True, slots=True)
class WetHeatData:
    inputs: np.ndarray
    targets: np.ndarray
    materials: np.ndarray
    categories: np.ndarray
    capacity_inputs: np.ndarray
    capacity_targets: np.ndarray


def _source_rows(split, seeds):
    if split == "training":
        pool = SeedPool.TRAINING
        layouts = ("east-shelf", "east-basin", "east-mound")
        origins = ((18., 24.), (56., 88.), (94., 44.))
        direction = 1.
    else:
        pool = SeedPool.DEVELOPMENT
        layouts = ("west-trough", "west-ledge", "west-pool")
        origins = ((-26., -14.), (-64., -105.), (-100., -58.))
        direction = -1.
    return [{
        "seed": seed_for(pool, 1_100_000 + index),
        "split": split,
        "layout_family": f"heated-object-{layouts[index % len(layouts)]}",
        "position": (
            origins[index % len(layouts)][0] + direction * index * 3., .5,
            origins[index % len(layouts)][1] - direction * index * 7.,
        ),
    } for index in range(seeds)]


def datasets(training_count, development_count):
    sources = {"training": _source_rows("training", 24), "development": _source_rows("development", 8)}
    audit = audit_against_frozen(row for collection in sources.values() for row in collection)
    return {
        "training": _produce(sources["training"], training_count),
        "development": _produce(sources["development"], development_count),
    }, audit


def _label(world, entity, contact, chunk, cell, inputs):
    heat, wetness, temperature, _, immersion, depth, water_temp = inputs
    entity.wetness, entity.temp = wetness, temperature
    contact.immersion, contact.steam = immersion, 0.
    chunk.water_temp[cell], chunk.water_depth[cell] = water_temp, depth
    gain = _spend_heat(world, entity, contact, (heat,))
    return (wetness - entity.wetness, entity.temp - temperature, contact.steam,
            float(chunk.water_temp[cell]) - water_temp, gain)


def _produce(sources, count):
    inputs = np.empty((count, 7), dtype=np.float64)
    targets = np.empty((count, 5), dtype=np.float64)
    materials = np.empty(count, dtype=np.int8)
    categories = np.empty(count, dtype="U18")
    capacity_inputs = np.empty(count, dtype=np.float64)
    capacity_targets = np.empty(count, dtype=np.float64)
    for index, row in enumerate(sources):
        rng = np.random.default_rng(row["seed"])
        world = WorldState(WorldKey(row["seed"]), flat_ground=0.)
        position = row["position"]
        chunk, grid_row, column = world.surface_cell(*position[::2])
        cell = grid_row, column
        entity = Entity("heat-probe", "dry_wood", position)
        contact = Contact(Ambient(), MATERIALS[entity.material], 0., 0., 0., 20.)
        for sample in range(index, count, len(sources)):
            material = int(rng.integers(len(MATERIAL_NAMES)))
            entity.material = MATERIAL_NAMES[material]
            contact.material = MATERIALS[entity.material]
            conductivity = contact.material.conductivity
            phase = int(rng.integers(12))
            quantum = float(np.exp(rng.uniform(-3., 9.6)))
            initial_temp = float(rng.uniform(-20., 1000.))
            water_temp = float(rng.uniform(-2., 89.))
            depth = float(np.exp(rng.uniform(-2.5, 2.5)))
            if phase in (0, 1, 2, 3):
                quantum = float(np.exp(rng.uniform(.5, 6.0)))
            capacity_inputs[sample] = quantum
            capacity_targets[sample] = _label(
                world, entity, contact, chunk, cell, (quantum, 1., initial_temp, conductivity, 0., 0., 0.),
            )[0]
            wetness, immersion, label = float(rng.uniform()), 0., "dry_air"
            if phase in (0, 1, 2, 3):
                offset = (.005, .01, .02)[int(rng.integers(3))]
                side = -1. if phase in (0, 1) else 1.
                wetness = capacity_targets[sample] + side * offset
                if 0. < wetness < 1.:
                    label = "above_dry_line" if side < 0. else "below_dry_line"
                else:
                    wetness = float(rng.uniform())
            elif phase in (4, 5, 6):
                immersion, label = 1., "submerged"
                initial_temp = float(rng.uniform(-10., 105.) if phase != 6 else rng.uniform(50., 850.))
            elif phase in (7, 8):
                wetness = 0.
            elif phase == 9:
                quantum, label = 0., "unheated"
            elif phase == 10:
                wetness, label = 1., "fully_wet"
            if immersion < 1.:
                depth, water_temp = 0., 0.
            values = (quantum, wetness, initial_temp, conductivity, immersion, depth, water_temp)
            inputs[sample] = values
            targets[sample] = _label(world, entity, contact, chunk, cell, values)
            materials[sample] = material
            categories[sample] = label
    return WetHeatData(inputs, targets, materials, categories, capacity_inputs, capacity_targets)
