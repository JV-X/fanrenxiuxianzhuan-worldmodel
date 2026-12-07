Shader "S3/Grass"
{
    SubShader
    {
        Tags { "RenderPipeline"="UniversalPipeline" "RenderType"="Opaque" }
        Cull Off
        Pass
        {
            Tags { "LightMode"="UniversalForward" }
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "S3Atmosphere.hlsl"
            struct Input { float4 position: POSITION; half4 color: COLOR; };
            struct Varyings { float4 position: SV_POSITION; half3 color: COLOR; float3 world: TEXCOORD0; };
            Varyings Vert(Input input)
            {
                Varyings result;
                result.world = TransformObjectToWorld(input.position.xyz);
                result.position = TransformWorldToHClip(result.world);
                result.color = input.color.rgb;
                return result;
            }
            half4 Frag(Varyings input): SV_Target
            {
                float distance = length(input.world.xz - _WorldSpaceCameraPos.xz);
                half fade = 1 - smoothstep(48,72,distance);
                half threshold = frac(dot(floor(input.position.xy),float2(.06711056,.00583715))*52.9285);
                clip(fade-threshold);
                return half4(S3DistanceFog(input.color,input.world),1);
            }
            ENDHLSL
        }
    }
}
