Shader "S3/Mist"
{
    Properties
    {
        _NoiseTex ("Particle texture", 2D) = "gray" {}
        _Profile ("Particle profile", Float) = 0
    }
    SubShader
    {
        Tags { "Queue"="Transparent" "RenderType"="Transparent" "RenderPipeline"="UniversalPipeline" }
        Pass
        {
            Tags { "LightMode"="SRPDefaultUnlit" }
            Blend SrcAlpha OneMinusSrcAlpha
            ZWrite Off
            Cull Off
            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            TEXTURE2D(_NoiseTex);
            SAMPLER(sampler_NoiseTex);
            CBUFFER_START(UnityPerMaterial)
            float _Profile;
            CBUFFER_END
            struct Input { float4 position : POSITION; half4 tint : COLOR; float2 uv : TEXCOORD0; };
            struct Varyings { float4 position : SV_POSITION; half4 tint : COLOR; float2 uv : TEXCOORD0; };
            Varyings Vert(Input input)
            {
                Varyings output;
                output.position = TransformObjectToHClip(input.position.xyz);
                output.uv = input.uv;
                output.tint = input.tint;
                return output;
            }
            half4 Frag(Varyings input) : SV_Target
            {
                float2 d = input.uv * 2 - 1;
                half profile = saturate(1 - dot(d, d));
                if (_Profile < .5)
                    return half4(input.tint.rgb, input.tint.a * profile * profile);

                float2 uv = input.uv;
                float2 drift = float2(_Time.y*.07, -_Time.y*.13);
                half n = SAMPLE_TEXTURE2D(_NoiseTex, sampler_NoiseTex, uv*.91+drift).r;
                half detail = SAMPLE_TEXTURE2D(_NoiseTex, sampler_NoiseTex, uv*2.7-drift*.6).r;
                half cloud = n*.72 + detail*.28;
                if (_Profile < 1.5)
                {
                    half edge = smoothstep(.05,.47,profile + (cloud-.5)*.65) * smoothstep(0,.22,profile);
                    half density = smoothstep(.19,.8,cloud) * edge;
                    half3 color = input.tint.rgb * lerp(.55,1.27,cloud);
                    return half4(color, input.tint.a * density);
                }

                // 火舌随高度收窄，纹理形成不断变化的分叉和明暗内芯。
                half width = lerp(.61,.065,pow(uv.y,.88));
                half bend = (n-.5)*.45*uv.y;
                half tongue = saturate(1-abs(d.x+bend)/width);
                half bottom = smoothstep(0,.09,uv.y);
                half tip = 1-smoothstep(.67,.99,uv.y + (detail-.5)*.18);
                half mask = smoothstep(.04,.48,tongue*lerp(.55,1.3,cloud))*bottom*tip;
                half core = smoothstep(.43,.9,tongue)*saturate(1-uv.y*.76)*lerp(.62,1,detail);
                half3 outer = half3(1.0,.19,.018);
                half3 inner = half3(1.0,.83,.30);
                half3 fire = lerp(outer,inner,core);
                return half4(fire, input.tint.a*mask);
            }
            ENDHLSL
        }
    }
}
