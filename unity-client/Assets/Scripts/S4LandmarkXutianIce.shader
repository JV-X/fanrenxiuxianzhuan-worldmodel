Shader "Hidden/S4/XutianIce"
{
    Properties { _Phase ("Effect phase", Float) = 0 }

    SubShader
    {
        Tags { "Queue" = "Transparent+15" "RenderType" = "Transparent" "RenderPipeline" = "UniversalPipeline" }
        Pass
        {
            Blend One OneMinusSrcAlpha
            Cull Off
            ZWrite Off

            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            CBUFFER_START(UnityPerMaterial)
            float _Phase;
            CBUFFER_END

            struct Attributes { float4 position : POSITION; float4 color : COLOR; float2 uv : TEXCOORD0; };
            struct Varyings { float4 clip : SV_POSITION; float4 color : COLOR; float2 uv : TEXCOORD0; float3 world : TEXCOORD1; };

            Varyings Vert(Attributes input)
            {
                Varyings output;
                output.world = TransformObjectToWorld(input.position.xyz);
                output.clip = TransformWorldToHClip(output.world);
                output.color = input.color;
                output.uv = input.uv;
                return output;
            }

            float Hash(float2 cell)
            {
                float3 p = frac(cell.xyx * .1031);
                p += dot(p, p.yzx + 33.33);
                return frac((p.x + p.y) * p.z);
            }

            float Noise(float2 coordinate)
            {
                float2 cell = floor(coordinate), t = frac(coordinate);
                t *= t * (3 - 2 * t);
                return lerp(lerp(Hash(cell), Hash(cell + float2(1,0)), t.x),
                            lerp(Hash(cell + float2(0,1)), Hash(cell + 1), t.x), t.y);
            }

            half4 Frag(Varyings input) : SV_Target
            {
                float4 tint = input.color;
                if (input.uv.y > 1.5)
                    return half4(tint.rgb * tint.a, tint.a);

                float along = input.uv.x;
                float across = input.uv.y * 2 - 1;
                float2 drift = float2(along * 5.6 - _Phase * 2.2 + input.world.x * .23,
                    across * 1.73 + input.world.z * .19);
                float turbulence = .61 * Noise(drift) + .29 * Noise(drift * 2.26 + 5.1)
                    + .10 * Noise(drift * 5.3 - 3.7);
                float bend = (turbulence - .5) * .52;
                float softEdge = pow(saturate(1 - abs(across + bend)), 1.52);
                float ends = smoothstep(0, .14, along) * (1 - smoothstep(.72, 1, along));
                float hot = smoothstep(.48, .82, turbulence);
                float alpha = tint.a * ends * softEdge * (.39 + .53 * turbulence + .31 * hot);
                return half4(tint.rgb * alpha * (.55 + .66 * hot), alpha * .77);
            }
            ENDHLSL
        }
    }
}
