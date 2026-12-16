#ifndef S3_ATMOSPHERE_INCLUDED
#define S3_ATMOSPHERE_INCLUDED
float4 _S3Horizon;
float4 _S3WorldCenter;
// x 为已装配地形内切圆半径，y 为高空混合权重，z 为相对地表高度。
float4 _S3Aerial;

half3 S3HorizonColor(float3 direction)
{
    half aerial = _S3Aerial.y * smoothstep(.01, .28, -direction.y);
    if (aerial <= 0) return _S3Horizon.rgb;
    // 天空盒与地形共用同一片云海，固定世界坐标，转向时不会跟随镜头旋转。
    float2 p = (_WorldSpaceCameraPos.xz + direction.xz * (_S3Aerial.z / max(.08, -direction.y))) * .013;
    p.x += _Time.y * .033;
    half banks = sin(p.x + sin(p.y * .78)) * .33 + sin(p.y * 1.8 + .7 * sin(p.x * 1.3)) * .26
        + sin(dot(p, float2(2.1, 3.3))) * .15 + sin(dot(p, float2(5.7, -4.6))) * .075;
    return _S3Horizon.rgb * (1.0 + aerial * (.13 * banks - .065));
}

half3 S3DistanceFog(half3 color, float3 world)
{
    float distanceXZ = length(world.xz - _S3WorldCenter.xz);
    float limit = _S3Aerial.x > 0 ? _S3Aerial.x : 210;
    half haze = smoothstep(limit * .44, limit, distanceXZ);
    if (haze <= 0) return color;
    return lerp(color, S3HorizonColor(normalize(world - _WorldSpaceCameraPos)), haze);
}

half3 S3SurfaceFog(half3 color, half fog, float3 world)
{
    // 俯视时减少由垂直距离产生的雾，保留天气增雾及水平远景衰减。
    half clearAir = 1.0 - smoothstep(.012, .029, unity_FogParams.x);
    half3 surface = lerp(MixFog(color, fog), color, _S3Aerial.y * clearAir * .78);
    return S3DistanceFog(surface, world);
}
#endif
