Shader "S3/Pine"
{
    Properties
    {
        [MainTexture] _BaseMap ("Albedo", 2D) = "white" {}
        [MainColor] _BaseColor ("Tint", Color) = (1,1,1,1)
    }
    SubShader
    {
        Tags { "RenderPipeline"="UniversalPipeline" "RenderType"="TransparentCutout" "Queue"="AlphaTest" }
        Cull Off
        Pass
        {
            Tags { "LightMode"="UniversalForward" }
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #pragma multi_compile_fog
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            TEXTURE2D(_BaseMap);
            SAMPLER(sampler_BaseMap);
            CBUFFER_START(UnityPerMaterial)
            half4 _BaseColor;
            CBUFFER_END

            struct Input { float4 pos : POSITION; float3 normal : NORMAL; float2 uv : TEXCOORD0; };
            struct Varyings
            {
                float4 pos : SV_POSITION;
                float3 world : TEXCOORD0;
                half3 normal : TEXCOORD1;
                float2 uv : TEXCOORD2;
                half fog : TEXCOORD3;
            };
            Varyings Vert(Input input)
            {
                Varyings output;
                output.world = TransformObjectToWorld(input.pos.xyz);
                output.pos = TransformWorldToHClip(output.world);
                output.normal = TransformObjectToWorldNormal(input.normal);
                output.uv = input.uv;
                output.fog = ComputeFogFactor(output.pos.z);
                return output;
            }
            half4 Frag(Varyings input) : SV_Target
            {
                half4 albedo = SAMPLE_TEXTURE2D(_BaseMap, sampler_BaseMap, input.uv) * _BaseColor;
                clip(albedo.a - .30);
                float distanceToView = distance(input.world, _WorldSpaceCameraPos);
                float threshold = frac(52.9829189 * frac(dot(input.pos.xy, float2(.06711056,.00583715))));
                clip(smoothstep(.28, 1.50, distanceToView) - threshold);
                Light sun = GetMainLight();
                half diffuse = saturate(dot(normalize(input.normal), sun.direction)) * .75;
                half3 color = albedo.rgb * (half3(.42,.49,.51) + sun.color * diffuse);
                return half4(MixFog(color, input.fog), 1);
            }
            ENDHLSL
        }
    }
}
