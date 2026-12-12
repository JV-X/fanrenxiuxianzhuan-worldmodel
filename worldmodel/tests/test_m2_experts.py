import tempfile
import unittest
from pathlib import Path

import numpy as np


class M2ExpertTests(unittest.TestCase):
    def test_production_capacity_accounts_for_all_weights_and_live_routes(self):
        from worldmodel.ml.m2_experts import ONLINE_CLUSTERS, ONLINE_PARAMETER_LIMIT, production_capacity, production_config

        capacity = production_capacity()
        self.assertEqual(tuple(capacity.by_cluster), ("G", "A", "B", "C", "D", "T"))
        self.assertTrue(22_000_000 <= capacity.parameters <= 25_000_000)
        step_total = sum(capacity.by_cluster[cluster].maximum_step_parameters for cluster in ONLINE_CLUSTERS)
        self.assertEqual(step_total, capacity.online_active_per_row)
        self.assertLessEqual(step_total, ONLINE_PARAMETER_LIMIT)
        for cluster, config in capacity.by_cluster.items():
            self.assertEqual(config.parameters, sum(np.prod(shape) for shape in config.parameter_shapes.values()))
            self.assertEqual(config.cluster, cluster)
        changed = production_config("B", inputs=7, outputs=3)
        self.assertEqual(changed.parameter_shapes["shared.weight"][1], 7)
        self.assertEqual(changed.parameter_shapes["specialist_output.bias"][1], 3)

    def test_checkpoint_drives_both_top_two_routes_and_exact_load_counts(self):
        from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor

        config = ExpertConfig("D", 1, 1, context=2, families=3, experts_per_family=3, width=2)
        weights = {name: np.zeros(shape, np.float32) for name, shape in config.parameter_shapes.items()}
        weights["family_router.bias"][:] = [-1, 1, 2]
        weights["specialist_router.bias"][:] = [[0, 0, 0], [1, 2, 0], [2, 0, 1]]
        weights["specialist_output.bias"][:, 0] = [10_000, 10_000, 10_000, 1, 2, 10_000, 4, 10_000, 8]
        values = np.array([[0.3], [0.8]], dtype=np.float32)
        predictor = M2Predictor(config, weights)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "d.safetensors"
            predictor.save(path)
            reopened = M2Predictor.load(path)
        predicted, routes = reopened.predict_with_routes(values)
        np.testing.assert_array_equal(routes.families, [[2, 1], [2, 1]])
        np.testing.assert_array_equal(routes.experts, [[[0, 2], [1, 0]], [[0, 2], [1, 0]]])
        first = np.exp(1.0) / (1.0 + np.exp(1.0))
        expected = first * (first * 4 + (1 - first) * 8) + (1 - first) * (first * 2 + (1 - first))
        np.testing.assert_allclose(predicted, [[expected], [expected]], rtol=1e-6)
        np.testing.assert_array_equal(reopened.predict(values), predicted)
        usage = routes.statistics(config)
        np.testing.assert_array_equal(usage.family_counts, [0, 2, 2])
        np.testing.assert_array_equal(usage.expert_counts, [[0, 0, 0], [2, 2, 0], [2, 0, 2]])
        self.assertEqual(usage.batch_unique_parameters, usage.active_parameters_per_row)
        self.assertLess(usage.batch_unique_parameters, config.parameters)

    def test_empty_batch_accounts_for_no_active_parameters(self):
        from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor

        config = ExpertConfig("G", 2, 1, context=2, families=2, experts_per_family=2, width=2)
        weights = {name: np.zeros(shape, np.float32) for name, shape in config.parameter_shapes.items()}
        values, route = M2Predictor(config, weights).predict_with_routes(np.empty((0, 2), np.float32))
        self.assertEqual(values.shape, (0, 1))
        self.assertEqual(route.statistics(config).batch_unique_parameters, 0)

    def test_different_rows_measure_weight_union_once_per_expert(self):
        from worldmodel.ml.m2_experts import ExpertConfig, RouteTrace

        config = ExpertConfig("C", 1, 1, context=2, families=3, experts_per_family=2, width=2)
        route = RouteTrace(np.array([[0, 1], [1, 2]]), np.array([[[0, 1], [0, 1]], [[0, 1], [0, 1]]]))
        usage = route.statistics(config)
        self.assertEqual(usage.batch_unique_parameters, config.parameters)
        self.assertLess(usage.active_parameters_per_row, usage.batch_unique_parameters)

    def test_single_anchor_and_fixed_route_preserve_each_rows_mixture(self):
        from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor, RouteTrace

        config = ExpertConfig("A", 5, 3, context=8, families=4, experts_per_family=4, width=12,
                              step_shared_routes=True)
        rng = np.random.default_rng(15)
        inputs = rng.normal(size=(18, config.inputs)).astype(np.float32)
        weights = {name: rng.normal(0, .3, shape).astype(np.float32)
                   for name, shape in config.parameter_shapes.items()}
        predictor = M2Predictor(config, weights)
        expected, routes = predictor.predict_with_routes(inputs, route_anchors=np.zeros(len(inputs), dtype=int))
        anchor = RouteTrace(routes.families[:1], routes.experts[:1])
        for options in ({"route_anchors": 0}, {"fixed_route": anchor}):
            values, actual = predictor.predict_with_routes(inputs, **options)
            np.testing.assert_array_equal(values, expected)
            np.testing.assert_array_equal(actual.families, routes.families)
            np.testing.assert_array_equal(actual.experts, routes.experts)

    def test_mlx_and_numpy_use_the_same_saved_network_and_route_order(self):
        try:
            import mlx.core as mx
        except ImportError:
            self.skipTest("需要安装 MLX")
        from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
        from worldmodel.ml.m2_train import M2Network

        config = ExpertConfig("T", 3, 2, context=4, families=4, experts_per_family=4, width=5)
        rng = np.random.default_rng(13)
        x = rng.normal(size=(13, config.inputs)).astype(np.float32)
        weights = {name: rng.normal(0, .3, shape).astype(np.float32) for name, shape in config.parameter_shapes.items()}
        # 各家族的并列分数应在两个执行端按同一规则取较小编号。
        weights["specialist_router.weight"][:] = 0
        weights["specialist_router.bias"][:] = [0, 1, 1, 0]
        predictor = M2Predictor(config, weights)
        numpy_values, trace = predictor.predict_with_routes(x)
        with mx.stream(mx.cpu):
            model = M2Network(config)
            model.load_weights([(name, mx.array(value)) for name, value in predictor.weights.items()])
            ml_values, families, experts, _, _ = model.route(mx.array(x))
            mx.eval(ml_values, families, experts)
        np.testing.assert_array_equal(np.asarray(families), trace.families)
        np.testing.assert_array_equal(np.asarray(experts), trace.experts)
        np.testing.assert_array_equal(trace.experts, np.broadcast_to([1, 2], trace.experts.shape))
        np.testing.assert_allclose(np.asarray(ml_values), numpy_values, rtol=1e-6, atol=1e-6)

    def test_sparse_gradient_training_learns_on_unseen_rows_and_updates_both_routers(self):
        try:
            import mlx.core as mx
        except ImportError:
            self.skipTest("需要安装 MLX")
        from worldmodel.ml.m2_experts import ExpertConfig
        from worldmodel.ml.m2_train import train_cluster

        rng = np.random.default_rng(42)
        x = rng.uniform(-1, 1, (232, 3)).astype(np.float32)
        y = (2 * x[:, 0] - x[:, 1] + 0.5 * x[:, 2] ** 2)[:, None]
        config = ExpertConfig("B", 3, 1, context=6, families=3, experts_per_family=3, width=9)
        early = train_cluster(config, x[:192], y[:192], epochs=1, seed=7, balance=0, device=mx.cpu)
        trained = train_cluster(config, x[:192], y[:192], epochs=18, resume=early, device=mx.cpu)
        predicted, routes = trained.predictor.predict_with_routes(x[192:])
        self.assertLess(np.mean((predicted - y[192:]) ** 2), 0.05)
        self.assertLess(trained.losses[-1], early.losses[0] * 0.1)
        for name in ("family_router.weight", "specialist_router.weight", "specialist_output.weight"):
            self.assertFalse(np.array_equal(early.predictor.weights[name], trained.predictor.weights[name]))
        usage = routes.statistics(config)
        self.assertGreater(np.count_nonzero(usage.family_counts), 2)
        self.assertEqual(usage.expert_counts.sum(), 4 * len(predicted))

    def test_grouped_mlx_and_numpy_use_the_same_routes_and_row_weights(self):
        try:
            import mlx.core as mx
        except ImportError:
            self.skipTest("需要安装 MLX")
        from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
        from worldmodel.ml.m2_train import M2Network, _route_anchors, _training_batches

        config = ExpertConfig("C", 3, 2, context=4, families=4, experts_per_family=4, width=5,
                              step_shared_routes=True)
        rng = np.random.default_rng(14)
        x = rng.normal(size=(13, config.inputs)).astype(np.float32)
        weights = {name: rng.normal(0, .3, shape).astype(np.float32) for name, shape in config.parameter_shapes.items()}
        predictor = M2Predictor(config, weights)
        groups = np.repeat([2, 5, 9], [4, 6, 3])
        batches = list(_training_batches(rng, len(x), 5, groups))
        self.assertEqual(sorted(row for rows, _ in batches for row in rows), list(range(len(x))))
        self.assertEqual(sorted(len(rows) for rows, _ in batches), [3, 4, 6])
        for rows, anchors in batches:
            np.testing.assert_array_equal(groups[rows], groups[rows[anchors]])
        anchors = _route_anchors(groups)
        values, trace = predictor.predict_with_routes(x, route_anchors=anchors)
        np.testing.assert_array_equal(trace.families, trace.families[anchors])
        np.testing.assert_array_equal(trace.experts, trace.experts[anchors])
        with mx.stream(mx.cpu):
            model = M2Network(config)
            model.load_weights([(name, mx.array(value)) for name, value in predictor.weights.items()])
            ml_values, families, experts, _, _ = model.route(mx.array(x), mx.array(anchors))
            mx.eval(ml_values, families, experts)
        np.testing.assert_array_equal(np.asarray(families), trace.families)
        np.testing.assert_array_equal(np.asarray(experts), trace.experts)
        np.testing.assert_allclose(np.asarray(ml_values), values, rtol=1e-6, atol=1e-6)

    def test_resume_from_disk_matches_uninterrupted_training(self):
        try:
            import mlx.core as mx
        except ImportError:
            self.skipTest("需要安装 MLX")
        from worldmodel.ml.m2_experts import ExpertConfig, M2Predictor
        from worldmodel.ml.m2_train import TrainingResult, train_cluster

        x = np.linspace(-1, 1, 21, dtype=np.float32).reshape(-1, 1)
        y = np.concatenate((x - 1, x * 2 + 3), axis=1)
        mask = np.ones_like(y, dtype=bool)
        mask[::2, 1] = False
        y[~mask] = np.nan
        config = ExpertConfig("A", 1, 2, context=3, families=3, experts_per_family=3, width=5, step_shared_routes=True)
        groups = np.arange(len(x)) // 3
        first = train_cluster(config, x, y, output_mask=mask, epochs=2, batch_size=7, seed=12, device=mx.cpu,
                              route_groups=groups)
        complete = train_cluster(config, x, y, output_mask=mask, epochs=4, batch_size=7, seed=12, device=mx.cpu,
                                 route_groups=groups)
        with tempfile.TemporaryDirectory() as directory:
            train_path = Path(directory) / "resume.safetensors"
            weight_path = Path(directory) / "inference.safetensors"
            first.save_checkpoint(train_path)
            first.predictor.save(weight_path)
            restored = TrainingResult.load_checkpoint(train_path)
            exported = M2Predictor.load(weight_path)
        np.testing.assert_array_equal(exported.predict(x), first.predictor.predict(x))
        np.testing.assert_array_equal(restored.predictor.predict(x), first.predictor.predict(x))
        resumed = train_cluster(config, x, y, output_mask=mask, epochs=2, resume=restored, device=mx.cpu,
                                route_groups=groups)
        np.testing.assert_array_equal(resumed.predictor.predict(x), complete.predictor.predict(x))
        np.testing.assert_array_equal(resumed.losses, complete.losses)


if __name__ == "__main__":
    unittest.main()
