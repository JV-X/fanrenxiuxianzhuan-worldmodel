#ifndef S3_ATMOSPHERE_INCLUDED
#define S3_ATMOSPHERE_INCLUDED
float4 _S3Horizon;
float4 _S3WorldCenter;
half3 S3DistanceFog(half3 color, float3 world)
{
    float distanceXZ = max(abs(world.x - _S3WorldCenter.x), abs(world.z - _S3WorldCenter.z));
    half haze = smoothstep(75.0, 210.0, distanceXZ);
    return lerp(color, _S3Horizon.rgb, haze);
}
#endif
