Shader "Hidden/S4/YanRiver"
{
    Properties { _Night ("Night", Float) = 0 }

    SubShader
    {
        Tags { "RenderType" = "Opaque" "RenderPipeline" = "UniversalPipeline" }
        Pass
        {
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            CBUFFER_START(UnityPerMaterial)
            float _Night;
            CBUFFER_END

            struct Attributes { float4 position : POSITION; };
            struct Varyings { float4 clip : SV_POSITION; float3 world : TEXCOORD0; };

            Varyings Vert(Attributes input)
            {
                Varyings output;
                output.world = TransformObjectToWorld(input.position.xyz);
                output.clip = TransformWorldToHClip(output.world);
                return output;
            }

            half4 Frag(Varyings input) : SV_Target
            {
                float2 p = input.world.xz;
                float time = _Time.y;
                float flow = sin(9 * p.y + 3.1 * p.x + 3.2 * time + .73 * sin(p.x * 7.2 - time));
                float ripples = sin(p.x * 7.1 - 12.4 * p.y - time * 2.36);
                float streak = pow(saturate(flow * .65 + ripples * .27 + .23), 6);
                float3 base = lerp(float3(.054, .18, .19), float3(.017, .036, .052), _Night);
                float3 rippleColor = lerp(float3(.29, .53, .55) * .40, float3(.17, .31, .48) * .30, _Night);
                float warmth = exp(-.17 * pow(abs(p.x) - 2.0 + .28 * flow, 2)) * saturate(1 - .107 * abs(p.y - 4.65));
                float3 light = (streak + .09) * warmth * float3(.90, .40, .095) * _Night * .53;
                return half4(base + rippleColor * (streak + .14 * flow) + light, 1);
            }
            ENDHLSL
        }
    }
}
