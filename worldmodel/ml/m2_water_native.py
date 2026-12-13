"""用原生批处理结算水格，跨区接缝与事件仍由世界服务统一记录。"""

import ctypes
from functools import cache
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import numpy as np

from worldmodel.schema.units import AIR_CELLS, DT, SURFACE_CELL_M, SURFACE_CELLS
from worldmodel.schema.world_state import SURFACE_SHAPE
from worldmodel.sim.stage_c_water import (
    MIN_DEPTH, _reference_evolve, _reference_outflow, _surface_grid, _surface_rain, _water_offers, move_water,
)


_LIBRARY = "m2-water.dylib"


def build(path, *, source=Path(__file__).with_suffix(".cpp")):
    path = Path(path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=path.parent) as directory:
        output = Path(directory) / path.name
        subprocess.run(["/usr/bin/xcrun", "clang++", "-std=c++17", "-O3", "-ffp-contract=off", "-dynamiclib",
                        str(source), "-o", str(output)],
                       check=True, capture_output=True, timeout=60)
        output.replace(path)
    return path


def _pointers(fields):
    return (field.ctypes.data for field in fields)


def _double_grid(field, shape, *, output=False):
    return (field.shape == shape and field.dtype == np.float64 and field.flags.c_contiguous
            and field.flags.aligned and (not output or field.flags.writeable))


class NativeWater:
    def __init__(self, path):
        self._library = ctypes.CDLL(str(path))
        self._route = self._library.m2_water_v1_route
        self._route.argtypes = [ctypes.c_int, *([ctypes.c_double] * 3), *([ctypes.c_void_p] * 8)]
        self._route.restype = None
        self._evolve = self._library.m2_water_v1_evolve
        self._evolve.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_double, ctypes.c_double,
                                 *([ctypes.c_void_p] * 9)]
        self._evolve.restype = ctypes.c_bool

    def route(self, chunk, mobile, ground, edges):
        inputs = ground, chunk.water_depth, chunk.base_water_depth, chunk.ice
        flow = chunk.water_flow
        if (not all(_double_grid(field, SURFACE_SHAPE) for field in inputs)
                or not _double_grid(flow, (*SURFACE_SHAPE, 2), output=True)):
            return _water_offers(chunk, mobile, ground, edges, _reference_outflow)
        boundaries = np.asarray(tuple(edges), dtype=np.float64, order="C")
        amount = np.empty_like(ground)
        direction = np.empty(ground.shape, dtype=np.int8)
        self._route(SURFACE_CELLS, DT, SURFACE_CELL_M, MIN_DEPTH,
                    *_pointers((*inputs, boundaries, flow, amount, direction)))
        return amount, direction

    def evolve(self, chunk):
        air = chunk.temp[1], chunk.rain[1], chunk.roof[1]
        base = chunk.base_water_depth
        depth, flow = chunk.water_depth, chunk.water_flow
        scalar_outputs = depth, chunk.ice, chunk.water_temp, chunk.soil_wetness
        if (all(_double_grid(field, (AIR_CELLS, AIR_CELLS)) for field in air)
                and _double_grid(base, SURFACE_SHAPE)
                and all(_double_grid(field, SURFACE_SHAPE, output=True) for field in scalar_outputs)
                and _double_grid(flow, (*SURFACE_SHAPE, 2), output=True)):
            fields = (*air, base, depth, flow, *scalar_outputs[1:])
            if self._evolve(SURFACE_CELLS, AIR_CELLS, DT, MIN_DEPTH, *_pointers(fields)):
                return
        _reference_evolve(chunk, _surface_grid(chunk.temp[1]), _surface_rain(chunk))

    def __call__(self, world, context):
        move_water(world, context, route=self.route, evolve_raw=self.evolve)


def load_native(source, library, loader):
    if sys.platform != "darwin":
        return None
    bundled = source.with_name(library)
    try:
        if bundled.is_file():
            return loader(bundled)
        root = source.resolve().parents[2]
        implementation = source.with_suffix(".cpp")
        identity = sha256(implementation.read_bytes()).hexdigest()[:20]
        target = root / "assets" / "native" / Path(library).stem / identity / library
        return loader(target if target.is_file() else build(target, source=implementation))
    except (AttributeError, OSError, subprocess.SubprocessError):
        return None


@cache
def release_water():
    return load_native(Path(__file__), _LIBRARY, NativeWater) or move_water
