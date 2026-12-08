Shader "Hidden/S4/YanRiver"
{
    Properties
    {
        _Night ("Night", Float) = 0
        _Art ("Art", Float) = 0
        _StageOrigin ("Stage Origin", Vector) = (0,0,0,0)
        _SampleTime ("Sample Time", Float) = -1
    }

    SubShader
    {
        Tags { "RenderType" = "Opaque" "RenderPipeline" = "UniversalPipeline" }
        Pass
        {
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #pragma multi_compile_fog
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"

            CBUFFER_START(UnityPerMaterial)
            float _Night;
            float _Art;
            float4 _StageOrigin;
            float _SampleTime;
            CBUFFER_END

            struct Attributes { float4 position : POSITION; };
            struct Varyings { float4 clip : SV_POSITION; float3 world : TEXCOORD0; float fog : TEXCOORD1; };

            Varyings Vert(Attributes input)
            {
                Varyings output;
                output.world = TransformObjectToWorld(input.position.xyz);
                output.clip = TransformWorldToHClip(output.world);
                output.fog = ComputeFogFactor(output.clip.z);
                return output;
            }

            float3 OriginalSurface(float2 p, float time)
            {
                float flow = sin(9 * p.y + 3.1 * p.x + 3.2 * time + .73 * sin(p.x * 7.2 - time));
                float ripples = sin(p.x * 7.1 - 12.4 * p.y - time * 2.36);
                float streak = pow(saturate(flow * .65 + ripples * .27 + .23), 6);
                float3 base = lerp(float3(.054, .18, .19), float3(.017, .036, .052), _Night);
                float3 rippleColor = lerp(float3(.29, .53, .55) * .40, float3(.17, .31, .48) * .30, _Night);
                float warmth = exp(-.17 * pow(abs(p.x) - 2.0 + .28 * flow, 2)) * saturate(1 - .107 * abs(p.y - 4.65));
                float3 light = (streak + .09) * warmth * float3(.90, .40, .095) * _Night * .53;
                return base + rippleColor * (streak + .14 * flow) + light;
            }

            float3 CanalSurface(float3 world, float time)
            {
                float2 p = world.xz - _StageOrigin.xz;
                float2 a = float2(.53, 3.44), b = float2(1.67, -5.8), c = float2(-2.7, 9.8);
                float one = dot(a, p) + time * 1.37 + .7 * sin(.36 * p.x + time * .21);
                float two = dot(b, p) - time * 2.46 + .8 * sin(.52 * p.x - time * .43);
                float three = dot(c, p) + time * 3.33;
                float2 gradient = a * cos(one) * .031 + b * cos(two) * .009 + c * cos(three) * .003;
                float3 normal = normalize(float3(-gradient.x, 1, -gradient.y));
                float3 view = normalize(GetWorldSpaceViewDir(world));
                float fresnel = pow(1 - saturate(dot(normal, view)), 3.6);
                float silver = pow(saturate(dot(reflect(-normalize(float3(-.53, .78, -.31)), normal), view)), 27);
                float3 dawn = lerp(float3(.047, .097, .105), float3(.25, .40, .46), fresnel);
                float3 night = lerp(float3(.016, .031, .043), float3(.075, .126, .172), fresnel);
                float veil = .55 + .26 * sin(one) + .16 * sin(two) + .06 * sin(three);
                float narrow = .70 * gradient.x + .26 * sin(two) + .095 * sin(one);
                float x = p.x + narrow;
                float copper = exp(-.48 * abs(x - 1.9)) + .85 * exp(-.44 * abs(x + 2.3));
                float towardBank = exp(-.38 * pow(p.y - 5.17 + .29 * sin(1.7 * x), 2));
                float glint = pow(saturate(.52 + .58 * cos(one + .32 * sin(two))), 5);
                float3 reflectedLanterns = (copper * (.31 + .69 * towardBank) * (glint * .76 + veil * .15))
                    * float3(.193, .071, .019);
                return lerp(dawn, night, _Night) * (.87 + .19 * veil)
                    + silver * lerp(float3(.14, .23, .26), float3(.042, .075, .113), _Night)
                    + _Night * reflectedLanterns;
            }

            half4 Frag(Varyings input) : SV_Target
            {
                float time = _SampleTime < 0 ? _Time.y : _SampleTime;
                if (_Art < .5)
                    return half4(OriginalSurface(input.world.xz, time), 1);
                float3 color = CanalSurface(input.world, time);
                return half4(MixFog(color, input.fog), 1);
            }
            ENDHLSL
        }
    }
}
