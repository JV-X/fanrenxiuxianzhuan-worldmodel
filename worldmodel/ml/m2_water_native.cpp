#include <algorithm>
#include <cmath>
#include <cstdint>

// 数组使用和阶段 C 参考结算相同的双精度格网。接缝入账由调用方统一完成。

extern "C" bool m2_water_v1_evolve(int surface, int air, double dt, double min_depth,
                                 const double* temperature, const double* rain, const double* roof,
                                 const double* base, double* water, double* flow, double* ice,
                                 double* water_temp, double* soil) {
    const int scale = surface / air;
    const int cells = surface * surface;
    auto ambient = [=](int i) { return (i / surface) / scale * air + (i % surface) / scale; };
    bool has_water = false;
    constexpr double freeze_speed = .6;
    // 极接近结冰流速时，由 NumPy 使用其自身的 hypot 判定。
    const double roundoff = 8. * (std::nextafter(freeze_speed, INFINITY) - freeze_speed);
    for (int i = 0; i < cells; ++i) {
        has_water |= water[i] != 0. || base[i] != 0.;
        const double depth = std::max(water[i] - (water[i] > base[i] ? dt * .0004 : 0.), base[i]);
        if (temperature[ambient(i)] < 0. && depth > min_depth &&
            std::abs(std::hypot(flow[2 * i], flow[2 * i + 1]) - freeze_speed) <= roundoff) return false;
    }
    for (int i = 0; i < cells; ++i) {
        const int at = ambient(i);
        const double temp = temperature[at];
        const double warm = std::max(temp, 0.);
        const double exposed_rain = roof[at] >= 1. ? 0. : rain[at];
        double wetting = exposed_rain * .04;
        bool wet = exposed_rain > 0.;
        if (has_water) {
            const double loss = dt * (.0004 + .000035 * warm);
            water[i] = std::max(water[i] - (water[i] > base[i] ? loss : 0.), base[i]);
            if (water[i] < min_depth) water[i] = 0.;
            const bool mobile = water[i] > min_depth;
            const double freezing = mobile && temp < 0. && std::hypot(flow[2 * i], flow[2 * i + 1]) < freeze_speed
                                    ? -.0015 * temp : 0.;
            const double thawing = .003 * warm;
            ice[i] = std::clamp(ice[i] + dt * (freezing - thawing), 0., water[i]);
            if (!mobile) {
                flow[2 * i] = 0.;
                flow[2 * i + 1] = 0.;
            }
            water_temp[i] += (dt * .03) * (temp - water_temp[i]) * double(mobile);
            wetting += std::min(water[i], .5) * .8;
            wet |= mobile;
        } else {
            ice[i] = 0.;
            flow[2 * i] = 0.;
            flow[2 * i + 1] = 0.;
        }
        const double drying = wet ? 0. : .007 + .0003 * warm;
        soil[i] = std::clamp(soil[i] + dt * (wetting * (1. - soil[i]) - drying), 0., 1.);
    }
    return true;
}

extern "C" void m2_water_v1_route(int size, double dt, double width, double min_depth,
                               const double* ground, const double* water, const double* base, const double* ice,
                               const double* edges, double* flow, double* amount, std::int8_t* direction) {
    const double offer = 3. * dt;
    const double speed_scale = width / dt;
    const int offsets[] = {-1, 1, -size, size};
    for (int row = 0; row < size; ++row) {
        for (int col = 0; col < size; ++col) {
            const int i = row * size + col;
            double best = 0.;
            int selected = -1;
            const double active = std::max(water[i] - base[i], 0.);
            if (active > min_depth && ice[i] <= .012) {
                const bool edge[] = {col == 0, col == size - 1, row == 0, row == size - 1};
                const int offsets_on_edge[] = {row, row, col, col};
                const double from = ground[i] + water[i];
                const double curb = ground[i] + 1e-6;
                for (int d = 0; d < 4; ++d) {
                    const int peer = i + offsets[d];
                    const int point = d * (2 * size) + offsets_on_edge[d];
                    const double neighbor_ground = edge[d] ? edges[point] : ground[peer];
                    const double neighbor_water = edge[d] ? edges[point + size] : water[peer];
                    const double drop = from - (neighbor_ground + neighbor_water);
                    if (drop > best && neighbor_ground <= curb) {
                        selected = d;
                        best = drop;
                    }
                }
            }
            amount[i] = std::min(active, best) * offer;
            if (base[i] <= min_depth) {
                flow[2 * i] *= .75;
                flow[2 * i + 1] *= .75;
            }
            direction[i] = std::int8_t(selected);
            if (selected < 0) continue;
            const double speed = water[i] > min_depth ? (amount[i] / water[i]) * speed_scale : 0.;
            const double dx = selected == 0 ? -.25 : selected == 1 ? .25 : 0.;
            const double dz = selected == 2 ? -.25 : selected == 3 ? .25 : 0.;
            flow[2 * i] += dx * speed;
            flow[2 * i + 1] += dz * speed;
        }
    }
}
