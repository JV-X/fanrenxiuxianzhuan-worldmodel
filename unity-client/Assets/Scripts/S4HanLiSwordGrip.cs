using System;
using UnityEngine;

/// <summary>
/// 挥剑时临时收拢右手四指和拇指，并提供同一手部坐标系的剑柄挂点。
/// </summary>
public sealed class S4HanLiSwordGrip : IDisposable
{
    const string ShapeName = "S4 Sword Grip";
    const float FingerCurvature = 41f;
    static readonly Vector3 PalmWidth = new(-.461f, 0f, .887f);
    static readonly Vector3 PalmNormal = new(.887f, 0f, .461f);
    public static readonly Vector3 GripPoint = -.007f * PalmWidth + .102f * Vector3.up - .053f * PalmNormal;

    readonly SkinnedMeshRenderer renderer;
    readonly Mesh source;
    readonly Mesh posed;
    readonly int shapeIndex;

    public int AffectedVertices { get; }

    public S4HanLiSwordGrip(SkinnedMeshRenderer renderer)
    {
        if (!renderer)
            throw new ArgumentNullException(nameof(renderer));

        this.renderer = renderer;
        source = renderer.sharedMesh;
        if (!source || source.blendShapeCount != 0)
            throw new InvalidOperationException("握剑姿态要求使用没有形态键的正式韩立网格。");

        var handIndex = Array.FindIndex(renderer.bones, bone => bone && bone.name == "Right_Hand");
        if (handIndex < 0 || handIndex >= source.bindposes.Length)
            throw new InvalidOperationException("正式韩立网格缺少 Right_Hand 绑定矩阵。");

        var vertices = source.vertices;
        var deltas = new Vector3[vertices.Length];
        var handSpace = source.bindposes[handIndex];
        var meshSpace = handSpace.inverse;
        var bonesPerVertex = source.GetBonesPerVertex();
        var weights = source.GetAllBoneWeights();
        var weightIndex = 0;
        var affected = 0;
        var maximumMotion = 0f;

        for (var vertexIndex = 0; vertexIndex < vertices.Length; vertexIndex++)
        {
            var handWeight = 0f;
            for (var influence = 0; influence < bonesPerVertex[vertexIndex]; influence++, weightIndex++)
            {
                var weight = weights[weightIndex];
                if (weight.boneIndex == handIndex)
                    handWeight += weight.weight;
            }

            if (handWeight < .80f)
                continue;

            var original = handSpace.MultiplyPoint3x4(vertices[vertexIndex]);
            var curled = Curl(original);
            if (curled == original)
                continue;
            deltas[vertexIndex] = meshSpace.MultiplyVector(curled - original);
            maximumMotion = Mathf.Max(maximumMotion, deltas[vertexIndex].magnitude);
            affected++;
        }

        if (affected < 500 || maximumMotion is < .015f or > .14f)
            throw new InvalidOperationException($"韩立握剑形态覆盖异常，顶点 {affected}，最大位移 {maximumMotion:F3} 米。");

        posed = UnityEngine.Object.Instantiate(source);
        posed.name = source.name + " Sword Grip Runtime";
        posed.AddBlendShapeFrame(ShapeName, 100f, deltas, null, null);
        renderer.sharedMesh = posed;
        shapeIndex = posed.GetBlendShapeIndex(ShapeName);
        AffectedVertices = affected;
    }

    static Vector3 Curl(Vector3 original)
    {
        float width = Vector3.Dot(original, PalmWidth);
        float length = original.y;
        float normal = Vector3.Dot(original, PalmNormal);
        float fingerRoot = .103f - .35f * Mathf.Clamp(width + .012f, -.020f, .025f);

        if (width > -.052f && length > fingerRoot)
        {
            float angle = (length - fingerRoot) * FingerCurvature;
            float thickness = Mathf.Clamp(normal + .034f, -.016f, .016f);
            length = fingerRoot + Mathf.Sin(angle) * (1f / FingerCurvature + thickness);
            normal = -.034f - (1f - Mathf.Cos(angle)) / FingerCurvature + Mathf.Cos(angle) * thickness;
        }
        else if (width < -.052f && length > .065f)
        {
            float close = Mathf.Clamp01((length - .065f) / .052f);
            float angle = 66f * Mathf.Deg2Rad * close;
            float radial = width + .052f;
            float reach = length - .065f;
            width = -.052f + Mathf.Cos(angle) * radial + Mathf.Sin(angle) * reach;
            length = .065f - Mathf.Sin(angle) * radial + Mathf.Cos(angle) * reach;
            normal -= .035f * close * close;
        }
        else
            return original;

        return width * PalmWidth + length * Vector3.up + normal * PalmNormal;
    }

    public void SetEnabled(bool enabled)
    {
        if (renderer && posed && shapeIndex >= 0)
            renderer.SetBlendShapeWeight(shapeIndex, enabled ? 100f : 0f);
    }

    public void Dispose()
    {
        if (!renderer || !posed)
            return;
        renderer.sharedMesh = source;
        UnityEngine.Object.Destroy(posed);
    }
}
