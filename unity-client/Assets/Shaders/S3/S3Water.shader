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

            half4 Frag(Varyings input) : SV_Target
            {
                float2 p = input.world.xz - input.flow * _Time.y;
                float phase = dot(p, float2(1.8,.6)) + _Time.y;
                half waves = sin(phase + sin(p.y * 1.9)) * .45 + sin(dot(p, float2(-.9, 2.4))) * .55;
                half edge = pow(1 - abs(normalize(GetWorldSpaceViewDir(input.world)).y), 3);
                float ago = _Time.y - _Ripple.z;
                float ringDistance = abs(distance(input.world.xz, _Ripple.xy) - ago * 2.8);
                half ring = saturate(1 - ringDistance * 4) * saturate(1 - ago / 2) * _Ripple.w;
                half3 color = lerp(half3(.13,.33,.32), half3(.35,.58,.57), edge);
                color += waves * .035 + ring * .18;
                half frozen = smoothstep(.20, .72, input.frost);
                half crystal = pow(abs(sin(p.x * 4 + sin(p.y * 11))), 12) * .13;
                color = lerp(color, half3(.55, .73, .76) + crystal, frozen);
                half shore = smoothstep(.015,.22,input.depth);
                clip(shore - .006);
                return half4(S3DistanceFog(MixFog(color, input.fog),input.world), lerp(.72 + edge * .2, .95, frozen) * shore);
            }
            ENDHLSL
        }
    }
}
