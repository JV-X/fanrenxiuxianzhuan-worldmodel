Shader "S3/Sky"
{
    Properties
    {
        _Horizon ("Horizon", Color) = (.65,.75,.79,1)
        _Zenith ("Zenith", Color) = (.19,.42,.64,1)
        _CloudTint ("Cloud", Color) = (.9,.94,.97,1)
        _SunDir ("Sun", Vector) = (.4,.4,.3,0)
        _Day ("Day", Float) = 1
    }
    SubShader
    {
        Tags { "Queue"="Background" "RenderType"="Background" "PreviewType"="Skybox" }
        Cull Off ZWrite Off
        Pass
        {
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "S3Atmosphere.hlsl"
            CBUFFER_START(UnityPerMaterial)
            half4 _Horizon, _Zenith, _CloudTint;
            float4 _SunDir;
            half _Day;
            CBUFFER_END
            struct Varyings { float4 positionCS: SV_POSITION; float3 direction: TEXCOORD0; };
            Varyings Vert(float4 vertex: POSITION)
            {
                Varyings result;
                result.positionCS = TransformObjectToHClip(vertex.xyz);
                result.direction = vertex.xyz;
                return result;
            }
            float Noise(float2 p)
            {
                float2 i = floor(p), f = smoothstep(0,1,frac(p));
                float4 h = frac(sin(float4(dot(i,float2(127.1,311.7)),
                    dot(i+float2(1,0),float2(127.1,311.7)),dot(i+float2(0,1),float2(127.1,311.7)),
                    dot(i+1,float2(127.1,311.7))))*43758.5453);
                return lerp(lerp(h.x,h.y,f.x),lerp(h.z,h.w,f.x),f.y);
            }
            half4 Frag(Varyings input): SV_Target
            {
                float3 d = normalize(input.direction);
                if (d.y <= 0) return half4(S3HorizonColor(d), 1);
                half elevation = saturate(d.y);
                half3 sky = lerp(_S3Horizon.rgb,_Zenith.rgb,pow(elevation,.56));
                float2 p = d.xz/max(.12,d.y) * 2.6 + float2(_Time.y*.011,0);
                half n = Noise(p)*.58 + Noise(p*2.2)*.28 + Noise(p*5.1)*.14;
                half cloud = smoothstep(.46,.70,n)*smoothstep(.05,.30,elevation);
                sky = lerp(sky,_CloudTint.rgb,cloud*.73);
                half alignment = saturate(dot(d,normalize(_SunDir.xyz)));
                half sun = pow(alignment,24)*.16 + smoothstep(.9991,.9997,alignment)*.85;
                sky += half3(1,.72,.4)*sun*_Day*smoothstep(0,.04,elevation);
                return half4(sky,1);
            }
            ENDHLSL
        }
    }
}
