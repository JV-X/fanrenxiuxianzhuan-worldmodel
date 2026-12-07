Shader "WorldModel/S4LandmarkCloud"
{
    SubShader
    {
        Tags { "RenderPipeline" = "UniversalPipeline" "Queue" = "Transparent" "RenderType" = "Transparent" }
        Pass
        {
            Cull Off
            ZWrite Off
            Blend SrcAlpha OneMinusSrcAlpha
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            struct Input { float4 pos : POSITION; };
            struct Varyings { float4 clip : SV_POSITION; float3 world : TEXCOORD0; };
            Varyings Vert(Input input)
            {
                Varyings output;
                output.world = TransformObjectToWorld(input.pos.xyz);
                output.clip = TransformWorldToHClip(output.world);
                return output;
            }

            float Hash(float2 samplePosition)
            {
                return frac(sin(dot(samplePosition, float2(127.1, 311.7))) * 43758.5453);
            }

            float Noise(float2 samplePosition)
            {
                float2 cell = floor(samplePosition);
                float2 t = frac(samplePosition);
                t = t * t * (3 - 2 * t);
                return lerp(lerp(Hash(cell), Hash(cell + float2(1, 0)), t.x),
                            lerp(Hash(cell + float2(0, 1)), Hash(cell + 1), t.x), t.y);
            }

            float Shape(float2 samplePosition)
            {
                return Noise(samplePosition) * .61 + Noise(samplePosition * 2.03 + 6) * .27 + Noise(samplePosition * 4.1) * .12;
            }

            half4 Frag(Varyings input) : SV_Target
            {
                float2 samplePosition = input.world.xz * .027 + float2(_Time.y * .20, -.036 * _Time.y);
                float density = Shape(samplePosition + .5 * Noise(samplePosition * .29));
                float shade = Shape(samplePosition + float2(.20, -.19));
                float altitude = GetCameraPositionWS().y - input.world.y;
                float alpha = smoothstep(.32, .58, density) * .9 * saturate(abs(altitude) / 16);
                float sunlight = saturate(.48 + (density - shade) * 9);
                float3 baseColor = altitude > 0 ? float3(.62, .74, .84) : float3(.40, .51, .63);
                float3 cloud = lerp(baseColor, float3(.94, .97, 1), sunlight);
                return half4(cloud, alpha);
            }
            ENDHLSL
        }
    }
}
