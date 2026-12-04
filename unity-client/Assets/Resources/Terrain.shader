Shader "WorldModel/Terrain"
{
    Properties
    {
        _Detail ("地表细节", Float) = 1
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
            struct Attributes
            {
                float4 vertex : POSITION;
                float3 normal : NORMAL;
                float4 color : COLOR;
            };
            struct Varyings
            {
                float4 position : SV_POSITION;
                float3 world : TEXCOORD0;
                float3 normal : TEXCOORD1;
                half fog : TEXCOORD2;
                float4 color : COLOR;
            };
            Varyings vert(Attributes v)
            {
                Varyings o;
                o.world = TransformObjectToWorld(v.vertex.xyz);
                o.position = TransformWorldToHClip(o.world);
                o.normal = TransformObjectToWorldNormal(v.normal);
                o.fog = ComputeFogFactor(o.position.z);
                o.color = v.color;
                return o;
            }
            half4 frag(Varyings v) : SV_Target
            {
                float3 n = normalize(v.normal);
                Light sun = GetMainLight(TransformWorldToShadowCoord(v.world));
                float grain = sin(v.world.x*32 + sin(v.world.z*9))*sin(v.world.z*29 + sin(v.world.x*11));
                float stone = smoothstep(0.18, 0.62, 1-abs(n.y));
                half3 base = lerp(v.color.rgb, v.color.rgb * half3(1.18,1.12,1.03), stone);
                half3 lit = base * (0.89 + 0.10*grain) * (0.37 + 0.68*saturate(dot(n,sun.direction)) * sun.shadowAttenuation);
                return half4(MixFog(lit, v.fog), 1);
            }
            ENDHLSL
        }
    }
}
