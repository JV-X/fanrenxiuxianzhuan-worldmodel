Shader "Hidden/S4/YanMist"
{
    Properties { _Tint ("Tint", Color) = (.26,.37,.52,.15) }

    SubShader
    {
        Tags { "Queue" = "Transparent" "RenderType" = "Transparent" "RenderPipeline" = "UniversalPipeline" }
        Pass
        {
            Blend SrcAlpha OneMinusSrcAlpha
            ZWrite Off
            Cull Off

            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            CBUFFER_START(UnityPerMaterial)
            float4 _Tint;
            CBUFFER_END

            struct Attributes { float4 position : POSITION; float2 uv : TEXCOORD0; };
            struct Varyings { float4 clip : SV_POSITION; float2 uv : TEXCOORD0; float3 world : TEXCOORD1; };

            Varyings Vert(Attributes input)
            {
                Varyings output;
                output.world = TransformObjectToWorld(input.position.xyz);
                output.clip = TransformWorldToHClip(output.world);
                output.uv = input.uv;
                return output;
            }

            float Hash(float2 coordinate)
            {
                return frac(sin(dot(coordinate, float2(122.3, 317.9))) * 43758.5453);
            }

            float Noise(float2 coordinate)
            {
                float2 cell = floor(coordinate), t = frac(coordinate);
                t = t * t * (3 - 2 * t);
                return lerp(lerp(Hash(cell), Hash(cell + float2(1,0)), t.x),
                            lerp(Hash(cell + float2(0,1)), Hash(cell + 1), t.x), t.y);
            }

            half4 Frag(Varyings input) : SV_Target
            {
                float2 uv = input.uv;
                float time = _Time.y * .19;
                float2 p = uv * float2(5.4, 3.25) + input.world.xz * .089 - float2(time, -.32 * time);
                float cloud = .67 * Noise(p) + .23 * Noise(p * 2.04 + 3) + .10 * Noise(p * 4.32 - 6);
                float2 shell = (uv - float2(.5, .44)) * float2(2, 2.2);
                shell.y += (cloud - .5) * .23;
                float smoothEdge = pow(saturate(1 - dot(shell, shell)), 2.85);
                float billow = smoothstep(.15, .76, cloud);
                return half4(_Tint.rgb, _Tint.a * smoothEdge * billow);
            }
            ENDHLSL
        }
    }
}
