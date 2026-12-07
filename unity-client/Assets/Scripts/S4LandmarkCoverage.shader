Shader "Hidden/S4/LandmarkCoverage"
{
    SubShader
    {
        Tags { "RenderType" = "Opaque" }
        Pass
        {
            Cull Back
            ZTest LEqual
            ZWrite On

            HLSLPROGRAM
            #pragma vertex Vert
            #pragma fragment Frag
            float4 _CoverageId;
            float4x4 _CoverageTransform;

            float4 Vert(float4 position : POSITION) : SV_POSITION
            {
                return mul(_CoverageTransform, position);
            }

            float4 Frag() : SV_Target
            {
                return _CoverageId;
            }
            ENDHLSL
        }
    }
}
