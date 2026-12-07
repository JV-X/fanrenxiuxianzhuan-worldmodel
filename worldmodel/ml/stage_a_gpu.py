"""薄的 Metal 执行层，将同一组已训练专家在一个提交中完成。"""


class MetalFieldNetwork:
    def __init__(self, parameters, *, active_fields=None):
        import mlx.core as mx

        from worldmodel.ml.model_stage_a import LEARNED_FIELDS, INPUTS, SCALES

        self.mx = mx
        self.inputs = INPUTS
        active_fields = LEARNED_FIELDS if active_fields is None else active_fields
        self.outputs = len(active_fields)
        self.width = parameters["hidden.bias"].shape[-1]
        self.experts = parameters["router.bias"].size
        self.args = [mx.array(parameters[name]) for name in (
            "mean", "scale", "router.weight", "router.bias", "encode.weight", "encode.bias",
            "hidden.weight", "hidden.bias", "decode.weight", "decode.bias",
        )] + [mx.array(SCALES[list(active_fields)])]
        self.kernel = mx.fast.metal_kernel(
            name="stage_a_fields",
            input_names=["rows", "mean", "scale", "router", "router_bias", "encode", "encode_bias",
                         "hidden", "hidden_bias", "decode", "decode_bias", "output_scale"],
            output_names=["output"],
            source="""
                const uint row = thread_position_in_grid.x;
                if (row >= rows_shape[0]) return;
                float input[I];
                for (int f = 0; f < I; f++) input[f] = (rows[row * I + f] - mean[f]) / scale[f];

                int best = -1, second = -1;
                float first_score = -INFINITY, second_score = -INFINITY;
                for (int e = 0; e < E; e++) {
                    float score = router_bias[e];
                    for (int f = 0; f < I; f++) score += input[f] * router[e * I + f];
                    if (score > first_score) {
                        second = best;
                        second_score = first_score;
                        best = e;
                        first_score = score;
                    } else if (score > second_score) {
                        second = e;
                        second_score = score;
                    }
                }

                const float gate = 1.0f / (1.0f + exp(second_score - first_score));
                float final_values[O];
                for (int f = 0; f < O; f++) final_values[f] = 0.0f;
                for (int pick = 0; pick < 2; pick++) {
                    const int expert = pick == 0 ? best : second;
                    const float weight = pick == 0 ? gate : 1.0f - gate;
                    float first[W];
                    float next[W];
                    for (int h = 0; h < W; h++) {
                        first[h] = encode_bias[expert * W + h];
                        next[h] = hidden_bias[expert * W + h];
                    }
                    for (int f = 0; f < I; f++)
                        for (int h = 0; h < W; h++)
                            first[h] += input[f] * encode[(expert * I + f) * W + h];
                    for (int f = 0; f < W; f++) {
                        const float value = first[f] / (1.0f + exp(-first[f]));
                        for (int h = 0; h < W; h++)
                            next[h] += value * hidden[(expert * W + f) * W + h];
                    }
                    float values[O];
                    for (int f = 0; f < O; f++) values[f] = decode_bias[expert * O + f];
                    for (int h = 0; h < W; h++) {
                        const float value = next[h] / (1.0f + exp(-next[h]));
                        for (int f = 0; f < O; f++) values[f] += value * decode[(expert * W + h) * O + f];
                    }
                    for (int f = 0; f < O; f++) final_values[f] += weight * values[f];
                }
                for (int f = 0; f < O; f++) output[row * O + f] = final_values[f] * output_scale[f];
            """,
        )

    def __call__(self, rows):
        import numpy as np

        mx = self.mx
        result, = self.kernel(
            inputs=[mx.array(rows), *self.args],
            template=[("I", self.inputs), ("O", self.outputs), ("W", self.width), ("E", self.experts)],
            grid=(len(rows), 1, 1), threadgroup=(128, 1, 1),
            output_shapes=[(len(rows), self.outputs)], output_dtypes=[mx.float32],
        )
        return np.asarray(result)
