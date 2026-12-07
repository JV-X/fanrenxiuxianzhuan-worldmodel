Shader "S3/Water"
{
    Properties
    {
        _Ripple ("Ripple", Vector) = (0,0,-100,0)
    }
    SubShader
    {
        Tags { "RenderPipeline"="UniversalPipeline" "RenderType"="Transparent" "Queue"="Transparent" }
        Pass
        {
            Blend SrcAlpha OneMinusSrcAlpha
            ZWrite Off
            Cull Off
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #pragma multi_compile_fog
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "S3Atmosphere.hlsl"

            CBUFFER_START(UnityPerMaterial)
            float4 _Ripple;
            CBUFFER_END

            struct Input
            {
                float4 positionOS : POSITION;
                float2 flow : TEXCOORD0;
                float2 frost : TEXCOORD1;
            };

            struct Varyings
            {
                float4 positionCS : SV_POSITION;
                float3 world : TEXCOORD0;
                float2 flow : TEXCOORD1;
                half fog : TEXCOORD2;
                half frost : TEXCOORD3;
                half depth : TEXCOORD4;
            };

            Varyings Vert(Input input)
            {
                Varyings output;
                output.world = TransformObjectToWorld(input.positionOS.xyz);
                output.positionCS = TransformWorldToHClip(output.world);
                output.flow = input.flow;
                output.frost = input.frost.x;
                output.depth = input.frost.y;
                output.fog = ComputeFogFactor(output.positionCS.z);
                return output;
            }

            float Hash(float2 p)
            {
                p = frac(p * float2(.1031, .11369));
                p += dot(p, p.yx + 19.19);
                return frac((p.x + p.y) * p.x);
            }

            float Noise(float2 p)
            {
                float2 cell = floor(p), f = frac(p);
                f = f * f * (3 - 2 * f);
                return lerp(lerp(Hash(cell), Hash(cell + float2(1,0)), f.x),
                            lerp(Hash(cell + float2(0,1)), Hash(cell + 1), f.x), f.y);
            }

            half4 Frag(Varyings input) : SV_Target
            {
                float2 p = input.world.xz - input.flow * _Time.y;
                float2 drift = float2(_Time.y * .11, -_Time.y * .07);
                float2 warp = float2(Noise(p*.36 + drift), Noise(p*.36 + 17 - drift)) - .5;
                float2 q = p * 2.7 + warp * 1.8 + drift;
                half coarse = Noise(q);
                half fine = Noise(q * 2.9 - drift * 2.0);
                half detailFade = 1 - smoothstep(.14,.6,length(fwidth(q)));
                half waves = (coarse - .5) * .65 + (fine - .5) * detailFade * .35;
                half3 view = normalize(GetWorldSpaceViewDir(input.world));
                half edge = pow(1 - abs(view.y), 3);
                float ago = _Time.y - _Ripple.z;
                float ringDistance = abs(distance(input.world.xz, _Ripple.xy) - ago * 2.8);
                half ring = saturate(1 - ringDistance * 4) * saturate(1 - ago / 2) * _Ripple.w;
                half3 color = lerp(half3(.07,.24,.24), _S3Horizon.rgb * .8, edge);
                half glint = smoothstep(.72,.94,coarse*.6+fine*.4) * detailFade;
                color += waves * .08 + glint * .055 + ring * .18;
                half frozen = smoothstep(.20, .72, input.frost);
                float2 iceUV = input.world.xz * 3.8;
                half grain = Noise(iceUV + Noise(iceUV*.43)*2.5);
                half crystal = smoothstep(.56,.78,grain) * (1-smoothstep(.2,.8,length(fwidth(iceUV))));
                color = lerp(color, half3(.31, .48, .51) + grain*.12 + crystal*.075, frozen);
                half shore = smoothstep(.015,.22,input.depth);
                clip(shore - .006);
                return half4(S3DistanceFog(MixFog(color, input.fog),input.world), lerp(.72 + edge * .2, .95, frozen) * shore);
            }
            ENDHLSL
        }
    }
}
