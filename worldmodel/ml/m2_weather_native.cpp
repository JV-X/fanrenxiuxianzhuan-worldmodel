#include <algorithm>
#include <array>
#include <cmath>
#include <cstddef>

extern "C" int m2_weather_v1_near_water(const double* depth, double* water) {
    constexpr std::size_t air = 16;
    constexpr std::size_t surface = air * 2;
    constexpr std::size_t count = air * air;
    constexpr double layer_gain[] = {.3, 1., .08, 0.};
    std::array<double, count> cells;
    bool wet = false;
    for (std::size_t z = 0; z < air; ++z) {
        for (std::size_t x = 0; x < air; ++x) {
            const auto i = (2 * z) * surface + 2 * x;
            const double a = depth[i], b = depth[i + 1];
            const double c = depth[i + surface], d = depth[i + surface + 1];
            if (a < 0. || b < 0. || c < 0. || d < 0. ||
                !std::isfinite(a) || !std::isfinite(b) || !std::isfinite(c) || !std::isfinite(d)) return -1;
            const double peak = std::max({a, b, c, d});
            cells[z * air + x] = peak;
            wet |= peak > 0.;
        }
    }
    if (!wet) return 0;
    for (std::size_t z = 0; z < air; ++z) {
        for (std::size_t x = 0; x < air; ++x) {
            const auto i = z * air + x;
            const double bank = std::max({z > 0 ? cells[i - air] : 0.,
                                          z + 1 < air ? cells[i + air] : 0.,
                                          x > 0 ? cells[i - 1] : 0.,
                                          x + 1 < air ? cells[i + 1] : 0.});
            const double influence = std::min(1., std::max(cells[i], .55 * bank) * 5.);
            for (std::size_t layer = 0; layer < std::size(layer_gain); ++layer) {
                water[layer * count + i] = layer_gain[layer] * influence;
            }
        }
    }
    return 1;
}

extern "C" void m2_weather_v1_smoke_flux(
    std::size_t layers, std::size_t cells, double dt, double horizontal_step, double diffusion,
    const double* density, const double* wind, const double* roof,
    const double* gap_up, const double* gap_down, double* flux) {
    const std::size_t size = layers * cells;
    for (std::size_t layer = 0; layer < layers; ++layer) {
        for (std::size_t local = 0; local < cells; ++local) {
            const std::size_t i = layer * cells + local;
            const double mass = density[i];
            const double x = wind[3 * i], y = wind[3 * i + 1], z = wind[3 * i + 2];
            const double rise = y + (2.2 + 1.4 * mass) * (1. - roof[i]);
            flux[i] = mass * (diffusion + horizontal_step * std::max(-x, 0.));
            flux[size + i] = mass * (diffusion + horizontal_step * std::max(x, 0.));
            flux[2 * size + i] = (mass * dt) * std::max(-rise, 0.) / gap_down[layer];
            flux[3 * size + i] = (mass * dt) * std::max(rise, 0.) / gap_up[layer];
            flux[4 * size + i] = mass * (diffusion + horizontal_step * std::max(-z, 0.));
            flux[5 * size + i] = mass * (diffusion + horizontal_step * std::max(z, 0.));
        }
    }
}

extern "C" bool m2_weather_v1_publish(
    std::size_t layers, std::size_t cells, double dt, const double* coefficients,
    const double* height, const double* water, int water_count, const double* cover,
    const double* rain, const double* light, const double* speed, double base_humidity,
    double* temperature, double* humidity, double* fog) {
    double max_speed=0.;
    double max_humidity=0.;
    bool fog_present=false;
    for (std::size_t layer=0;layer<layers;++layer) {
        const double* f=coefficients+layer*6;
        for (std::size_t local=0;local<cells;local++) {
            const std::size_t i=layer*cells+local;
            const double w=water[water_count==1 ? 0 : i];
            const double dry=20.*f[0]-.006*height[i];
            const double tempered=dry+((16.-dry)*.28)*w;
            temperature[i]=std::clamp(tempered+((16.-tempered)*.8)*cover[i],-100.,100.);
            max_speed=std::max(max_speed,speed[i]);
            const double target=std::clamp(base_humidity+.61*rain[i]+.32*w+.075*fog[i],0.,1.);
            const double gap=target-humidity[i];
            const double drying=.106*light[i]+.004*std::max(0.,temperature[i]-12.)+.014*speed[i];
            const double rate=gap>=0. ? std::clamp(f[1],0.,2.) : std::clamp(f[2],0.,2.)+drying;
            humidity[i]=std::clamp(humidity[i]+(dt*gap)*rate,0.,1.);
            max_humidity=std::max(max_humidity,humidity[i]);
            fog_present|=fog[i]!=0.;
        }
    }
    if (max_humidity<=.75 && !fog_present) return false;
    fog_present=false;
    for (std::size_t layer=0;layer<layers;++layer) {
        const double* f=coefficients+layer*6;
        for (std::size_t local=0;local<cells;++local) {
            const std::size_t i=layer*cells+local;
            const double w=water[water_count==1 ? 0 : i];
            const double temp=temperature[i];
            const bool cool=temp<14. || (w>0. && temp<18.);
            const double target=(cool && speed[i]<=6.) ? std::max(0., (humidity[i]-.75)*4.) : 0.;
            const double dissipation=.019*std::max(0.,temp-14.)+.065*std::max(0.,speed[i]-6.);
            const double gap=target-fog[i];
            const double rate=gap>0. ? std::clamp(f[3],0.,2.) : std::clamp(f[4],0.,2.)+dissipation;
            fog[i]=std::clamp(fog[i]+(dt*gap)*rate,0.,1.);
            if (fog[i]<1e-8) fog[i]=0.;
            fog_present|=fog[i]!=0.;
        }
    }
    return fog_present && max_speed>.5;
}
