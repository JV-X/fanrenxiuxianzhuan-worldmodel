Shader "WorldModel/S4OuterSeaTransportGlow"
{
    Properties
    {
        _Power ("Power", Range(0, 1)) = 0
    }
    SubShader
    {
        Tags { "RenderPipeline" = "UniversalPipeline" "Queue" = "Transparent" "RenderType" = "Transparent" }
        Pass
        {
            Cull Off
            ZWrite Off
            Blend SrcAlpha One

            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            CBUFFER_START(UnityPerMaterial)
                float _Power;
            CBUFFER_END

            struct Input
            {
                float3 positionOS : POSITION;
                float2 uv : TEXCOORD0;
            };

            struct Pixel
            {
                float4 positionCS : SV_POSITION;
                float2 uv : TEXCOORD0;
            };

            Pixel Vert(Input data)
            {
                Pixel result;
                result.positionCS = TransformObjectToHClip(data.positionOS);
                result.uv = data.uv;
                return result;
            }

            half4 Frag(Pixel data) : SV_Target
            {
                float edge = abs(data.uv.x - .5) * 2;
                float core = exp(-edge * edge * 100);
                float mantle = pow(saturate(1 - edge), 3);
                float taper = smoothstep(0, .11, data.uv.y) * (1 - smoothstep(.82, 1, data.uv.y));
                float band = .75 + .25 * sin(45 * data.uv.y - 10 * _Time.y);
                float opacity = taper * _Power * (.76 * core + .15 * band * mantle);
                return half4(lerp(half3(.05, .52, 1.9), half3(.64, 1.4, 2.2), core), opacity);
            }
            ENDHLSL
        }
    }
}
