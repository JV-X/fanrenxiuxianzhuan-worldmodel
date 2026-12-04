Shader "WorldModel/Terrain"
{
    Properties
    {
        _Soil ("土", 2D) = "white" {}
        _Grass ("草", 2D) = "white" {}
        _Rock ("岩", 2D) = "white" {}
        _UseArt ("启用地表贴图", Float) = 0
    }
    SubShader
    {
        Tags { "RenderType"="Opaque" "RenderPipeline"="UniversalPipeline" }
        Pass
        {
            Name "Terrain"
            Tags { "LightMode"="UniversalForward" }
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile_fog
            #pragma multi_compile _ _MAIN_LIGHT_SHADOWS _MAIN_LIGHT_SHADOWS_CASCADE _MAIN_LIGHT_SHADOWS_SCREEN
            #pragma multi_compile_fragment _ _SHADOWS_SOFT
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"
            TEXTURE2D(_Soil); SAMPLER(sampler_Soil);
            TEXTURE2D(_Grass); SAMPLER(sampler_Grass);
            TEXTURE2D(_Rock); SAMPLER(sampler_Rock);
            CBUFFER_START(UnityPerMaterial)
                float _UseArt;
            CBUFFER_END
            struct Attributes
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                float4 color : COLOR;
                float2 layers : TEXCOORD0;
            };
            struct Varyings
            {
                float4 position : SV_POSITION;
                float3 world : TEXCOORD0;
                float3 normal : TEXCOORD1;
                half fog : TEXCOORD2;
                float4 color : COLOR;
                float2 layers : TEXCOORD3;
            };
            Varyings vert(Attributes v)
            {
                Varyings o;
                o.world = TransformObjectToWorld(v.vertex.xyz);
                o.position = TransformWorldToHClip(o.world);
                o.normal = TransformObjectToWorldNormal(v.normal);
                o.fog = ComputeFogFactor(o.position.z);
                o.color = v.color;
                o.layers = v.layers;
                return o;
            }
            half4 frag(Varyings v) : SV_Target
            {
                float3 n = normalize(v.normal);
                Light sun = GetMainLight(TransformWorldToShadowCoord(v.world));
                float grain = sin(v.world.x*32 + sin(v.world.z*9))*sin(v.world.z*29 + sin(v.world.x*11));
                float stone = smoothstep(0.18, 0.62, 1-abs(n.y));
                half3 base = lerp(v.color.rgb, v.color.rgb * half3(1.18,1.12,1.03), stone);
                half3 surface = base * (0.89 + 0.10*grain);
                if (_UseArt > .5)
                {
                    float patches = sin(v.world.x*.81 + sin(v.world.z*.34))*sin(v.world.z*.64);
                    float dirtBlend = smoothstep(.02,.80,v.layers.x + patches*.22);
                    float rockBlend = saturate(v.layers.y + stone*.68 + patches*.12);
                    float2 uv = v.world.xz * .48;
                    half3 soil = SAMPLE_TEXTURE2D(_Soil,sampler_Soil,uv * .72).rgb;
                    half3 grass = SAMPLE_TEXTURE2D(_Grass,sampler_Grass,uv).rgb;
                    half3 rock = SAMPLE_TEXTURE2D(_Rock,sampler_Rock,uv * .59).rgb;
                    surface = lerp(lerp(soil,grass,dirtBlend),rock,rockBlend);
                    surface *= lerp(half3(.82,.83,.74), half3(.99,1.03,1.02), v.layers.x);
                    surface *= .91 + .14*patches;
                }
                half3 lit = surface * (0.37 + 0.68*saturate(dot(n,sun.direction)) * sun.shadowAttenuation);
                return half4(MixFog(lit, v.fog), 1);
            }
            ENDHLSL
        }
    }
}
