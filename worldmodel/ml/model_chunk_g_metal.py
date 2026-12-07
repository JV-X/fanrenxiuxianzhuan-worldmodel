"""区块预读线程上的 Metal 推理。"""

import mlx.core as mx
import numpy as np

from worldmodel.ml.model_chunk_g import HYDRO_BORDER
from worldmodel.schema.units import SURFACE_CELLS

_HYDRO_ROWS = np.arange(SURFACE_CELLS ** 2).reshape(SURFACE_CELLS, SURFACE_CELLS)[
    HYDRO_BORDER:-HYDRO_BORDER, HYDRO_BORDER:-HYDRO_BORDER
].ravel()


def build_predictor(land_weights, hydro_weights):
    if not mx.metal.is_available():
        raise ValueError("这组 Chunk-G 权重需要可用的 Metal 执行设备")
    stream = mx.new_thread_local_stream(mx.gpu)
    with mx.stream(stream):
        land, hydro = (
            tuple((mx.array(weight, dtype=mx.float32).T, mx.array(bias, dtype=mx.float32))
                  for weight, bias in network)
            for network in (land_weights, hydro_weights)
        )
        mx.eval(*(tensor for network in (land, hydro) for layer in network for tensor in layer))

    def network(data, layers):
        for weight, bias in layers[:-1]:
            values = mx.addmm(bias, data, weight)
            data = values * mx.sigmoid(values)
        weight, bias = layers[-1]
        return mx.addmm(bias, data, weight)

    @mx.compile
    def both(land_input, hydro_input):
        return network(land_input, land), network(hydro_input, hydro)

    def predict(land_input, hydro_input):
        # 水系边缘由共享接口覆盖，只有实际使用的内部格点需要网络输出。
        with mx.stream(stream):
            terrain, interior = both(mx.array(land_input), mx.array(hydro_input[_HYDRO_ROWS]))
            mx.eval(terrain, interior)
            water = np.zeros((len(hydro_input), interior.shape[-1]), dtype=np.float32)
            water[_HYDRO_ROWS] = np.asarray(interior)
            return np.asarray(terrain), water

    return predict
