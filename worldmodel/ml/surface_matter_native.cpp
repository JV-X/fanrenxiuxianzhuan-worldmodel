#include <algorithm>
#include <cmath>
#include <cstddef>

namespace {

struct Curve {
    const double* inputs;
    const double* outputs;
    std::size_t count;
};

template <bool fused>
double interpolate(const Curve& curve, double value, std::size_t& cached) {
    const auto* x = curve.inputs;
    const auto* y = curve.outputs;
    if (std::isnan(value)) return value;
    if (value <= x[0]) return y[0];
    if (value >= x[curve.count - 1]) return y[curve.count - 1];
    if (!(value >= x[cached] && value < x[cached + 1])) {
        cached = std::upper_bound(x, x + curve.count, value) - x - 1;
    }
    if (value == x[cached]) return y[cached];
    const double slope = (y[cached + 1] - y[cached]) / (x[cached + 1] - x[cached]);
    if constexpr (fused) {
        return std::fma(slope, value - x[cached], y[cached]);
    }
    return slope * (value - x[cached]) + y[cached];
}

constexpr std::size_t loss_curve = 2;
constexpr std::size_t freeze_curve = 3;
constexpr std::size_t thaw_curve = 4;
constexpr std::size_t soil_dry_curve = 5;
constexpr std::size_t rain_curve = 6;
constexpr std::size_t puddle_curve = 7;
constexpr std::size_t water_curve = 8;

template <bool fused>
bool evolve(
    const Curve* curves, double still_speed, double min_depth,
    int surface_size, int air_size, const double* temperature, const double* rain,
    const double* roof, double* water, const double* base, double* ice,
    double* flow, double* soil, double* water_temp) {
    const int scale = surface_size / air_size;
    const int count = surface_size * surface_size;
    bool has_water = false;
    bool steady = true;
    bool wet_exists = false;
    for (int i = 0; i < count; ++i) {
        has_water |= water[i] != 0. || base[i] != 0.;
        wet_exists |= water[i] > min_depth;
        steady &= ice[i] == 0. && water[i] == base[i] && !(water[i] > 0. && water[i] <= min_depth);
    }
    steady &= wet_exists;
    for (int i = 0; steady && i < air_size * air_size; ++i) {
        steady &= temperature[i] >= 0.;
    }
    // NumPy 和本机数学库的 hypot 可能相差几个最低位。冰速恰好压线时保留 NumPy 判定。
    const bool general = has_water && !steady;
    if (general && still_speed > 0.) {
        const double speed_gap = 4. * (std::nextafter(still_speed, INFINITY) - still_speed);
        for (int row = 0; row < surface_size; ++row) {
            for (int column = 0; column < surface_size; ++column) {
                const int air = (row / scale) * air_size + column / scale;
                const int cell = row * surface_size + column;
                if (temperature[air] < 0. && water[cell] > min_depth) {
                    const double speed = std::hypot(flow[cell * 2], flow[cell * 2 + 1]);
                    if (std::abs(speed - still_speed) <= speed_gap) return false;
                }
            }
        }
    }
    std::size_t cached[9] = {};
    const double dry_puddle = interpolate<fused>(curves[puddle_curve], 0., cached[puddle_curve]);
    for (int row = 0; row < air_size; ++row) {
        for (int column = 0; column < air_size; ++column) {
            const int air = row * air_size + column;
            const double temp = temperature[air];
            const double exposure = roof[air] >= 1. ? 0. : rain[air];
            const double soaked = exposure * interpolate<fused>(curves[rain_curve], exposure, cached[rain_curve]);
            const double drying = interpolate<fused>(curves[soil_dry_curve], temp, cached[soil_dry_curve]);
            const double evaporation = general ? std::max(interpolate<fused>(curves[loss_curve], temp, cached[loss_curve]), 0.) : 0.;
            const double freeze = general && temp < 0. ? interpolate<fused>(curves[freeze_curve], temp, cached[freeze_curve]) : 0.;
            const double thaw = general && temp != 0. ? interpolate<fused>(curves[thaw_curve], temp, cached[thaw_curve]) : 0.;
            for (int dy = 0; dy < scale; ++dy) {
                const int block = (row * scale + dy) * surface_size + column * scale;
                for (int dx = 0; dx < scale; ++dx) {
                    const int cell = block + dx;
                    const double original = water[cell];
                    double updated = original;
                    const bool active = original > min_depth || soil[cell] > 0. || exposure > 0.;
                    if (general && active) {
                        updated = std::max(original - evaporation, base[cell]);
                        if (updated < min_depth) updated = 0.;
                        water[cell] = updated;
                        double ice_change = 0.;
                        if (temp < 0.) {
                            const bool freezes = original > min_depth &&
                                std::hypot(flow[cell * 2], flow[cell * 2 + 1]) < still_speed;
                            ice_change = std::max((freezes ? freeze : 0.) + thaw, 0.);
                        } else if (temp > 0.) {
                            ice_change = std::min(thaw, 0.);
                        }
                        ice[cell] = std::clamp(ice[cell] + ice_change, 0., updated);
                    }
                    const bool wet = updated > min_depth;
                    if (active) {
                        const bool was_wet = exposure > 0. || original > min_depth;
                        const bool is_wet = exposure > 0. || wet;
                        const double puddle = has_water && original != 0.
                            ? interpolate<fused>(curves[puddle_curve], original, cached[puddle_curve]) : dry_puddle;
                        const double organic = was_wet ? (1. - soil[cell]) * (soaked + puddle) : drying;
                        const double soil_change = is_wet ? std::max(organic, 0.) : std::min(organic, 0.);
                        soil[cell] = std::clamp(soil[cell] + soil_change, 0., 1.);
                        if (wet && original > min_depth) {
                            const double gap = temp - water_temp[cell];
                            const double heat = interpolate<fused>(curves[water_curve], gap, cached[water_curve]);
                            water_temp[cell] += std::clamp(heat, std::min(gap, 0.), std::max(gap, 0.));
                        }
                    }
                    if (!wet) {
                        ice[cell] = 0.;
                        flow[cell * 2] = flow[cell * 2 + 1] = 0.;
                    }
                }
            }
        }
    }
    return true;
}

}  // namespace

extern "C" bool s2_evolve_surface(
    const Curve* curves, bool fused, double still_speed, double min_depth,
    int surface_size, int air_size, const double* temperature, const double* rain,
    const double* roof, double* water, const double* base, double* ice,
    double* flow, double* soil, double* water_temp) {
    const auto kernel = fused ? evolve<true> : evolve<false>;
    return kernel(curves, still_speed, min_depth, surface_size, air_size, temperature, rain,
                  roof, water, base, ice, flow, soil, water_temp);
}
