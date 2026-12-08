using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class CrowPerchTrial : MonoBehaviour
{
    [Serializable]
    public sealed class Crow
    {
        public GameObject model;
        public SkinnedMeshRenderer mesh;
        public AnimationClip[] clips;
    }

    [Serializable]
    sealed class Report
    {
        public string status = "FAIL";
        public string error;
        public string graphics;
        public bool standalone;
        public string inputs;
        public List<Row> rows = new();
    }

    [Serializable]
    sealed class Row
    {
        public int lod;
        public string surface;
        public int bones;
        public int samples;
        public int contactProbes;
        public float poseJoinM;
        public float firstContactSeconds = -1;
        public float maximumPenetrationM;
        public float lockedTipDriftM;
        public float lastLeftPadM;
        public float lastRightPadM;
        public float contactGeometryErrorM;
        public float curlPercent;
        public float frontToeCurlDropM;
        public int magentaPixels;
        public bool pass;
    }

    public Camera cameraView;
    public TextAsset contract;
    public Crow[] crows;
    public MeshCollider[] surfaces;
    readonly List<Vector3> buffer = new();
    Mesh scratch;
    const float BranchRadius = .247f;
    const float BranchCenterY = -.607f;
    const float Height = -.36f;
    const float ContactThreshold = .002f;
    static readonly float Rise = Mathf.Tan(12 * Mathf.Deg2Rad);

    IEnumerator Start()
    {
        var args = Environment.GetCommandLineArgs();
        var flag = Array.IndexOf(args, "-crowPerchOutput");
        if (flag == -1 || flag + 1 >= args.Length)
        {
            surfaces[0].transform.root.gameObject.SetActive(true);
            crows[0].model.SetActive(true);
            PositionCamera(false, false);
            crows[0].clips[2].SampleAnimation(crows[0].model, 1.2f);
            yield break;
        }
        var output = args[flag + 1];
        Directory.CreateDirectory(output);
        var report = new Report
        {
            standalone = !Application.isEditor, graphics = SystemInfo.graphicsDeviceType.ToString(), inputs = contract.text
        };
        scratch = new Mesh();
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = 90;
        for (var lod = 0; lod < crows.Length && string.IsNullOrEmpty(report.error); lod++)
        {
            for (var surface = 0; surface < surfaces.Length && string.IsNullOrEmpty(report.error); surface++)
            {
                using var steps = Measure(lod, surface, report, output);
                while (string.IsNullOrEmpty(report.error))
                {
                    try
                    {
                        if (!steps.MoveNext())
                            break;
                    }
                    catch (Exception error)
                    {
                        report.error = error.ToString();
                        break;
                    }
                    yield return steps.Current;
                }
            }
        }
        if (report.standalone && report.graphics == "Metal" && report.rows.Count == 6 && report.rows.All(row => row.pass))
            report.status = "PASS";
        File.WriteAllText(Path.Combine(output, "unity-perch-report.json"), JsonUtility.ToJson(report, true));
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    IEnumerator<WaitForEndOfFrame> Measure(int lod, int surface, Report report, string output)
    {
        var branch = surface == 0;
        var row = new Row { lod = lod, surface = branch ? "branch" : "slope", bones = crows[lod].mesh.bones.Length };
        report.rows.Add(row);
        var crow = crows[lod];
        var collider = surfaces[surface];
        var support = collider.transform.root.gameObject;
        crow.model.SetActive(true);
        support.SetActive(true);
        Physics.SyncTransforms();
        var clip = crow.clips[surface + 2];
        PositionCamera(!branch, false);
        for (var i = 0; i < 93; i++)
        {
            crow.clips[1].SampleAnimation(crow.model, (crow.clips[1].length - .00001f) * i / 92f);
            if (i % 2 == 0)
                yield return new WaitForEndOfFrame();
        }
        var end = Bake(crow);
        clip.SampleAnimation(crow.model, 0f);
        var rest = Bake(crow);
        row.poseJoinM = rest.Zip(end, Vector3.Distance).Max();
        var pads = Enumerable.Range(0, rest.Length).Where(index => rest[index].y < .125f && Mathf.Abs(rest[index].x) > .03f).ToArray();
        var tips = pads.Where(index => rest[index].z > .18f || rest[index].z < -.198f).ToArray();
        var picked = pads.ToHashSet();
        var faces = scratch.triangles;
        var triangles = new List<(int a, int b, int c)>();
        for (var tri = 0; tri < faces.Length; tri += 3)
        {
            var (a, b, c) = (faces[tri], faces[tri + 1], faces[tri + 2]);
            if (picked.Contains(a) && picked.Contains(b) && picked.Contains(c)
                && rest[a].x * rest[b].x > 0 && rest[a].x * rest[c].x > 0)
                triangles.Add((a, b, c));
        }
        Require(triangles.Count > 100, $"LOD{lod} 缺少脚爪的面探针");
        row.contactProbes = pads.Length + 4 * triangles.Count;
        Require(pads.Length > 200 && tips.Length > 60, $"LOD{lod} 缺少经蒙皮后的脚爪网格探针");
        Vector3[] initialLocked = null;
        var blendShape = crow.mesh.sharedMesh.GetBlendShapeIndex("PerchCurl");
        for (var i = 0; i <= 108; i++)
        {
            var seconds = i / 90f;
            clip.SampleAnimation(crow.model, seconds);
            var points = Bake(crow);
            var left = float.PositiveInfinity;
            var right = float.PositiveInfinity;
            var leftProbe = Vector3.zero;
            var rightProbe = Vector3.zero;
            void Probe(Vector3 point, bool leftSide)
            {
                var clearance = Distance(point, branch);
                if (leftSide)
                {
                    if (clearance < left)
                    {
                        left = clearance;
                        leftProbe = point;
                    }
                }
                else if (clearance < right)
                {
                    right = clearance;
                    rightProbe = point;
                }
            }
            foreach (var index in pads)
                Probe(points[index], rest[index].x < 0);
            foreach (var (a, b, c) in triangles)
            {
                var leftSide = rest[a].x < 0;
                Probe((points[a] + points[b]) * .5f, leftSide);
                Probe((points[b] + points[c]) * .5f, leftSide);
                Probe((points[c] + points[a]) * .5f, leftSide);
                Probe((points[a] + points[b] + points[c]) / 3f, leftSide);
            }
            row.samples++;
            row.maximumPenetrationM = Mathf.Max(row.maximumPenetrationM, -left, -right);
            if (row.firstContactSeconds < 0 && Mathf.Max(left, right) < ContactThreshold)
                row.firstContactSeconds = seconds;
            if (seconds >= .79f)
            {
                initialLocked ??= tips.Select(index => points[index]).ToArray();
                for (var tip = 0; tip < tips.Length; tip++)
                    row.lockedTipDriftM = Mathf.Max(row.lockedTipDriftM, Vector3.Distance(initialLocked[tip], points[tips[tip]]));
                row.contactGeometryErrorM = Mathf.Max(row.contactGeometryErrorM,
                    ColliderError(collider, leftProbe, left, branch), ColliderError(collider, rightProbe, right, branch));
            }
            if (i == 0 || i == 51 || i == 69 || i == 108)
            {
                PositionCamera(!branch, i == 108);
                row.magentaPixels = Mathf.Max(row.magentaPixels, Capture(output, $"LOD{lod}-{row.surface}-{i:000}.png"));
                PositionCamera(!branch, false);
            }
            if (i == 108)
            {
                row.lastLeftPadM = left;
                row.lastRightPadM = right;
                var fullWeight = crow.mesh.sharedMesh.GetBlendShapeFrameWeight(blendShape, 0);
                row.curlPercent = crow.mesh.GetBlendShapeWeight(blendShape) / fullWeight * 100;
                var curledFloor = tips.Where(index => rest[index].z > .18f).Min(index => points[index].y);
                crow.mesh.SetBlendShapeWeight(blendShape, 0);
                var straight = Bake(crow);
                row.frontToeCurlDropM = tips.Where(index => rest[index].z > .18f).Min(index => straight[index].y) - curledFloor;
            }
            if (i % 2 == 0)
                yield return new WaitForEndOfFrame();
        }
        row.pass = row.bones == 15 && row.samples == 109 && row.poseJoinM < .001f
            && row.firstContactSeconds is >= .48f and <= .92f && row.maximumPenetrationM < .006f
            && Mathf.Abs(row.lastLeftPadM) < .006f && Mathf.Abs(row.lastRightPadM) < .006f
            && row.lockedTipDriftM < .004f && row.contactGeometryErrorM < .002f && row.magentaPixels < 15
            && (branch ? row.curlPercent > 95 && row.frontToeCurlDropM > .05f : row.curlPercent < 1);
        crow.model.SetActive(false);
        support.SetActive(false);
    }

    Vector3[] Bake(Crow crow)
    {
        crow.mesh.BakeMesh(scratch);
        scratch.GetVertices(buffer);
        var space = crow.mesh.transform.localToWorldMatrix;
        return buffer.Select(space.MultiplyPoint3x4).ToArray();
    }

    static float Distance(Vector3 point, bool branch) => branch
        ? new Vector2(point.y - BranchCenterY, point.z).magnitude - BranchRadius
        : (point.y - Height - point.z * Rise) / Mathf.Sqrt(1 + Rise * Rise);

    static float ColliderError(MeshCollider collider, Vector3 probe, float expected, bool branch)
    {
        var outward = branch ? new Vector3(0f, probe.y - BranchCenterY, probe.z).normalized
            : new Vector3(0, 1, -Rise).normalized;
        const float length = .12f;
        if (!collider.Raycast(new Ray(probe + outward * length, -outward), out var hit, length + .025f))
            throw new InvalidOperationException($"导入表面没有命中当前趾尖 {probe}");
        return Mathf.Abs(hit.distance - length - expected);
    }

    void PositionCamera(bool slope, bool feet)
    {
        var target = feet ? new Vector3(0, -.265f, .015f) : new Vector3(0, .22f, -.06f);
        cameraView.orthographicSize = feet ? .36f : 1.32f;
        var vantage = feet ? new Vector3(2.8f, .73f, .40f) : new Vector3(2.35f, 1.65f, 3.6f);
        if (slope && feet)
            vantage.z = 1.25f;
        cameraView.transform.position = target + vantage;
        cameraView.transform.LookAt(target);
    }

    int Capture(string folder, string filename)
    {
        var render = new RenderTexture(1280, 720, 24, RenderTextureFormat.ARGB32);
        var image = new Texture2D(render.width, render.height, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        try
        {
            RenderPipeline.SubmitRenderRequest(cameraView, new RenderPipeline.StandardRequest { destination = render });
            RenderTexture.active = render;
            image.ReadPixels(new Rect(0, 0, render.width, render.height), 0, 0);
            File.WriteAllBytes(Path.Combine(folder, filename), image.EncodeToPNG());
            return image.GetPixels32().Count(pixel => pixel.r >= 245 && pixel.b >= 245 && pixel.g <= 9);
        }
        finally
        {
            RenderTexture.active = previous;
            render.Release();
            Destroy(render);
            Destroy(image);
        }
    }

    static void Require(bool condition, string description)
    {
        if (!condition)
            throw new InvalidOperationException(description);
    }
}
