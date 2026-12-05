from enum import IntEnum


class SeedPool(IntEnum):
    TRAINING = 0
    DEVELOPMENT = 1
    FROZEN = 2


def seed_for(pool: SeedPool, index: int) -> int:
    if not isinstance(pool, SeedPool):
        raise ValueError("pool must be a SeedPool")
    if type(index) is not int or not 0 <= index < 2**61:
        raise ValueError("index must be a non-negative 61-bit integer")
    return (pool.value << 61) | index
