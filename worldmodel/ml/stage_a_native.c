/* 环境模型输入和投影的原生批处理。训练推理仍使用同一套模型权重。 */

#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stddef.h>
#ifdef __APPLE__
#include <dispatch/dispatch.h>
#endif
#if defined(__aarch64__) || defined(__ARM_NEON)
#include <arm_neon.h>
#define STAGE_A_NEON 1
#else
#define STAGE_A_NEON 0
#endif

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

typedef struct {
    const float *mean;
    const float *scale;
    const float *router;
    const float *router_bias;
    const float *encode;
    const float *encode_bias;
    const float *hidden;
    const float *hidden_bias;
    const float *decode;
    const float *decode_bias;
    const float *output_scale;
    const float *rain_weights;
    const float *storm_weights;
    const float *light_weights;
    const float *light_floor;
    const float *dry_temp;
    const float *wet_temp;
    const float *knots;
    int width;
    int experts;
    int outputs;
} StageAWeights;

size_t stage_a_v1_weights_size(void) {
    return sizeof(StageAWeights);
}

#if STAGE_A_NEON
/* 6x float32x4_t 快速精确 expf（最大相对误差 < 1e-6），用于 W=24 SiLU 向量化。 */
static inline float32x4_t neon_expf4(float32x4_t x) {
    x = vmaxq_f32(vminq_f32(x, vdupq_n_f32(88.3762626647949f)), vdupq_n_f32(-88.3762626647949f));
    float32x4_t k = vrndnq_f32(vmulq_f32(x, vdupq_n_f32(1.4426950408889634f)));
    float32x4_t r = vfmsq_f32(x, k, vdupq_n_f32(0.6931471805599453f));
    float32x4_t p = vdupq_n_f32(1.38888889e-3f);
    p = vfmaq_f32(vdupq_n_f32(8.33333333e-3f), p, r);
    p = vfmaq_f32(vdupq_n_f32(4.16666667e-2f), p, r);
    p = vfmaq_f32(vdupq_n_f32(1.66666667e-1f), p, r);
    p = vfmaq_f32(vdupq_n_f32(5.00000000e-1f), p, r);
    p = vfmaq_f32(vdupq_n_f32(1.0f), p, r);
    p = vfmaq_f32(vdupq_n_f32(1.0f), p, r);
    int32x4_t ki = vaddq_s32(vcvtq_s32_f32(k), vdupq_n_s32(127));
    float32x4_t pow2 = vreinterpretq_f32_s32(vshlq_n_s32(ki, 23));
    return vmulq_f32(p, pow2);
}

static inline float32x4_t neon_silu4(float32x4_t x) {
    float32x4_t denom = vaddq_f32(vdupq_n_f32(1.0f), neon_expf4(vnegq_f32(x)));
    return vdivq_f32(x, denom);
}

static inline void eval_expert_w16_o5_neon(const float *input, int expert, float weight,
                                           const StageAWeights *w, float *final_values) {
    const float *eb = w->encode_bias + expert * 16;
    const float *hb = w->hidden_bias + expert * 16;
    float32x4_t f0 = vld1q_f32(eb + 0), f1 = vld1q_f32(eb + 4);
    float32x4_t f2 = vld1q_f32(eb + 8), f3 = vld1q_f32(eb + 12);
    const float *ew = w->encode + expert * (INPUTS * 16);
    for (int f = 0; f < INPUTS; f++, ew += 16) {
        float v = input[f];
        f0 = vfmaq_n_f32(f0, vld1q_f32(ew + 0), v);
        f1 = vfmaq_n_f32(f1, vld1q_f32(ew + 4), v);
        f2 = vfmaq_n_f32(f2, vld1q_f32(ew + 8), v);
        f3 = vfmaq_n_f32(f3, vld1q_f32(ew + 12), v);
    }
    float act[16];
    vst1q_f32(act + 0, neon_silu4(f0));
    vst1q_f32(act + 4, neon_silu4(f1));
    vst1q_f32(act + 8, neon_silu4(f2));
    vst1q_f32(act + 12, neon_silu4(f3));

    float32x4_t n0 = vld1q_f32(hb + 0), n1 = vld1q_f32(hb + 4);
    float32x4_t n2 = vld1q_f32(hb + 8), n3 = vld1q_f32(hb + 12);
    const float *hw = w->hidden + expert * (16 * 16);
    for (int f = 0; f < 16; f++, hw += 16) {
        float v = act[f];
        n0 = vfmaq_n_f32(n0, vld1q_f32(hw + 0), v);
        n1 = vfmaq_n_f32(n1, vld1q_f32(hw + 4), v);
        n2 = vfmaq_n_f32(n2, vld1q_f32(hw + 8), v);
        n3 = vfmaq_n_f32(n3, vld1q_f32(hw + 12), v);
    }
    vst1q_f32(act + 0, neon_silu4(n0));
    vst1q_f32(act + 4, neon_silu4(n1));
    vst1q_f32(act + 8, neon_silu4(n2));
    vst1q_f32(act + 12, neon_silu4(n3));

    const float *db = w->decode_bias + expert * 5;
    float32x4_t o03 = vld1q_f32(db);
    float o4 = db[4];
    const float *dw = w->decode + expert * (16 * 5);
    for (int h = 0; h < 16; h++, dw += 5) {
        float v = act[h];
        o03 = vfmaq_n_f32(o03, vld1q_f32(dw), v);
        o4 += v * dw[4];
    }
    float out[4];
    vst1q_f32(out, o03);
    final_values[0] += weight * out[0];
    final_values[1] += weight * out[1];
    final_values[2] += weight * out[2];
    final_values[3] += weight * out[3];
    final_values[4] += weight * o4;
}
#endif

