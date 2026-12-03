"""记录推演前已知的喷火设置，供实体图模型使用。"""

import numpy as np

from stage2.layouts import ENTITY_KINDS


ENTITY_SLOTS = tuple(ENTITY_KINDS)
FIRE_SIZE = 14
FIRE_INPUT_SCALES = (2, 2, 20, 120, 1, 10, 42, 16, 42, 1, 1, 1, 1, 1)
BEAST_KINDS = {"fire_fox", "fire_crow", "fox", "crow"}


def fire_setup(initial):
    setup = np.zeros((len(ENTITY_SLOTS), FIRE_SIZE), np.float32)
    for index, key in enumerate(ENTITY_SLOTS):
        actor = initial["entities"].get(key, {})
        if actor.get("kind") not in BEAST_KINDS:
            continue
        air = actor["kind"] in {"fire_crow", "crow"}
        target = actor.get("fire_target")
        aim = actor.get("fire_aim")
        direction = actor.get("fire_direction")
        setup[index] = [
            actor.get("fire_effort", 1.45 if air else 1.75), actor.get("fire_radius", 0.90 if air else 0.72),
            actor.get("fire_reach", 20.0 if air else 13.0), actor.get("fire_duration_ticks", 76 if air else 120),
            0.18 if air else 0.45, ENTITY_SLOTS.index(target) + 1 if target in ENTITY_SLOTS else 0,
            *(aim if aim is not None else (0, 0, 0)), *(direction if direction is not None else (0, 0, 0)),
            int(aim is not None), int(direction is not None),
        ]
    return setup
