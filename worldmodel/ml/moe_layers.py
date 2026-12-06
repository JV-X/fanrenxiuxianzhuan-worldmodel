"""每个输入只计算由可学习路由器选出的两个专家。"""

from math import sqrt

import mlx.core as mx
import mlx.nn as nn


class ExpertLinear(nn.Module):
    def __init__(self, inputs: int, outputs: int, experts: int):
        super().__init__()
        limit = 1. / sqrt(inputs)
        self.weight = mx.random.uniform(-limit, limit, (experts, inputs, outputs))
        self.bias = mx.zeros((experts, outputs))

    def __call__(self, data, indices):
        weights = self.weight.astype(data.dtype)
        return mx.gather_mm(data, weights, rhs_indices=indices)[..., 0, :] + self.bias[indices]


class SparseMoE(nn.Module):
    def __init__(self, inputs: int, outputs: int, *, width=432, experts=6):
        super().__init__()
        if experts < 2:
            raise ValueError("Top-2 路由至少需要两个专家")
        self.experts = experts
        self.router = nn.Linear(inputs, experts)
        self.encode = ExpertLinear(inputs, width, experts)
        self.hidden = ExpertLinear(width, width, experts)
        self.decode = ExpertLinear(width, outputs, experts)

    def route(self, data):
        logits = self.router(data)
        indices = mx.stop_gradient(mx.argpartition(-logits, kth=1, axis=-1)[..., :2])
        selected = mx.take_along_axis(logits, indices, axis=-1)
        gates = mx.softmax(selected, axis=-1)
        broadcast = mx.broadcast_to(data[:, None, None, :], (len(data), 2, 1, data.shape[-1]))
        hidden = nn.silu(self.encode(broadcast, indices))
        hidden = nn.silu(self.hidden(hidden[..., None, :], indices))
        values = self.decode(hidden[..., None, :], indices)
        return (values * gates[..., None]).sum(axis=-2), indices, logits

    def __call__(self, data, mask=None):
        values, indices, logits = self.route(data)
        active = mx.ones((len(data),)) if mask is None else mask.astype(mx.float32)
        denominator = mx.maximum(active.sum(), 1.)
        used = (indices[..., None] == mx.arange(self.experts)).mean(axis=1)
        assignment = (used * active[:, None]).sum(axis=0) / denominator
        probabilities = (mx.softmax(logits, axis=-1) * active[:, None]).sum(axis=0) / denominator
        balance = self.experts * (assignment * probabilities).sum()
        return values, indices, balance

    @staticmethod
    def predict_cpu(data, weights):
        """在 CPU 上按被选中的专家成组执行，与训练使用相同的网络。"""
        import numpy as np

        logits = data @ weights["router.weight"].T + weights["router.bias"]
        experts = np.argpartition(-logits, kth=1, axis=1)[:, :2]
        selected = np.take_along_axis(logits, experts, axis=1)
        gates = np.exp(selected - selected.max(axis=1, keepdims=True))
        gates /= gates.sum(axis=1, keepdims=True)
        result = np.zeros((len(data), weights["decode.bias"].shape[-1]), dtype=np.float32)
        for expert in np.unique(experts):
            rows, positions = np.nonzero(experts == expert)
            values = data[rows]
            for layer in ("encode", "hidden"):
                values = values @ weights[f"{layer}.weight"][expert] + weights[f"{layer}.bias"][expert]
                values /= 1. + np.exp(-np.clip(values, -80., 80.))
            values = values @ weights["decode.weight"][expert] + weights["decode.bias"][expert]
            result[rows] += gates[rows, positions, None] * values
        return result
