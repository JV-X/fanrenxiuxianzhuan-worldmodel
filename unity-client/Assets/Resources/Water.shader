Shader "WorldModel/Water"
{
    Properties
    {
        _BaseColor ("水色", Color) = (0.08, 0.24, 0.23, 1)
    }
    SubShader
    {
        Tags { "RenderType"="Opaque" "RenderPipeline"="UniversalPipeline" }
        Pass
        {
            Name "StreamWater"
            Tags { "LightMode"="UniversalForward" }
            HLSLPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #pragma multi_compile_fog
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Lighting.hlsl"

            CBUFFER_START(UnityPerMaterial)
                half4 _BaseColor;
            CBUFFER_END

            struct Attributes
            {
                float4 position : POSITION;
                float3 normal : NORMAL;
            };
            struct Varyings
            {
                float4 position : SV_POSITION;
                float3 world : TEXCOORD0;
                half fog : TEXCOORD1;
                half3 normal : TEXCOORD2;
            };
            Varyings vert(Attributes v)
            {
                Varyings o;
                o.world = TransformObjectToWorld(v.position.xyz);
                o.position = TransformWorldToHClip(o.world);
                o.normal = TransformObjectToWorldNormal(v.normal);
                o.fog = ComputeFogFactor(o.position.z);
                return o;
            }
            half4 frag(Varyings v) : SV_Target
            {
                float2 p = v.world.xz;
                float time = _Time.y;
                float a = p.x*5.2 + p.y*2.8 - time*2.2;
                float b = p.x*3.7 - p.y*7.1 + time*1.45;
                float c = p.y*12.8 + sin(p.x*1.4 - time)*2.0 + time*1.2;
                half3 normal = normalize(v.normal + half3(cos(a)*.065+cos(b)*.038,0,
                    sin(a)*.055+cos(c)*.028) * saturate(v.normal.y));
                half3 view = normalize(GetWorldSpaceViewDir(v.world));
                Light sun = GetMainLight();
                half ndv = saturate(dot(normal,view));
                half fresnel = .16 + .63*Pow4(1-ndv);
                half glint = pow(saturate(dot(normal,normalize(view + sun.direction))),84) * .55;
                half3 body = _BaseColor.rgb * (.81 + .115*sin(a) + .08*sin(b));
                half3 sky = lerp(half3(.10,.28,.28), half3(.30,.49,.54), .5 + .5*normal.z);
                half3 color = lerp(body,sky,fresnel) + sun.color * glint;
                return half4(MixFog(color,v.fog),1);
            }
            ENDHLSL
        }
    }
}
