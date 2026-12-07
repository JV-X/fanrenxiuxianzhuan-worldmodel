Shader "S3/Terrain"
{
    Properties { _RockSurface ("Rock surface", Float) = 0 }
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

            CBUFFER_START(UnityPerMaterial)
            float _RockSurface;
            CBUFFER_END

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
                if (_RockSurface > .5)
                {
                    float2 p = input.world.xz;
                    half layer = Grain(float2(p.x * .92, p.y * 3.1) + detail * 1.5);
                    half joints = smoothstep(.58,.84,Grain(p*1.15 + layer*1.7));
                    half3 shale = lerp(half3(.065,.09,.11),half3(.20,.23,.235),layer*.5+detail*.5);
                    shale *= lerp(1.0,.58,joints*.7);
                    shale *= .74 + grain*.50;
                    half relief = saturate(dot(normal,normalize(half3(.63,-.66,.41))));
                    half3 rock = shale * (.72 + relief*.54);
                    return half4(S3DistanceFog(MixFog(rock,input.fog),input.world),1);
                }
                half cliff = smoothstep(.24, .57, 1 - normal.y + broad * .21);
                half patch = Grain(input.world.xz * .29 + 5.7);
                half3 meadow = lerp(input.color * half3(.68,.86,.61),
                    half3(.35,.29,.17), smoothstep(.44,.80,broad * .7 + patch * .3));
                meadow = lerp(meadow, meadow * half3(.70,.82,.73), smoothstep(.48,.82,detail) * .55);
                half3 stone = lerp(half3(.22,.25,.23), half3(.48,.45,.38), detail);
                half3 ground = lerp(meadow,stone,cliff);
                ground *= .66 + detail * .38 + grain * .25;
                Light sun = GetMainLight(TransformWorldToShadowCoord(input.world));
                half diffuse = saturate(dot(normal, sun.direction)) * lerp(.53, 1, sun.shadowAttenuation);
                half3 result = ground * (half3(.48, .54, .60) + sun.color * diffuse * .80);
                return half4(S3DistanceFog(MixFog(result, input.fog),input.world), 1);
            }
            ENDHLSL
        }
    }
}
