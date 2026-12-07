Shader "WorldModel/S4BaneLightning"
{
    SubShader
    {
        Tags { "Queue"="Transparent" "RenderType"="Transparent" }
        Pass
        {
            Cull Off
            ZWrite Off
            Blend SrcAlpha One
            CGPROGRAM
            #pragma vertex vert
            #pragma fragment frag
            #include "UnityCG.cginc"
            struct Input { float4 vertex : POSITION; float2 uv : TEXCOORD0; fixed4 color : COLOR; };
            struct Output { float4 vertex : SV_POSITION; float2 uv : TEXCOORD0; fixed4 color : COLOR; };
            Output vert(Input v)
            {
                Output o;
                o.vertex = UnityObjectToClipPos(v.vertex);
                o.uv = v.uv;
                o.color = v.color;
                return o;
            }
            half4 frag(Output i) : SV_Target
            {
                half ridge = saturate(1 - abs(i.uv.y * 2 - 1));
                half core = pow(ridge, 3);
                half3 amber = i.color.rgb * half3(1, .64, .16);
                half3 white = half3(1.45, 1.26, .84);
                return half4(lerp(amber, white, core), ridge * i.color.a);
            }
            ENDCG
        }
    }
}
