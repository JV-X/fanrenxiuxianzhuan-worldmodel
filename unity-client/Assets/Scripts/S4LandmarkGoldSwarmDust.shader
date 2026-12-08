Shader "WorldModel/GoldSwarmDust"
{
    SubShader
    {
        Tags { "Queue" = "Transparent+6" "RenderType" = "Transparent" }
        Pass
        {
            Cull Off
            ZWrite Off
            Blend One One

            CGPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            #include "UnityCG.cginc"

            struct Attributes { float4 position : POSITION; float4 tint : COLOR; float2 uv : TEXCOORD0; };
            struct Varyings { float4 clip : SV_POSITION; float4 tint : COLOR; float2 uv : TEXCOORD0; };

            Varyings Vert(Attributes input)
            {
                Varyings output;
                output.clip = UnityObjectToClipPos(input.position);
                output.tint = input.tint;
                output.uv = input.uv;
                return output;
            }

            half4 Frag(Varyings input) : SV_Target
            {
                half2 offset = input.uv * 2 - 1;
                half radius = length(offset * half2(.94, 1));
                half halo = 1 - smoothstep(.16, .98, radius);
                half core = 1 - smoothstep(.06, .54, radius);
                half intensity = (core * .82 + halo * .36) * input.tint.a;
                return half4(input.tint.rgb * intensity, intensity);
            }
            ENDCG
        }
    }
}
