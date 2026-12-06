using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

static class S0MoJiaoEvidence
{
    const int FrameRate = 12;
    const int FrameCount = 25;
    const int EvidenceLayer = 29;
    static readonly (string name, Vector3 direction)[] Views = {
        ("front", new Vector3(.04f, .18f, 1f)),
        ("side", new Vector3(1f, .18f, .05f)),
        ("high", new Vector3(.13f, .94f, -.33f)),
    };

    [Serializable]
    internal sealed class Result
    {
        public string status;
        public string contractPath;
        public string modelSha256;
        public int chainBones;
        public float restErrorMetres;
        public string[] views = Views.Select(view => view.name).ToArray();
        public int framesPerView = FrameCount;
        public int framesPerSecond = FrameRate;
        public string renderedGeometry = "UNITY_SKIN_BAKED_PER_FRAME";
        public Sequence[] sequences;
    }

    [Serializable]
    internal sealed class Sequence
    {
        public string pose;
        public string status;
        public float endpointErrorMetres;
        public float maxJointTravelMetres;
        public float maxMeshTravelMetres;
        public float maxAnchorDriftMetres;
        public Sample[] samples;
    }

    [Serializable]
    internal sealed class Sample
    {
        public float seconds;
        public float blend;
        public Vector3 tail;
        public Vector3 anchor;
        public Vector3 head;
    }

    internal static Result Validate(Transform actor, string modelPath, string contractPath,
        out S0MoJiaoMotion motion, out TextAsset runtimeContract)
    {
        runtimeContract = null;
        var contract = AssetDatabase.LoadAssetAtPath<TextAsset>(contractPath);
        var status = S0MoJiaoMotion.Prepare(actor, contract, out motion);
        var result = new Result { status = status, contractPath = File.Exists(contractPath) ? contractPath : "" };
        if (status is "READY" or "CONTRACT_MISSING" or "CONTRACT_INVALID")
            result.chainBones = S0MoJiaoMotion.ChainLength;
        if (status != "READY")
            return result;

        using var modelStream = File.OpenRead(modelPath);
        using var sha = SHA256.Create();
        result.modelSha256 = BitConverter.ToString(sha.ComputeHash(modelStream)).Replace("-", "").ToLowerInvariant();
        var expected = JsonUtility.FromJson<S0MoJiaoMotion.DriverContract>(contract.text).model_sha256;
        if (!string.Equals(expected, result.modelSha256, StringComparison.OrdinalIgnoreCase))
        {
            result.status = "SOURCE_HASH_MISMATCH";
            motion = null;
            return result;
        }

        result.restErrorMetres = motion.RestError();
        if (!S0MoJiaoMotion.MatchesBlender(result.restErrorMetres))
        {
            result.status = "REST_LANDMARK_MISMATCH";
            motion = null;
            return result;
        }

        var sequences = new List<Sequence>();
        foreach (var pose in motion.Poses)
        {
            motion.Apply(pose, 1f);
            var error = motion.PoseError(pose);
            sequences.Add(new Sequence {
                pose = pose.name, endpointErrorMetres = error,
                status = S0MoJiaoMotion.MatchesBlender(error) ? "ALIGNED" : "ENDPOINT_MISMATCH",
            });
        }
        motion.Restore();
        result.sequences = sequences.ToArray();
        if (result.sequences.Any(sequence => sequence.status != "ALIGNED"))
        {
            result.status = "ENDPOINT_MISMATCH";
            motion = null;
            return result;
        }

        runtimeContract = contract;
        return result;
    }

    internal static void Capture(Result result, S0MoJiaoMotion motion, Transform actor,
        string output, List<string> screenshots)
    {
        if (motion == null)
            return;
        var cameras = Views.Select(view => S0UnityLab.MakeCamera(view.name, Vector3.one, Vector3.zero)).ToArray();
        var skins = actor.GetComponentsInChildren<SkinnedMeshRenderer>().Where(skin => skin.sharedMesh).ToArray();
        var neutralJoints = motion.JointPositions;
        var snapshots = skins.Select(skin => new SkinSnapshot(skin, EvidenceLayer)).ToArray();
        foreach (var camera in cameras)
        {
            camera.enabled = false;
            camera.cullingMask = 1 << EvidenceLayer;
        }

        try
        {
            for (var poseIndex = 0; poseIndex < motion.Poses.Length; poseIndex++)
            {
                var sequence = result.sequences[poseIndex];
                var pose = motion.Poses[poseIndex];
                sequence.samples = new Sample[FrameCount];
                var bounds = BakeBounds(snapshots);
                for (var frame = 1; frame <= FrameCount / 2; frame++)
                {
                    motion.Apply(pose, S0MoJiaoMotion.Amplitude((float)frame / FrameRate));
                    bounds.Encapsulate(BakeBounds(snapshots));
                }
                for (var view = 0; view < Views.Length; view++)
                    FrameEvidence(cameras[view], bounds, Views[view].direction);

                for (var frame = 0; frame < FrameCount; frame++)
                {
                    var seconds = (float)frame / FrameRate;
                    var blend = S0MoJiaoMotion.Amplitude(seconds);
                    motion.Apply(pose, blend);
                    var actualJoints = motion.JointPositions;
                    sequence.maxAnchorDriftMetres = Mathf.Max(sequence.maxAnchorDriftMetres, Vector3.Distance(neutralJoints[1], actualJoints[1]));
                    for (var i = 0; i < actualJoints.Length; i++)
                        sequence.maxJointTravelMetres = Mathf.Max(sequence.maxJointTravelMetres, Vector3.Distance(neutralJoints[i], actualJoints[i]));
                    sequence.samples[frame] = new Sample {
                        seconds = seconds, blend = blend, tail = actualJoints[0], anchor = actualJoints[1], head = actualJoints[2],
                    };
                    foreach (var snapshot in snapshots)
                        sequence.maxMeshTravelMetres = Mathf.Max(sequence.maxMeshTravelMetres, snapshot.BakeTravel());
                    for (var view = 0; view < Views.Length; view++)
                        screenshots.Add(S0UnityLab.Capture(cameras[view],
                            $"15-mojiao-{pose.name}-{Views[view].name}-{frame:000}", output, 640, 360));
                }

                sequence.status = sequence.maxJointTravelMetres > .01f && sequence.maxMeshTravelMetres > .01f &&
                    S0MoJiaoMotion.MatchesBlender(sequence.maxAnchorDriftMetres) ? "SAMPLED" : "MOTION_NOT_OBSERVED";
                motion.Restore();
            }
            result.status = result.sequences.All(sequence => sequence.status == "SAMPLED") ? "SAMPLED" : "MOTION_NOT_OBSERVED";
        }
        finally
        {
            motion.Restore();
            foreach (var snapshot in snapshots)
                snapshot.Dispose();
            foreach (var camera in cameras)
                UnityEngine.Object.DestroyImmediate(camera.gameObject);
        }
    }

