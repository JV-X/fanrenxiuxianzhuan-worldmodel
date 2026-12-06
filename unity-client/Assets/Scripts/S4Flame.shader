Shader "WorldModel/S4Flame"
{
    Properties
    {
        _Tint ("Tint", Color) = (1, 1, 1, 1)
    }

    SubShader
    {
        Tags { "RenderPipeline" = "UniversalPipeline" "Queue" = "Transparent" "RenderType" = "Transparent" }
        Pass
        {
            Cull Off
            ZWrite Off
            Blend SrcAlpha OneMinusSrcAlpha

            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            CBUFFER_START(UnityPerMaterial)
                float4 _Tint;
            CBUFFER_END

            struct VertexInput { float4 positionOS : POSITION; float2 uv : TEXCOORD0; };
            struct VertexOutput { float4 positionCS : SV_POSITION; float2 uv : TEXCOORD0; float seed : TEXCOORD1; };

            VertexOutput Vert(VertexInput input)
            {
                VertexOutput output;
                float3 origin = TransformObjectToWorld(float3(0, 0, 0));
                float width = length(TransformObjectToWorldDir(float3(1, 0, 0), false));
                float height = length(TransformObjectToWorldDir(float3(0, 1, 0), false));
                float3 view = GetCameraPositionWS() - origin;
                float3 right = normalize(float3(view.z + .0001, 0, -view.x));
                float3 position = origin + right * input.positionOS.x * width;
                position.y += input.positionOS.y * height;
                output.positionCS = TransformWorldToHClip(position);
                output.uv = input.uv;
                output.seed = dot(origin, float3(.71, .47, .61));
                return output;
            }

            half4 Frag(VertexOutput input) : SV_Target
            {
                float t = _Time.y * 6.2 + input.seed * 3.1;
                float h = input.uv.y;
                float x = (input.uv.x - .5) * 2;
                float sway = sin(h * 7.0 - t) * h * .25 + sin(h * 13.0 - t * 1.62) * h * .10;
                float tip = .88 + sin(t * 1.7) * .07;
                float body = pow(saturate(1 - h / tip), .69) * (.66 + h * .25);
                float ripples = sin(19 * h - t * 3.0 + x * 6.2) * sin(7.5 * h - t * 1.45);
                float wings = abs(x - sway + .072 * ripples * h);
                float edge = saturate((body - wings) * 9);
                float alpha = edge * smoothstep(0, .17, h) * (1 - smoothstep(tip * .70, tip, h));
                float coreCenter = saturate(1 - wings / max(.08, body));
                float bright = coreCenter * saturate(1.25 - h * 1.35);
                float3 orange = lerp(float3(.99, .12, .006), float3(1.0, .53, .043), coreCenter);
                float sparks = 0;
                [unroll]
                for (int i = 0; i < 4; i++)
                {
                    float phase = frac(t * (.031 + .007 * i) + .27 * i);
                    float centerX = sin(4.1 * i + input.seed) * (.22 + phase * .64);
                    float centerY = .36 + phase * .64;
                    float2 offset = (float2(x, h) - float2(centerX, centerY)) * float2(.6, 1.0);
                    float radius = .024 - phase * .011;
                    float spark = (1 - smoothstep(radius * .21, radius, length(offset))) * (1 - phase);
                    sparks = max(sparks, spark);
                }
                float3 color = lerp(orange, float3(1.0, .89, .43), saturate(bright + sparks));
                return half4(color * _Tint.rgb, max(alpha, sparks) * _Tint.a);
            }
            ENDHLSL
        }
    }
}
