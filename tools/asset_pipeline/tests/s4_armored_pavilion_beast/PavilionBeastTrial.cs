using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class PavilionBeastTrial : MonoBehaviour
{
    [Serializable] public sealed class Input { public string[] files; public string[] sha256; public int[] bones; }
    [Serializable] public sealed class Report
    {
        public string status, unity, graphics, gpu, inputText, failure;
        public bool standalone, batchMode;
        public int width, height, renderedFrames;
        public Level[] levels;
    }
    [Serializable] public sealed class Level
    {
        public string name, sha256, mountHierarchy, bodyName, shaderName, albedoProperty;
        public int bones, bodyTriangles, pavilionTriangles, textureWidth, textureHeight;
        public bool detachable;
        public Motion[] motions;
        public Visibility[] visibility;
    }
    [Serializable] public sealed class Motion
    {
        public string clip;
        public int samples, fourFootSamples, floorContactSamples;
        public float trunkTravelM, trunkRotationDeg, pavilionTravelM, pavilionRotationDeg, vertexTravelM;
        public float attachDriftM, attachDriftDeg, saddleGapM, footDepthM, maxPavilionDimensionErrorM;
        public float[] footSweepsM;
    }
    [Serializable] public sealed class Visibility
    {
        public string file, clip, camera;
        public int animalPixels, pavilionPixels;
        public float normalizedTime;
    }

    public TextAsset inputs;
    public S4BeastActor[] actors;
    public Camera cameraView;
    const int Width = 1920, Height = 1080;
    const float Step = 1f / 60f;
    RenderTexture target;
    Texture2D image;
    string output;
    Mesh scratch;
    static readonly float[] MotionCaptures = { .35f, .54f, .245f };
    static readonly string[] Operation = { "run", "turn", "hit" };

    public static string Argument(string name)
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, name);
        if (index < 0 || index+1 == args.Length)
            throw new InvalidOperationException($"缺少参数 {name}。");
        return args[index+1];
    }

    IEnumerator Start()
    {
        Application.runInBackground = true;
        QualitySettings.vSyncCount = 0;
        output = Argument("-beastOutput");
        yield return null;
        var report = new Report
        {
            status = "FAIL", inputText = inputs.text, unity = Application.unityVersion,
            graphics = SystemInfo.graphicsDeviceType.ToString(), gpu = SystemInfo.graphicsDeviceName,
            standalone = !Application.isEditor, batchMode = Application.isBatchMode,
            width = Width, height = Height, levels = new Level[3],
        };
        try
        {
            Require(report.graphics == "Metal" && report.standalone && report.batchMode,
                "验收要求独立 Player 后台 Metal 设备。");
            target = new RenderTexture(Width, Height, 24, RenderTextureFormat.ARGB32);
            image = new Texture2D(Width, Height, TextureFormat.RGB24, false);
            scratch = new Mesh { name = "Baked quadruped sample" };
            Directory.CreateDirectory(output);
            var manifest = JsonUtility.FromJson<Input>(inputs.text);
            for (var index=0; index<actors.Length; index++)
                Review(actors[index], manifest, index, report);
            report.status = "PASS";
        }
        catch (Exception error)
        {
            report.failure = error.ToString();
            Debug.LogException(error);
        }
        finally
        {
            File.WriteAllText(Path.Combine(output,"unity-report.json"), JsonUtility.ToJson(report,true) + "\n");
            if (target)
                target.Release();
        }
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    void Review(S4BeastActor actor, Input manifest, int index, Report report)
    {
        actor.expectedBones = manifest.bones[index];
        actor.modelSha256 = manifest.sha256[index];
        actor.gameObject.SetActive(true);
        actor.Initialize();
        var transforms = actor.model.GetComponentsInChildren<Transform>();
        var socket = transforms.Single(node => node.name == "PavilionSocket");
        var pavilion = transforms.Single(node => node.name == "Pavilion");
        var mount = transforms.Single(node => node.name == "SaddleMount");
        Require(socket.parent == actor.MainBone && pavilion.IsChildOf(socket) && mount.parent == actor.MainBone,
                $"{actor.id} 驮亭和低鞍的骨骼父子关系错误。");
        Require(pavilion.childCount == 0 && !pavilion.GetComponent<SkinnedMeshRenderer>(),
                $"{actor.id} 的背亭须为独立刚性网格。");
        var pavilionMesh = pavilion.GetComponent<MeshFilter>().sharedMesh;
        var body = actor.Skins.Single();
        var material = body.sharedMaterial;
        var albedoProperty = material.HasProperty(GLTFast.Materials.MaterialProperty.BaseColorTexture)
            ? "baseColorTexture" : "_BaseMap";
        var texture = material.HasProperty(albedoProperty) ? material.GetTexture(albedoProperty) : null;
        var rest = SkinPoints(body);
        var soleIndices = SolePatches(rest, actor.transform);
        var row = new Level
        {
            name = actor.id, sha256 = actor.modelSha256, bodyName = body.name, bones = actor.Bones.Length,
            shaderName = material.shader.name, albedoProperty = albedoProperty,
            bodyTriangles = TriangleCount(body.sharedMesh), pavilionTriangles = TriangleCount(pavilionMesh),
            textureWidth = texture ? texture.width : 0, textureHeight = texture ? texture.height : 0,
            mountHierarchy = $"{actor.MainBone.name}/{socket.name}/{pavilion.name}",
            motions = new Motion[Operation.Length], visibility = new Visibility[Operation.Length*2 + 3],
        };
        report.levels[index] = row;
        Require(row.textureWidth == 4096 && row.textureHeight == 4096, $"{actor.id} 兽体底色导入后缺少完整 4K。");
        var localAtRest = socket.InverseTransformPoint(pavilion.position);
        var rotationAtRest = Quaternion.Inverse(socket.rotation)*pavilion.rotation;
        var mountAtRest = mount.InverseTransformPoint(pavilion.position);
        var rigidPoints = new[] { pavilionMesh.bounds.min, pavilionMesh.bounds.max };
        float restSpan = Vector3.Distance(pavilion.TransformPoint(rigidPoints[0]), pavilion.TransformPoint(rigidPoints[1]));
        row.visibility[6] = CapturePair(actor,pavilion,"rest","front",0,report);
        row.visibility[7] = CapturePair(actor,pavilion,"rest","rear",0,report);
        pavilion.SetParent(null,true);
        row.detachable = !pavilion.IsChildOf(actor.transform) && mount.IsChildOf(actor.MainBone) && body.enabled;
        pavilion.SetParent(socket,true);
        Require(row.detachable, $"{actor.id} 无法独立拆装背亭。");
        row.visibility[8] = CapturePair(actor,pavilion,"pavilion","close",0,report);
        for (var action=0; action<Operation.Length; action++)
        {
            actor.transform.position = Vector3.zero;
            actor.Play(action);
            actor.SampleEmbedded(0);
            var trunkPosition = actor.MainBone.position;
            var trunkRotation = actor.MainBone.rotation;
            var pavilionPosition = pavilion.position;
            var pavilionRotation = pavilion.rotation;
            var motion = new Motion { clip = Operation[action], footSweepsM = new float[4] };
            row.motions[action] = motion;
            var frames = Mathf.CeilToInt(actor.MotionLength / Step);
            var min = Enumerable.Repeat(float.PositiveInfinity, 4).ToArray();
            var max = Enumerable.Repeat(float.NegativeInfinity, 4).ToArray();
            for (var frame=0; frame<=frames; frame++)
            {
                var time = Mathf.Min(actor.MotionLength, frame*Step);
                actor.transform.position = action == 0 ? Vector3.forward * (time*.601f) : Vector3.zero;
                actor.SampleEmbedded(time);
                ++motion.samples;
                motion.trunkTravelM = Mathf.Max(motion.trunkTravelM, Vector3.Distance(trunkPosition, actor.MainBone.position));
                motion.trunkRotationDeg = Mathf.Max(motion.trunkRotationDeg, Quaternion.Angle(trunkRotation, actor.MainBone.rotation));
                motion.pavilionTravelM = Mathf.Max(motion.pavilionTravelM, Vector3.Distance(pavilionPosition, pavilion.position));
                motion.pavilionRotationDeg = Mathf.Max(motion.pavilionRotationDeg, Quaternion.Angle(pavilionRotation, pavilion.rotation));
                motion.attachDriftM = Mathf.Max(motion.attachDriftM, Vector3.Distance(localAtRest, socket.InverseTransformPoint(pavilion.position)));
                motion.attachDriftDeg = Mathf.Max(motion.attachDriftDeg, Quaternion.Angle(rotationAtRest, Quaternion.Inverse(socket.rotation)*pavilion.rotation));
                motion.saddleGapM = Mathf.Max(motion.saddleGapM, Vector3.Distance(mountAtRest, mount.InverseTransformPoint(pavilion.position)));
                motion.maxPavilionDimensionErrorM = Mathf.Max(motion.maxPavilionDimensionErrorM,
                    Mathf.Abs(restSpan - Vector3.Distance(pavilion.TransformPoint(rigidPoints[0]), pavilion.TransformPoint(rigidPoints[1]))));
                var sampled = SkinPoints(body);
                for (var v=0; v<sampled.Length; v+=4)
                    motion.vertexTravelM = Mathf.Max(motion.vertexTravelM, Vector3.Distance(sampled[v], rest[v]));
                var lifts = soleIndices.Select(sole => sole.Min(v=>sampled[v].y)).ToArray();
                ++motion.fourFootSamples;
                if (lifts.Any(height => height <= .045f))
                    ++motion.floorContactSamples;
                motion.footDepthM = Mathf.Max(motion.footDepthM, -lifts.Min());
                for (var foot=0;foot<lifts.Length;foot++)
                {
                    min[foot] = Mathf.Min(min[foot], lifts[foot]);
                    max[foot] = Mathf.Max(max[foot], lifts[foot]);
                    motion.footSweepsM[foot] = max[foot]-min[foot];
                }
            }
            actor.transform.position = Vector3.zero;
            var phase = MotionCaptures[action];
            actor.SampleEmbedded(actor.MotionLength*phase);
            row.visibility[action*2] = CapturePair(actor,pavilion,Operation[action],"front",phase,report);
            row.visibility[action*2+1] = CapturePair(actor,pavilion,Operation[action],"rear",phase,report);
            Debug.Log($"{actor.id} {motion.clip} 骨与鞍：{motion.pavilionTravelM:F4} m, {motion.attachDriftM:F6} m, 脚底最大下探 {motion.footDepthM:F4} m。");
            Require(motion.samples >= 45 && motion.vertexTravelM > .12f && motion.pavilionTravelM > .06f && motion.pavilionRotationDeg > 2,
                $"{actor.id} {motion.clip} 的动作或挂件没有实质运动。");
            Require(motion.attachDriftM <= .001f && motion.attachDriftDeg <= .05f && motion.saddleGapM <= .001f && motion.maxPavilionDimensionErrorM <= .001f,
                $"{actor.id} {motion.clip} 亭架松脱或变形。");
            Require(motion.footDepthM <= .035f && motion.floorContactSamples == motion.samples,
                $"{actor.id} {motion.clip} 接地超过 3.5 厘米或出现全部脚悬空。");
            if (action == 0)
                Require(motion.footSweepsM.All(span => span >= .12f), $"{actor.id} 跑动未见四足逐个起落。");
            if (action == 1)
                Require(motion.trunkRotationDeg >= 24, $"{actor.id} 没有完成转身。");
        }
        actor.Freeze();
        actor.gameObject.SetActive(false);
    }

    Vector3[] SkinPoints(SkinnedMeshRenderer body)
    {
        body.BakeMesh(scratch);
        var points = scratch.vertices;
        for (var i=0;i<points.Length;i++)
            points[i]=body.transform.TransformPoint(points[i]);
        return points;
    }

    static int[][] SolePatches(Vector3[] rest, Transform actor)
    {
        var local=rest.Select(actor.InverseTransformPoint).ToArray();
        var result = new List<int[]>();
        foreach (bool front in new[] { true,false })
        foreach (int side in new[] { -1,1 })
        {
            var indices = Enumerable.Range(0,local.Length).Where(v=> side*local[v].x>.52f && (front ? local[v].z>.9f : local[v].z<-.48f)).ToArray();
            Require(indices.Length > 0, "脚底所在象限没有顶点。");
            var height = indices.Min(v=>local[v].y);
            var sole = indices.Where(v=>local[v].y<height+.055f).ToArray();
            Require(height >= -.008f && height <= .06f && sole.Length >= 4, $"四足其中一脚缺少近地鞋底：{height:F4} 米。");
            result.Add(sole);
        }
        return result.ToArray();
    }

    Visibility CapturePair(S4BeastActor actor, Transform pavilion, string clip, string view, float phase, Report report)
    {
        var point = actor.transform.position + (view == "close" ? new Vector3(0,4.5f,1.20f) : new Vector3(0,2.78f,.25f));
        var distance = view == "rear" ? new Vector3(-10,5.4f,-8.8f) : new Vector3(9.5f,4.3f,5.2f);
        cameraView.transform.position = point + distance;
        cameraView.transform.LookAt(point);
        cameraView.orthographicSize = view == "close" ? 1.82f : 3.64f + (actor.id[3]-'0')*.63f;
        var file = $"{actor.id}-{clip}-{view}.png";
        var original = Capture(Path.Combine(output,file));
        report.renderedFrames++;
        pavilion.gameObject.SetActive(false);
        var without = Capture(Path.Combine(output,$"{actor.id}-{clip}-{view}-without-pavilion.png"));
        report.renderedFrames++;
        pavilion.gameObject.SetActive(true);
        var renderers = actor.GetComponentsInChildren<Renderer>().Where(renderer => renderer.enabled).ToArray();
        foreach (var renderer in renderers)
            renderer.enabled = false;
        var empty = Capture(null);
        foreach (var renderer in renderers)
            renderer.enabled = true;
        report.renderedFrames++;
        var result = new Visibility { file=file, clip=clip, camera=view, normalizedTime=phase,
                                     animalPixels=Difference(without,empty), pavilionPixels=Difference(original,without) };
        Require(result.animalPixels >= 7500 && result.pavilionPixels >= 1900,
            $"{actor.id} {clip} {view} 兽体或亭架不可见：{result.animalPixels}/{result.pavilionPixels} 像素。");
        return result;
    }

    Color32[] Capture(string filename)
    {
        var previous = RenderTexture.active;
        try
        {
            RenderPipeline.SubmitRenderRequest(cameraView, new RenderPipeline.StandardRequest { destination=target });
            RenderTexture.active = target;
            image.ReadPixels(new Rect(0,0,Width,Height),0,0);
            if (filename != null)
                File.WriteAllBytes(filename,image.EncodeToPNG());
            return image.GetPixels32();
        }
        finally { RenderTexture.active = previous; }
    }

    static int Difference(Color32[] a, Color32[] b)
    {
        var pixels=0;
        for (var i=0;i<a.Length;i++)
            if (Mathf.Abs(a[i].r-b[i].r)+Mathf.Abs(a[i].g-b[i].g)+Mathf.Abs(a[i].b-b[i].b) >= 31)
                pixels++;
        return pixels;
    }

    static int TriangleCount(Mesh mesh) => Enumerable.Range(0,mesh.subMeshCount).Sum(index => (int)mesh.GetIndexCount(index)/3);
    static void Require(bool valid, string description)
    {
        if (!valid)
            throw new InvalidOperationException(description);
    }
}
