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
            #include "S3Atmosphere.hlsl"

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
                half broad = Grain(input.world.xz * .084);
                half detail = Grain(input.world.xz * 1.7);
                half grain = Grain(input.world.xz * 6.2);
                half cliff = smoothstep(.24, .57, 1 - normal.y + broad * .21);
                half3 meadow = lerp(input.color * half3(.75,1.10,.78),
                    half3(.36,.34,.20), smoothstep(.60,.88,broad));
                half3 stone = lerp(half3(.22,.25,.23), half3(.48,.45,.38), detail);
                half3 ground = lerp(meadow,stone,cliff);
                ground *= .75 + detail * .28 + grain * .17;
                Light sun = GetMainLight(TransformWorldToShadowCoord(input.world));
                half diffuse = saturate(dot(normal, sun.direction)) * lerp(.53, 1, sun.shadowAttenuation);
                half3 result = ground * (half3(.52, .58, .58) + sun.color * diffuse * .68);
                return half4(S3DistanceFog(MixFog(result, input.fog),input.world), 1);
            }
            ENDHLSL
        }
    }
}
