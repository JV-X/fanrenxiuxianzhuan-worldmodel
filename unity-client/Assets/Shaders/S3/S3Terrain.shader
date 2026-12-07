Shader "S3/Terrain"
{
    SubShader
    {
        Tags { "RenderPipeline"="UniversalPipeline" "RenderType"="Opaque" }
        Pass
        {
            Tags { "LightMode"="UniversalForward" }
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #pragma multi_compile_fog
            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE _MAIN_LIGHT_SHADOWS_SCREEN
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            struct Input
            {
                float4 positionOS : POSITION;
                float3 normalOS : NORMAL;
                half4 color : COLOR;
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 world : TEXCOORD0;
                half3 normal : TEXCOORD1;
                half fog : TEXCOORD2;
                half3 color : COLOR;
            };

            Varyings Vert(Input input)
            {
                Varyings output;
                output.world = TransformObjectToWorld(input.positionOS.xyz);
                output.positionCS = TransformWorldToHClip(output.world);
                output.normal = TransformObjectToWorldNormal(input.normalOS);
                output.fog = ComputeFogFactor(output.positionCS.z);
                output.color = input.color.rgb;
                return output;
            }

            float Hash(float2 value)
            {
                return frac(sin(dot(value, float2(127.1, 311.7))) * 43758.5453);
            }

            half Grain(float2 value)
            {
                float2 cell = floor(value);
                float2 blend = smoothstep(0, 1, frac(value));
                float bottom = lerp(Hash(cell), Hash(cell + float2(1, 0)), blend.x);
                float top = lerp(Hash(cell + float2(0, 1)), Hash(cell + 1), blend.x);
                return lerp(bottom, top, blend.y);
            }

            half4 Frag(Varyings input) : SV_Target
            {
                half3 normal = normalize(input.normal);
                half grain = Grain(input.world.xz * .38) * .7 + Grain(input.world.xz * 5) * .3;
                half cliff = smoothstep(.42, .73, 1 - normal.y + grain * .16);
                half3 ground = lerp(input.color, half3(.32, .32, .29), cliff);
                ground *= .71 + grain * .47;
                Light sun = GetMainLight(TransformWorldToShadowCoord(input.world));
                half diffuse = saturate(dot(normal, sun.direction)) * lerp(.53, 1, sun.shadowAttenuation);
                half3 result = ground * (half3(.42, .48, .50) + sun.color * diffuse * .57);
                return half4(MixFog(result, input.fog), 1);
            }
            ENDHLSL
        }
    }
}
