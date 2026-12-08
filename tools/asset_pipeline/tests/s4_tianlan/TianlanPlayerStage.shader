Shader "Tianlan/Stage Particles"
{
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
            #pragma vertex vert
            #pragma fragment frag
            #include "Packages/com.unity.render-pipelines.universal/ShaderLibrary/Core.hlsl"
            struct Vertex { float4 positionOS : POSITION; half4 color : COLOR; float2 uv : TEXCOORD0; };
            struct Fragment { float4 positionCS : SV_POSITION; half4 color : COLOR; float2 uv : TEXCOORD0; };
            Fragment vert(Vertex vertex)
            {
                Fragment output;
                output.positionCS = TransformObjectToHClip(vertex.positionOS.xyz);
                output.color = vertex.color;
                output.uv = vertex.uv;
                return output;
            }
            half4 frag(Fragment vertex) : SV_Target
            {
                float2 p = vertex.uv * 2 - 1;
                half edge = saturate(1 - dot(p, p));
                half grain = .76 + .24 * sin(8 * p.x + 1.6 * sin(6 * p.y)) * cos(7 * p.y);
                return half4(vertex.color.rgb, vertex.color.a * grain * edge * edge);
            }
            ENDHLSL
        }
    }
}