static bool eval_chunk_fused(const Chunk *chunk, const StageAWeights *w,
                             double sun, double warmth, double gust_time, double wind_limit_squared) {
    const int W = w->width;
    const int E = w->experts;
    const int O = w->outputs;
    double water[CELLS];
    for (int row = 0; row < AIR; row++) {
        for (int col = 0; col < AIR; col++) {
            int cell = (row * SURFACE + col) * 2;
            const double *water_at = chunk->water + cell;
            water[row * AIR + col] = fmax(fmax(water_at[0], water_at[1]),
                                          fmax(water_at[SURFACE], water_at[SURFACE + 1]));
        }
    }
    bool active_fog = false;
    double max_wind_squared = 0.;
    float first[128], next[128];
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
            double normal = planar > 0. ? 1. / planar : 0.;
            double vx = regional[0] * normal;
            double vz = regional[2] * normal;
            for (int layer = 0; layer < LAYERS; layer++) {
                int cell = layer * CELLS + column;
                double rain_in = field_at(chunk->rain, layer, row, col);
                double storm_in = field_at(chunk->storm, layer, row, col);
                double cover = field_at(chunk->cover, layer, row, col);
                double flow = field_at(chunk->flow, layer, row, col);
                double drift = field_at(chunk->drift, layer, row, col);
                float raw[INPUTS] = {
                    (float)chunk->base_temp, (float)chunk->base_humidity,
                    (float)warmth, (float)sun,
                    (float)chunk->points[cell * 3 + 1], (float)layer,
                    (float)rain_in, (float)storm_in, (float)cover,
                    (float)depth, (float)nearby,
                    (float)chunk->humidity[cell], (float)chunk->fog[cell],
                    (float)planar, (float)regional[1],
                    (float)flow, (float)drift, (float)gust,
                };
                float input[INPUTS];
                for (int f = 0; f < INPUTS; f++)
                    input[f] = (raw[f] - w->mean[f]) / w->scale[f];

                int best = 0, second = 1;
                float first_score = -INFINITY, second_score = -INFINITY;
                for (int e = 0; e < E; e++) {
                    float score = w->router_bias[e];
                    const float *rrow = w->router + e * INPUTS;
                    for (int f = 0; f < INPUTS; f++) score += input[f] * rrow[f];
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
                float gate = 1.0f / (1.0f + expf(second_score - first_score));
                float final_values[6] = {0.f, 0.f, 0.f, 0.f, 0.f, 0.f};
#if STAGE_A_NEON
                if (W == 16 && O == 5) {
                    eval_expert_w16_o5_neon(input, best, gate, w, final_values);
                    eval_expert_w16_o5_neon(input, second, 1.0f - gate, w, final_values);
                } else
#endif
                for (int pick = 0; pick < 2; pick++) {
                    int expert = pick == 0 ? best : second;
                    float weight = pick == 0 ? gate : 1.0f - gate;
                    const float *eb = w->encode_bias + expert * W;
                    const float *hb = w->hidden_bias + expert * W;
                    for (int h = 0; h < W; h++) {
                        first[h] = eb[h];
                        next[h] = hb[h];
                    }
                    const float *ew = w->encode + expert * INPUTS * W;
                    for (int f = 0; f < INPUTS; f++) {
                        float in_f = input[f];
                        const float *erow = ew + f * W;
                        for (int h = 0; h < W; h++) first[h] += in_f * erow[h];
                    }
                    const float *hw = w->hidden + expert * W * W;
                    for (int f = 0; f < W; f++) {
                        float val = first[f] / (1.0f + expf(-first[f]));
                        const float *hrow = hw + f * W;
                        for (int h = 0; h < W; h++) next[h] += val * hrow[h];
                    }
                    float values[6];
                    const float *db = w->decode_bias + expert * O;
                    for (int o = 0; o < O; o++) values[o] = db[o];
                    const float *dw = w->decode + expert * W * O;
                    for (int h = 0; h < W; h++) {
                        float val = next[h] / (1.0f + expf(-next[h]));
                        const float *drow = dw + h * O;
                        for (int o = 0; o < O; o++) values[o] += val * drow[o];
                    }
                    for (int o = 0; o < O; o++) final_values[o] += weight * values[o];
                }
                for (int o = 0; o < O; o++) final_values[o] *= w->output_scale[o];

                double h_scaled = (double)raw[4] / 100.0;
                double base_t = (double)raw[0], warm_t = (double)raw[2], cov_t = (double)raw[8];
                double air_temp = (double)w->dry_temp[0] + base_t * (double)w->dry_temp[1]
                                + warm_t * (double)w->dry_temp[2] + h_scaled * (double)w->dry_temp[3]
                                + cov_t * ((double)w->dry_temp[4] + base_t * (double)w->dry_temp[5]
                                           + warm_t * (double)w->dry_temp[6] + h_scaled * (double)w->dry_temp[7]);
                if (raw[10] > 0.f) {
                    int offset = layer * 42;
                    double d_t = (double)raw[9], n_t = (double)raw[10];
                    double land[14] = {d_t, n_t, d_t > 0. ? 1. : 0., 1.};
                    for (int k = 0; k < 5; k++) {
                        double kn = (double)w->knots[k];
                        land[4 + k] = d_t > kn ? d_t - kn : 0.;
                        land[9 + k] = n_t > kn ? n_t - kn : 0.;
                    }
                    double adj = 0.;
                    const float *wt = w->wet_temp + offset;
                    for (int k = 0; k < 14; k++)
                        adj += land[k] * ((double)wt[k] + (double)wt[14 + k] * air_temp + (double)wt[28 + k] * cov_t);
                    air_temp += adj;
                }

                float r_f = raw[6], s_f = raw[7], c_f = raw[8], u_f = raw[3];
                float out_rain = w->rain_weights[0] + w->rain_weights[1] * r_f
                               + w->rain_weights[2] * c_f + w->rain_weights[3] * r_f * c_f;
                float out_storm = w->storm_weights[0] + w->storm_weights[1] * s_f
                                + w->storm_weights[2] * r_f + w->storm_weights[3] * c_f;
                float out_light = w->light_weights[0] + w->light_weights[1] * u_f
                                + w->light_weights[2] * c_f + w->light_weights[3] * r_f
                                + w->light_weights[4] * s_f + w->light_weights[5] * u_f * c_f
                                + w->light_weights[6] * u_f * r_f + w->light_weights[7] * u_f * s_f
                                + w->light_weights[8] * u_f * c_f * r_f + w->light_weights[9] * u_f * c_f * s_f;
                if (out_light < w->light_floor[0]) out_light = w->light_floor[0];

                chunk->roof[cell] = cover;
                chunk->temp[cell] = clip(air_temp, -100., 100.);
                chunk->rain_output[cell] = cover >= 1. ? 0. : clip((double)out_rain, 0., rain_in);
                chunk->storm_output[cell] = clip((double)out_storm, 0., storm_in);
                chunk->light[cell] = out_light <= .05f ? .05 : fmin((double)out_light, 1.);
                double humidity = clip(chunk->humidity[cell] + (double)final_values[0], 0., 1.);
                chunk->humidity[cell] = humidity;
                double fog_delta = humidity > .75 ? (double)final_values[1] : fmin((double)final_values[1], 0.);
                double fog = clip(chunk->fog[cell] + fog_delta, 0., 1.);
                chunk->fog[cell] = fog < 1e-8 ? 0. : fog;
                active_fog |= fog >= 1e-8;
                double wx = vx * (double)final_values[2] - vz * (double)final_values[3];
                double wy = (planar > 0. || regional[1] != 0.) ? (double)final_values[4] : 0.;
                double wz = vz * (double)final_values[2] + vx * (double)final_values[3];
                double square = wx * wx + wy * wy + wz * wz;
                max_wind_squared = fmax(max_wind_squared, square);
                if (square > wind_limit_squared) {
                    double factor = sqrt(wind_limit_squared / square);
                    wx *= factor;
                    wy *= factor;
                    wz *= factor;
                }
                double *wind = chunk->wind + cell * 3;
                wind[0] = wx;
                wind[1] = wy;
                wind[2] = wz;
            }
        }
    }
    return active_fog && max_wind_squared > .25;
}

bool stage_a_eval_fused(const Chunk *chunks, int count, const StageAWeights *weights,
                        double sun, double warmth, double gust_time, double wind_limit) {
    if (count <= 0 || weights->width > 128 || weights->outputs != 5)
        return false;
    double wind_limit_squared = wind_limit * wind_limit;
    if (count == 1)
        return eval_chunk_fused(chunks, weights, sun, warmth, gust_time, wind_limit_squared);
    bool flags[64];
    bool *results = count <= 64 ? flags : NULL;
#ifdef __APPLE__
    if (results != NULL) {
        dispatch_apply((size_t)count, dispatch_get_global_queue(QOS_CLASS_USER_INTERACTIVE, 0), ^(size_t index) {
            results[index] = eval_chunk_fused(chunks + index, weights, sun, warmth, gust_time, wind_limit_squared);
        });
        bool drift_fog = false;
        for (int i = 0; i < count; i++) drift_fog |= results[i];
        return drift_fog;
    }
#endif
    bool drift_fog = false;
    for (int i = 0; i < count; i++)
        drift_fog |= eval_chunk_fused(chunks + i, weights, sun, warmth, gust_time, wind_limit_squared);
    return drift_fog;
}
