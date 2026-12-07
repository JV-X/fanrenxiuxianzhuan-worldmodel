/* 环境模型输入和投影的原生批处理。训练推理仍使用同一套模型权重。 */

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>

enum { AIR = 16, SURFACE = 32, LAYERS = 4, CELLS = AIR * AIR, INPUTS = 18, OUTPUTS = 9 };
enum { TERRAIN_INPUTS = 23, UPSTREAM_SAMPLES = 8, TERRAIN_OBSERVATIONS = 11 };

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

static int8_t classify(const float *tree, const float *row) {
    const float *rules = tree;
    for (;;) {
        const int field = (int)rules[0];
        if (field < 0)
            return (int8_t)rules[4];
        const int branch = row[field] <= rules[1] ? 2 : 3;
        const int next = (int)rules[branch];
        rules = tree + (size_t)next * 5;
    }
}

void stage_a_classify_terrain(size_t count, size_t inputs, const float *values,
                              const float *flow, const float *drift,
                              int8_t *flow_class, int8_t *drift_class) {
    for (size_t index = 0; index < count; index++, values += inputs) {
        flow_class[index] = classify(flow, values);
        drift_class[index] = classify(drift, values);
    }
}

void stage_a_terrain_features(const double *points, const double *heights, const bool *present,
                  const int32_t *indices, const double *fractions, const double *distances,
                              double ground_level, bool relief,
                              const double *blockers, int count, double ux, double uz, float *features) {
    /* 每列先插值周围地形，四个空气层共享这些几何观测。 */
    for (int cell = 0; cell < CELLS; cell++) {
        double ground = points[(CELLS + cell) * 3 + 1] - ground_level;
        double neighborhood[TERRAIN_OBSERVATIONS];
        double slope = 0.;
        if (relief) {
            for (int sample = 0; sample < TERRAIN_OBSERVATIONS; sample++) {
                int at = sample * CELLS + cell;
                const int32_t *offset = indices + at * 5;
                double elevation = ground;
                if (present[offset[4]]) {
                    double fx = fractions[at * 2], fz = fractions[at * 2 + 1];
                    double north = (1. - fx) * heights[offset[0]] + fx * heights[offset[1]];
                    double south = (1. - fx) * heights[offset[2]] + fx * heights[offset[3]];
                    elevation = (1. - fz) * north + fz * south;
                }
                neighborhood[sample] = elevation;
                if (sample < UPSTREAM_SAMPLES)
                    slope = fmax(slope, fmax(0., elevation - ground) / distances[sample]);
            }
        }
        for (int layer = 0; layer < LAYERS; layer++) {
            int index = layer * CELLS + cell;
            const double *point = points + 3 * index;
            double x = point[0], y = point[1], z = point[2];
            float *out = features + index * TERRAIN_INPUTS;
            out[0] = (float)layer;
            for (int sample = 0; sample < TERRAIN_OBSERVATIONS; sample++)
                out[1 + sample] = (float)(relief ? neighborhood[sample] - y : ground - y);
            out[12] = (float)slope;
            for (int f = 13; f < 17; f++) out[f] = -100.f;
            out[17] = out[18] = out[21] = out[22] = 200.f;
            out[19] = out[20] = 0.f;
            for (int b = 0; b < count; b++) {
                const double *box = blockers + b * 6;
                double cx = box[0], cy = box[1], cz = box[2], hx = box[3], hy = box[4], hz = box[5];
                double parallel = (x - cx) * ux + (z - cz) * uz;
                double lateral = -(x - cx) * uz + (z - cz) * ux;
                double length = hx * fabs(ux) + hz * fabs(uz), width = hx * fabs(uz) + hz * fabs(ux);
                double extent = fmin(hy - fabs(y - cy), width - fabs(lateral));
                double normalizer = fmax(1., hy);
                double front = fmin(extent, -parallel - length);
                out[13] = (float)fmax(out[13], fmin(extent, parallel - length));
                out[14] = (float)fmax(out[14], (parallel - length) / normalizer);
                out[15] = (float)fmax(out[15], lateral < 0. ? front : -100.);
                out[16] = (float)fmax(out[16], lateral >= 0. ? front : -100.);
                bool beside = hy >= fabs(y - cy) && length >= fabs(parallel);
                if (beside) {
                    double ratio = length / fmax(width, 1e-6);
                    double distance[2] = {lateral - width, -lateral - width};
                    for (int side = 0; side < 2; side++) {
                        double d = distance[side];
                        if (d <= 0.)
                            continue;
                        if (d < out[17 + side]) {
                            out[17 + side] = (float)d;
                            out[19 + side] = (float)ratio;
                        }
                        out[21 + side] = (float)fmin(out[21 + side], d / fmax(ratio, 1e-6));
                    }
                }
            }
        }
    }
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
