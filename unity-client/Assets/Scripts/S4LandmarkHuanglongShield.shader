Shader "Hidden/S4/HuanglongShield"
{
    SubShader
    {
        Tags { "Queue" = "Transparent+15" "RenderType" = "Transparent" "RenderPipeline" = "UniversalPipeline" }
        Pass
        {
            Cull Back
            ZWrite Off
            Blend SrcAlpha OneMinusSrcAlpha
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            struct Attributes { float4 position : POSITION; float2 uv : TEXCOORD0; };
            struct Varyings { float4 position : SV_POSITION; float2 uv : TEXCOORD0; };

            Varyings Vert(Attributes input)
            {
                Varyings output;
                output.position = TransformObjectToHClip(input.position.xyz);
                output.uv = input.uv;
                return output;
            }

            float Hash(float2 value)
            {
                return frac(sin(dot(value, float2(127.1, 311.7))) * 43758.5453);
            }

            float Noise(float2 at)
            {
                float2 cell = floor(at);
                float2 t = smoothstep(0, 1, frac(at));
                return lerp(lerp(Hash(cell), Hash(cell + float2(1, 0)), t.x),
                            lerp(Hash(cell + float2(0, 1)), Hash(cell + float2(1, 1)), t.x), t.y);
            }

            half4 Frag(Varyings input) : SV_Target
            {
                float2 uv = input.uv;
                float t = _Time.y;
                float film = Noise(uv * 5 + float2(.08 * t, -.24 * t));
                float stream = uv.x + .035 * sin(uv.y * 28 - 3 * t) + .03 * Noise(uv * float2(17, 3));
                float threads = pow(.5 + .5 * sin(stream * 149), 6);
                float front = uv.y + .069 * sin(uv.x * 9 + t * 2);
                float pulse = pow(.5 + .5 * sin(front * 39 - 3.8 * t), 9) * .77;
                float2 edge = min(uv, 1 - uv);
                float border = 1 - smoothstep(.002, .045, min(edge.x, edge.y));
                float pillars = pow(.5 + .5 * cos(uv.x * 37.7), 28) * .45;
                float light = .40 * threads + .51 * pulse + .47 * border + pillars;
                float3 color = lerp(float3(.025, .27, .54), float3(.43, .91, 1), saturate(light + film * .18));
                return half4(color, saturate(.34 + film * .19 + light * .35));
            }
            ENDHLSL
        }
    }
}
