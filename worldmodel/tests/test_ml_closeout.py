import importlib.util
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from worldmodel.runtime.self_test import _start_configured, _return_distance
from worldmodel.schema.units import TICK_RATE


class ServiceRouteTests(unittest.TestCase):
    def test_generator_is_selected_at_start_and_remaining_operators_switch(self):
        selected = {"G": "terrain", "T": "fast", "A": "weather"}
        replies = [
            {"modules": {"G": "terrain", "A": "reference", "T": "reference"}},
            {"modules": {"G": "terrain", "A": "weather", "T": "reference"}},
            {"modules": {"G": "terrain", "A": "weather", "T": "fast"}},
        ]
        with patch("worldmodel.runtime.self_test._request", side_effect=replies) as request:
            state = _start_configured("process", selected, seed=7)
        self.assertEqual(state["modules"], selected)
        self.assertEqual(request.call_args_list[0].kwargs, {"seed": 7, "generator_backend": "terrain"})
        self.assertEqual([item.kwargs["stage"] for item in request.call_args_list[1:]], ["A", "T"])

    def test_five_kilometre_route_counts_each_direction(self):
        self.assertEqual(_return_distance(5000., 55., TICK_RATE), 2182)
        self.assertEqual(_return_distance(110., 55., TICK_RATE), 48)


    def test_render_wind_matches_full_ambient_read_at_chunk_borders(self):
        from worldmodel.schema.world_state import WorldKey, WorldState

        world = WorldState(WorldKey(14), flat_ground=0.)
        for ix in (-1, 0, 1):
            chunk = world.chunk((ix, 0))
            chunk.wind[:] = (ix + 3., ix / 2., -ix)
        for position in ((0.25, 12., 7.), (-.1, 30., 6.), (127.985, 4., 30.), (128.125, 5., 18.)):
            with self.subTest(position=position):
                self.assertEqual(world.wind_at(position), world.ambient(position).wind)

@unittest.skipUnless(importlib.util.find_spec("mlx"), "需要 MLX")
class BackendRegistrationTests(unittest.TestCase):
    def test_all_named_checkpoints_resolve_to_runtime_operators(self):
        from worldmodel.ml import backends

        fake = lambda *args: None
        loader = SimpleNamespace(load=lambda path: fake)
        with patch("worldmodel.ml.backends.import_module", return_value=SimpleNamespace(
            StageAModel=loader, StageB=loader, ChunkGenerator=loader, TimeSkipModel=loader,
        )) as imported:
            actual = backends.register_checkpoints([
                "A:weather=a.safetensors", "B:forces=b.safetensors", "G:terrain=g.safetensors", "T:fast=t.safetensors",
            ])
        self.assertEqual(actual, {"A": {"weather": fake}, "B": {"forces": fake},
                                  "G": {"terrain": fake}, "T": {"fast": fake}})
        self.assertEqual([call.args[0] for call in imported.call_args_list],
                         ["worldmodel.ml.model_stage_a", "worldmodel.ml.model_stage_b",
                          "worldmodel.ml.model_chunk_g", "worldmodel.ml.model_timeskip_t"])
