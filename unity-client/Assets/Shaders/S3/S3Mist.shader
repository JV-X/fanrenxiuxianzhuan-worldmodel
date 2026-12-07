Shader "S3/Mist"
{
    SubShader
    {
        Tags { "Queue"="Transparent" "RenderType"="Transparent" "RenderPipeline"="UniversalPipeline" }
        Pass
        {
            Tags { "LightMode"="SRPDefaultUnlit" }
            Blend SrcAlpha OneMinusSrcAlpha
            ZWrite Off
            Cull Off
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            struct Input { float4 position : POSITION; half4 tint : COLOR; float2 uv : TEXCOORD0; };
            struct Varyings { float4 position : SV_POSITION; half4 tint : COLOR; float2 uv : TEXCOORD0; };
            Varyings Vert(Input input)
            {
                Varyings output;
                output.position = TransformObjectToHClip(input.position.xyz);
                output.uv = input.uv;
                output.tint = input.tint;
                return output;
            }
            half4 Frag(Varyings input) : SV_Target
            {
                float2 d = input.uv * 2 - 1;
                half profile = saturate(1 - dot(d, d));
                return half4(input.tint.rgb, input.tint.a * profile * profile);
            }
            ENDHLSL
        }
    }
}
