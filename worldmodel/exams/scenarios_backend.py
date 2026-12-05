from contextlib import contextmanager
from contextvars import ContextVar

from worldmodel.schema.world_state import WorldState
from worldmodel.sim.engine import Simulator


_simulator_options = ContextVar('exam_simulator_options', default={})


@contextmanager
def using_simulator_options(options):
    token = _simulator_options.set(options)
    try:
        yield
    finally:
        _simulator_options.reset(token)


def generator_options():
    generator = _simulator_options.get().get('generator')
    return {'generator': generator} if generator is not None else {}


def create_world(key, *, flat_ground=None):
    return WorldState(key, flat_ground=flat_ground, **generator_options())


def create_simulator(world):
    options = {key: value for key, value in _simulator_options.get().items() if key != 'generator'}
    return Simulator(world, **options)


def load_simulator(path):
    return Simulator.load(path, **_simulator_options.get())
