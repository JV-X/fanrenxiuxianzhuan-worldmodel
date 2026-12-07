"""薄的 Metal 执行层，将同一组已训练专家在一个提交中完成。"""

_FREEZING_PRECISION_BAND_C = 1e-4


class MetalFieldNetwork:
    def __init__(self, parameters, *, active_fields=None, temperature=None):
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
        self.weather = [mx.array(parameters[name]) for name in (
            "linear_rain", "linear_storm", "linear_light", "light_floor",
        )]
        self.temperature = temperature
        self.air = ([mx.array(array) for array in (temperature.dry, temperature.wet, temperature.knots)]
                    if temperature is not None else [mx.zeros(1)] * 3)
        self.kernel = mx.fast.metal_kernel(
            name="stage_a_fields",
            input_names=["rows", "mean", "scale", "router", "router_bias", "encode", "encode_bias",
                         "hidden", "hidden_bias", "decode", "decode_bias", "output_scale",
                         "rain_weights", "storm_weights", "light_weights", "light_floor",
                         "dry_temp", "wet_temp", "knots"],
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
                if (!FULL) {
                    for (int f = 0; f < O; f++)
                        output[row * O + f] = final_values[f] * output_scale[f];
                    return;
                }

                const uint start = row * I;
                const float base = rows[start], warmth = rows[start+2], sun = rows[start+3];
                const float height = rows[start+4] / 100.0f;
                const float cover = rows[start+8], rain = rows[start+6], storm = rows[start+7];
                float air_temp = dry_temp[0] + base*dry_temp[1] + warmth*dry_temp[2] + height*dry_temp[3];
                air_temp += cover * (dry_temp[4] + base*dry_temp[5] + warmth*dry_temp[6] + height*dry_temp[7]);
                const float nearby = rows[start+10];
                const float layer = rows[start+5];
                if (nearby > 0 && layer >= 0 && layer <= 3 && floor(layer) == layer) {
                    // 每层温度头包含水深、水边及其分段乘积的三组系数。
                    const uint offset = uint(layer) * 42;
                    const float depth = rows[start+9];
                    float landscape[14] = {depth, nearby, float(depth > 0), 1.0f};
                    for (uint k = 0; k < 5; ++k) {
                        landscape[4 + k] = max(depth - knots[k], 0.0f);
                        landscape[9 + k] = max(nearby - knots[k], 0.0f);
                    }
                    float adjustment = 0;
                    for (uint k = 0; k < 14; ++k)
                        adjustment += landscape[k] * (wet_temp[offset+k] + wet_temp[offset+14+k]*air_temp
                                                       + wet_temp[offset+28+k]*cover);
                    air_temp += adjustment;
                }

                const float rain_terms[3] = {rain, cover, rain*cover};
                const float storm_terms[3] = {storm, rain, cover};
                const float light_terms[9] = {sun, cover, rain, storm, sun*cover, sun*rain, sun*storm,
                                              sun*cover*rain, sun*cover*storm};
                float out_rain = rain_weights[0], out_storm = storm_weights[0], out_light = light_weights[0];
                for (uint k = 0; k < 3; ++k) {
                    out_rain += rain_weights[1+k] * rain_terms[k];
                    out_storm += storm_weights[1+k] * storm_terms[k];
                }
                for (uint k = 0; k < 9; ++k) out_light += light_weights[1+k] * light_terms[k];
                output[row*9] = air_temp;
                output[row*9+1] = out_rain;
                output[row*9+2] = out_storm;
                output[row*9+3] = max(light_floor[0], out_light);
                for (int f = 0; f < O; f++) output[row*9+4+f] = final_values[f] * output_scale[f];
            """,
        )
        import numpy as np

        # 载入时预热一次 Metal 着色器编译，避免开局首步出现冷启动尖峰。
        self._predict(np.zeros((1, self.inputs), dtype=np.float32), full=(temperature is not None))

    def __call__(self, rows):
        return self._predict(rows, full=False)

    def with_weather(self, rows):
        import numpy as np

        if self.temperature is None:
            raise ValueError("合并的环境预测需要独立气温权重")
        prediction = self._predict(rows, full=True)
        near_freezing = np.abs(prediction[:, 0]) < _FREEZING_PRECISION_BAND_C
        if near_freezing.any():
            # 地表以零度区分冻融，临界格使用与 CPU 后端相同的求值精度。
            prediction = prediction.copy()
            prediction[near_freezing, 0] = self.temperature(rows[near_freezing])
        return prediction

    def _predict(self, rows, *, full):
        import numpy as np

        mx = self.mx
        result, = self.kernel(
            inputs=[mx.array(rows), *self.args, *self.weather, *self.air],
            template=[("I", self.inputs), ("O", self.outputs), ("W", self.width), ("E", self.experts),
                      ("FULL", full)],
            grid=(len(rows), 1, 1), threadgroup=(128, 1, 1),
            output_shapes=[(len(rows), 9 if full else self.outputs)], output_dtypes=[mx.float32],
        )
        return np.asarray(result)