    static Bounds BakeBounds(SkinSnapshot[] snapshots)
    {
        var bounds = snapshots[0].BakeBounds();
        foreach (var snapshot in snapshots.Skip(1))
            bounds.Encapsulate(snapshot.BakeBounds());
        return bounds;
    }

    internal static string CaptureActorPose(Transform actor, Camera camera, string name, string output,
        int width = 1280, int height = 720)
    {
        var snapshots = actor.GetComponentsInChildren<SkinnedMeshRenderer>().Where(skin => skin.sharedMesh)
            .Select(skin => new SkinSnapshot(skin, skin.gameObject.layer)).ToArray();
        try
        {
            return S0UnityLab.Capture(camera, name, output, width, height);
        }
        finally
        {
            foreach (var snapshot in snapshots)
                snapshot.Dispose();
        }
    }

    static void FrameEvidence(Camera camera, Bounds bounds, Vector3 direction)
    {
        camera.orthographic = true;
        camera.transform.position = bounds.center + direction.normalized * (bounds.size.magnitude + 2f);
        camera.transform.LookAt(bounds.center);
        var right = camera.transform.right;
        var up = camera.transform.up;
        var extents = bounds.extents;
        var halfWidth = Mathf.Abs(right.x) * extents.x + Mathf.Abs(right.y) * extents.y + Mathf.Abs(right.z) * extents.z;
        var halfHeight = Mathf.Abs(up.x) * extents.x + Mathf.Abs(up.y) * extents.y + Mathf.Abs(up.z) * extents.z;
        camera.orthographicSize = Mathf.Max(halfHeight, halfWidth / camera.aspect) * 1.14f;
    }

    sealed class SkinSnapshot : IDisposable
    {
        readonly SkinnedMeshRenderer source;
        readonly GameObject specimen;
        readonly Mesh mesh;
        readonly Vector3[] rest;
        readonly bool sourceWasHidden;

        internal SkinSnapshot(SkinnedMeshRenderer skin, int layer)
        {
            source = skin;
            mesh = new Mesh();
            mesh.MarkDynamic();
            // 批处理 RenderRequest 可复用上一帧的 GPU 骨矩阵。逐帧渲染刚由 Unity 蒙皮烘焙的同一网格。
            specimen = new GameObject(skin.name + " 验收蒙皮快照") { layer = layer };
            specimen.transform.SetParent(skin.transform, false);
            specimen.AddComponent<MeshFilter>().sharedMesh = mesh;
            specimen.AddComponent<MeshRenderer>().sharedMaterials = skin.sharedMaterials;
            rest = BakeVertices();
            sourceWasHidden = source.forceRenderingOff;
            source.forceRenderingOff = true;
        }

        internal Bounds BakeBounds()
        {
            var vertices = BakeVertices();
            var bounds = new Bounds(vertices[0], Vector3.zero);
            foreach (var vertex in vertices)
                bounds.Encapsulate(vertex);
            return bounds;
        }

        internal float BakeTravel()
        {
            var vertices = BakeVertices();
            var maxSquared = 0f;
            for (var index = 0; index < vertices.Length; index += Math.Max(1, vertices.Length / 3000))
                maxSquared = Mathf.Max(maxSquared, (rest[index] - vertices[index]).sqrMagnitude);
            return Mathf.Sqrt(maxSquared);
        }

        Vector3[] BakeVertices()
        {
            source.BakeMesh(mesh);
            var vertices = mesh.vertices;
            var transform = source.localToWorldMatrix;
            for (var index = 0; index < vertices.Length; index++)
                vertices[index] = transform.MultiplyPoint3x4(vertices[index]);
            return vertices;
        }

        public void Dispose()
        {
            source.forceRenderingOff = sourceWasHidden;
            UnityEngine.Object.DestroyImmediate(specimen);
            UnityEngine.Object.DestroyImmediate(mesh);
        }
    }
}
