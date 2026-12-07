/* 环境模型输入和投影的原生批处理。训练推理仍使用同一套模型权重。 */

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

enum { AIR = 16, SURFACE = 32, LAYERS = 4, CELLS = AIR * AIR, INPUTS = 18, OUTPUTS = 9 };

typedef struct {
    const double *data;
    double scalar;
    int width;
    int depth;
} AirField;

typedef struct {
    AirField rain, storm, cover, flow, drift;
    const double *points;
    const double *regional;
    const double *water;
    const double *phase;
    int regional_step;
    double base_temp;
    double base_humidity;
    double *temp, *light, *humidity, *fog, *roof, *wind, *rain_output, *storm_output;
} Chunk;

size_t stage_a_v1_chunk_size(void) {
    return sizeof(Chunk);
}

void stage_a_v1_regional_features(size_t count, const float *rows, float *output) {
    for (size_t layer = 0; layer < count; layer++) {
        const float *first = rows + layer * CELLS * INPUTS;
        float mean[INPUTS], low[INPUTS], high[INPUTS];
        for (int field = 0; field < INPUTS; field++) {
            mean[field] = 0.f;
            low[field] = high[field] = first[field];
        }
        for (int cell = 0; cell < CELLS; cell++) {
            const float *input = first + cell * INPUTS;
            for (int field = 0; field < INPUTS; field++) {
                mean[field] += input[field];
                low[field] = fminf(low[field], input[field]);
                high[field] = fmaxf(high[field], input[field]);
            }
        }
        for (int field = 0; field < INPUTS; field++) {
            output[field] = mean[field] / CELLS;
            output[INPUTS + field] = high[field] - low[field];
        }
        output += 2 * INPUTS;
    }
}

static inline double field_at(AirField field, int layer, int row, int col) {
    if (field.data == NULL)
        return field.scalar;
    return field.data[(field.depth ? layer : 0) * field.width * field.width
                      + (field.width > 1 ? row * AIR + col : 0)];
}

static inline double clip(double value, double lower, double upper) {
    return fmin(fmax(value, lower), upper);
}

void stage_a_collect(const Chunk *chunks, int count, double sun, double warmth, double gust_time, float *rows) {
    for (int index = 0; index < count; index++) {
        const Chunk *chunk = chunks + index;
        double water[CELLS];
        for (int row = 0; row < AIR; row++) {
            for (int col = 0; col < AIR; col++) {
                int cell = (row * SURFACE + col) * 2;
                const double *water_at = chunk->water + cell;
                water[row * AIR + col] = fmax(fmax(water_at[0], water_at[1]),
                                              fmax(water_at[SURFACE], water_at[SURFACE + 1]));
            }
        }
        for (int row = 0; row < AIR; row++) {
            for (int col = 0; col < AIR; col++) {
                int column = row * AIR + col;
                double depth = water[column];
                double nearby = fmax(depth, row > 0 ? water[column - AIR] : 0.);
                nearby = fmax(nearby, row + 1 < AIR ? water[column + AIR] : 0.);
                nearby = fmax(nearby, col > 0 ? water[column - 1] : 0.);
                nearby = fmax(nearby, col + 1 < AIR ? water[column + 1] : 0.);
                const double *regional = chunk->regional + column * chunk->regional_step;
                double gust = sin(chunk->phase[column] + gust_time);
                double planar = hypot(regional[0], regional[2]);
                for (int layer = 0; layer < LAYERS; layer++) {
                    int cell = layer * CELLS + column;
                    float *output = rows + ((index * LAYERS * CELLS + cell) * INPUTS);
                    output[0] = (float)chunk->base_temp;
                    output[1] = (float)chunk->base_humidity;
                    output[2] = (float)warmth;
                    output[3] = (float)sun;
                    output[4] = (float)chunk->points[cell * 3 + 1];
                    output[5] = (float)layer;
                    output[6] = (float)field_at(chunk->rain, layer, row, col);
                    output[7] = (float)field_at(chunk->storm, layer, row, col);
                    output[8] = (float)field_at(chunk->cover, layer, row, col);
                    output[9] = (float)depth;
                    output[10] = (float)nearby;
                    output[11] = (float)chunk->humidity[cell];
                    output[12] = (float)chunk->fog[cell];
                    output[13] = (float)planar;
                    output[14] = (float)regional[1];
                    output[15] = (float)field_at(chunk->flow, layer, row, col);
                    output[16] = (float)field_at(chunk->drift, layer, row, col);
                    output[17] = (float)gust;
                }
            }
        }
    }
}

bool stage_a_publish(const Chunk *chunks, int count, const float *rows, double wind_limit) {
    bool drift_fog = false;
    double wind_limit_squared = wind_limit * wind_limit;
    for (int index = 0; index < count; index++) {
        const Chunk *chunk = chunks + index;
        bool active_fog = false;
        double max_wind_squared = 0.;
        for (int row = 0; row < AIR; row++) {
            for (int col = 0; col < AIR; col++) {
                int column = row * AIR + col;
                const double *regional = chunk->regional + column * chunk->regional_step;
                double planar = hypot(regional[0], regional[2]);
                double normal = planar > 0. ? 1. / planar : 0.;
                double vx = regional[0] * normal;
                double vz = regional[2] * normal;
                for (int layer = 0; layer < LAYERS; layer++) {
                    int cell = layer * CELLS + column;
                    const float *output = rows + ((index * LAYERS * CELLS + cell) * OUTPUTS);
                    double roof = field_at(chunk->cover, layer, row, col);
                    chunk->roof[cell] = roof;
                    chunk->temp[cell] = clip(output[0], -100., 100.);
                    chunk->rain_output[cell] = roof >= 1. ? 0. : clip(output[1], 0., field_at(chunk->rain, layer, row, col));
                    chunk->storm_output[cell] = clip(output[2], 0., field_at(chunk->storm, layer, row, col));
                    chunk->light[cell] = output[3] <= .05f ? .05 : fmin(output[3], 1.);
                    double humidity = clip(chunk->humidity[cell] + output[4], 0., 1.);
                    chunk->humidity[cell] = humidity;
                    double fog_delta = humidity > .75 ? output[5] : fmin(output[5], 0.);
                    double fog = clip(chunk->fog[cell] + fog_delta, 0., 1.);
                    chunk->fog[cell] = fog < 1e-8 ? 0. : fog;
                    active_fog |= fog >= 1e-8;
                    double x = vx * output[6] - vz * output[7];
                    double y = (planar > 0. || regional[1] != 0.) ? output[8] : 0.;
                    double z = vz * output[6] + vx * output[7];
                    double square = x*x + y*y + z*z;
                    max_wind_squared = fmax(max_wind_squared, square);
                    if (square > wind_limit_squared) {
                        double factor = wind_limit / sqrt(square);
                        x *= factor;
                        y *= factor;
                        z *= factor;
                    }
                    double *wind = chunk->wind + cell * 3;
                    wind[0] = x;
                    wind[1] = y;
                    wind[2] = z;
                }
            }
        }
        drift_fog |= active_fog && max_wind_squared > .25;
    }
    return drift_fog;
}
