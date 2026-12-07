using System;
using System.Collections.Generic;
using System.IO;
using UnityEngine;

/// <summary>将已对齐顶点索引的动作衣袍位移加到王蝉同一套 Humanoid 动作。</summary>
public sealed class WangChanRobePlayback : IDisposable
{
    sealed class Clip
    {
        public float[] times;
        public Vector3[][] offsets;
    }

    readonly Dictionary<string, Clip> clips = new(StringComparer.Ordinal);
    readonly Transform character;
    readonly SkinnedMeshRenderer source;
    readonly GameObject display;
    readonly Mesh mesh;
    readonly List<Vector3> points = new();
    readonly bool sourceVisible;
    bool meshLayoutVerified;

    public WangChanRobePlayback(SkinnedMeshRenderer source, Transform character, byte[] data,
        string modelSha256, string geometrySha256, IReadOnlyDictionary<string, string> motionSha256)
    {
        this.source = source;
        this.character = character;
        var vertexCount = source.sharedMesh.vertexCount;
        using var input = new BinaryReader(new MemoryStream(data, false));
        if (input.ReadUInt32() != 0x32524357)
            throw new InvalidDataException("王蝉衣袍位移包版本无效，需要从原始动作烘焙重新生成");
        if (input.ReadInt32() != vertexCount || input.ReadInt32() != motionSha256.Count)
            throw new InvalidDataException("王蝉衣袍动作数据与模型或动作清单不匹配");
        VerifyFingerprint(input, modelSha256, "GLB");
        VerifyFingerprint(input, geometrySha256, "原始烘焙几何");

        var neutral = new Mesh();
        try
        {
            source.BakeMesh(neutral);
            var pointsInCharacter = character.worldToLocalMatrix * source.localToWorldMatrix;
            foreach (var point in neutral.vertices)
                if ((pointsInCharacter.MultiplyPoint3x4(point) - ReadPoint()).sqrMagnitude > .00002f * .00002f)
                    throw new InvalidDataException("王蝉衣袍静姿位置或顶点顺序变化");
        }
        finally
        {
            Release(neutral);
        }

        for (var clipIndex = 0; clipIndex < motionSha256.Count; clipIndex++)
        {
            var name = input.ReadString();
            if (!motionSha256.TryGetValue(name, out var fingerprint))
                throw new InvalidDataException("王蝉衣袍位移包包含未知动作 " + name);
            VerifyFingerprint(input, fingerprint, name + ".fbx");
            var frameCount = input.ReadInt32();
            if (frameCount < 2 || frameCount > 300)
                throw new InvalidDataException("王蝉衣袍动作帧数无效");
            var clip = new Clip { times = new float[frameCount], offsets = new Vector3[frameCount][] };
            for (var frame = 0; frame < frameCount; frame++)
            {
                var time = input.ReadSingle();
                if (!float.IsFinite(time) || (frame == 0 ? time != 0f : time <= clip.times[frame - 1]))
                    throw new InvalidDataException("王蝉衣袍动作的时间采样无效");
                clip.times[frame] = time;
                var offsets = new Vector3[vertexCount];
                for (var vertex = 0; vertex < vertexCount; vertex++)
                    offsets[vertex] = ReadPoint();
                clip.offsets[frame] = offsets;
            }
            clips.Add(name, clip);
        }
        if (input.BaseStream.Position != input.BaseStream.Length)
            throw new InvalidDataException("王蝉衣袍动作数据存在未读取内容");

        sourceVisible = source.enabled;
        mesh = new Mesh { name = "WangChan_00_motion", indexFormat = source.sharedMesh.indexFormat };
        mesh.MarkDynamic();
        display = new GameObject(mesh.name);
        display.transform.SetParent(source.transform, false);
        display.AddComponent<MeshFilter>().sharedMesh = mesh;
        var displayRenderer = display.AddComponent<MeshRenderer>();
        displayRenderer.sharedMaterials = source.sharedMaterials;
        displayRenderer.shadowCastingMode = source.shadowCastingMode;
        displayRenderer.receiveShadows = source.receiveShadows;
        display.layer = source.gameObject.layer;
        display.SetActive(false);

        Vector3 ReadPoint()
        {
            var point = new Vector3(input.ReadSingle(), input.ReadSingle(), input.ReadSingle());
            if (!float.IsFinite(point.x) || !float.IsFinite(point.y) || !float.IsFinite(point.z))
                throw new InvalidDataException("王蝉衣袍位移存在无效坐标");
            return point;
        }
    }

    static void VerifyFingerprint(BinaryReader input, string expected, string label)
    {
        var value = BitConverter.ToString(input.ReadBytes(32)).Replace("-", "");
        if (!string.Equals(value, expected, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("王蝉衣袍位移包指纹不符：" + label);
    }

    /// <summary>在更新人形 Animator 后，用匹配动作的原时刻更新显示网格。</summary>
    public Mesh Apply(string action, float seconds, float duration)
    {
        if (!clips.TryGetValue(action, out var clip) || !float.IsFinite(seconds) || !float.IsFinite(duration) ||
            Mathf.Abs(clip.times[^1] - duration) > .0001f)
            throw new ArgumentException("王蝉衣袍位移与当前动作不匹配", nameof(action));

        var time = Mathf.Clamp(seconds, 0f, clip.times[^1]);
        var found = Array.BinarySearch(clip.times, time);
        var next = found >= 0 ? found : ~found;
        var first = found >= 0 ? found : next - 1;
        var alpha = first == next ? 0f : Mathf.InverseLerp(clip.times[first], clip.times[next], time);
        var initial = clip.offsets[first];
        var final = clip.offsets[next];

        source.BakeMesh(mesh);
        if (!meshLayoutVerified)
        {
            var original = source.sharedMesh;
            if (mesh.subMeshCount != original.subMeshCount || mesh.vertexCount != original.vertexCount ||
                mesh.uv.Length != original.uv.Length)
                throw new InvalidOperationException("王蝉回放网格的三角面或衣袍贴图坐标缺失");
            for (var part = 0; part < mesh.subMeshCount; part++)
                if (mesh.GetIndexCount(part) != original.GetIndexCount(part))
                    throw new InvalidOperationException("王蝉回放网格的三角面数量变化");
            meshLayoutVerified = true;
        }
        mesh.GetVertices(points);
        var vectorToLocal = source.worldToLocalMatrix * character.localToWorldMatrix;
        for (var vertex = 0; vertex < points.Count; vertex++)
            points[vertex] += vectorToLocal.MultiplyVector(Vector3.LerpUnclamped(initial[vertex], final[vertex], alpha));
        mesh.SetVertices(points);
        mesh.RecalculateNormals();
        mesh.RecalculateTangents();
        mesh.RecalculateBounds();
        source.enabled = false;
        display.SetActive(true);
        return mesh;
    }

    public void Clear()
    {
        display.SetActive(false);
        source.enabled = sourceVisible;
    }

    public void Dispose()
    {
        Clear();
        Release(display);
        Release(mesh);
    }

    static void Release(UnityEngine.Object value)
    {
        if (Application.isPlaying)
            UnityEngine.Object.Destroy(value);
        else
            UnityEngine.Object.DestroyImmediate(value);
    }
}
