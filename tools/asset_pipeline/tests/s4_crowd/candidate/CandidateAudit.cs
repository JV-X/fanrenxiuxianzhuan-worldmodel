using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;

public sealed class CandidateAudit : MonoBehaviour
{
    [Serializable] public sealed class Input
    {
        public string asset, sourceSha256;
        public int triangles;
        public Transform actor;
        public Animator body;
        public SkinnedMeshRenderer skin;
        public SkinnedMeshRenderer robe;
    }

    [Serializable] public sealed class MotionInput
    {
        public string action, sourceSha256;
        public AnimationClip clip;
    }

    [Serializable] public sealed class MotionReceipt
    {
        public string action, sourceSha256;
    }

    [Serializable] public sealed class Manifest
    {
        public string handoffSha256;
        public Input[] levels;
        public MotionInput[] motions;
    }

    [Serializable] public sealed class Frame
    {
        public int sample, leftPairs, rightPairs, newLeftPairs, newRightPairs;
        public int frontNewPairs, rearNewPairs, sideNewPairs;
        public float timeSeconds, evaluatedSeconds, soleGroundM;
    }

    [Serializable] public sealed class MotionResult
    {
        public string action, screenshot;
        public string frontScreenshot, rearScreenshot;
        public int samples, contactSamples, newContactFrames, leftNewContactFrames, rightNewContactFrames;
        public int penetratedFrames, airborneFrames, hoverFrames, visiblePixels, magentaPixels, worstContactSample;
        public int frontScreenshotSample, rearScreenshotSample;
        public float minimumSoleM = float.MaxValue, firstSoleM, lastSoleM, maximumShoeTravelM, travelM;
        public float sourceDuration;
        public bool slopePassed, contactPassed;
        public List<Frame> frames = new();
    }

    [Serializable] public sealed class LevelResult
    {
        public string asset, sourceSha256;
        public string clothSource;
        public int triangles, skirtTriangles, leftLegTriangles, rightLegTriangles, restLeftPairs, restRightPairs;
        public MotionResult[] motions;
    }

    [Serializable] public sealed class Result
    {
        public string unity, graphics, handoffSha256, error;
        public bool standalone, passed;
        public MotionReceipt[] motionInputs;
        public List<LevelResult> levels = new();
    }

    public Manifest inputs;
    public Camera preview;
    public Material groundMaterial;
    const int EvidenceLayer = 28;

    IEnumerator Start()
    {
        Application.runInBackground = true;
        var args = Environment.GetCommandLineArgs();
        int flag = Array.IndexOf(args, "-s4CandidateReport");
        if (flag < 0 || flag + 1 >= args.Length)
            yield break;
        // 一个正常呈现帧后再离屏取景，避免首帧管线还未准备好。
        yield return new WaitForEndOfFrame();
        var result = Run(inputs, args[flag + 1], Capture);
        Application.Quit(result.passed ? 0 : 1);
    }

    public static Result Run(Manifest inputs, string report,
        Action<Input, MotionResult, Collider, string, string> capture = null)
    {
        var directory = Path.GetDirectoryName(report);
        Directory.CreateDirectory(directory);
        var result = new Result {
            unity = Application.unityVersion, graphics = SystemInfo.graphicsDeviceType.ToString(),
            standalone = !Application.isEditor, handoffSha256 = inputs.handoffSha256,
            motionInputs = inputs.motions.Select(motion => new MotionReceipt {
                action = motion.action, sourceSha256 = motion.sourceSha256
            }).ToArray()
        };
        try
        {
            foreach (var input in inputs.levels)
            {
                input.actor.gameObject.SetActive(true);
                try { result.levels.Add(Measure(input, inputs.motions, directory, capture)); }
                finally { input.actor.gameObject.SetActive(false); }
            }
            result.passed = result.levels.Count == 3 && result.levels.All(level => level.motions.All(motion =>
                motion.slopePassed && motion.contactPassed &&
                (capture == null || motion.visiblePixels > 2000 && motion.magentaPixels < 15)));
        }
        catch (Exception error)
        {
            result.error = error.ToString();
        }
        File.WriteAllText(report, JsonUtility.ToJson(result, true) + "\n");
        return result;
    }

    static LevelResult Measure(Input input, MotionInput[] motions, string output,
        Action<Input, MotionResult, Collider, string, string> capture)
    {
        var actor = input.actor;
        var body = input.body;
        var scratch = new Mesh();
        var ramp = GameObject.CreatePrimitive(PrimitiveType.Cube);
        ramp.name = "13 degree trial";
        ramp.transform.localScale = new Vector3(10, .32f, 10);
        ramp.transform.rotation = Quaternion.Euler(-13, 0, 0);
        ramp.transform.position = ramp.transform.up * -.16f;
        var ground = ramp.GetComponent<Collider>();
        var start = actor.position;
        var bind = CrowdMotionCheck.BindPose(body);
        try
        {
            Physics.SyncTransforms();
            bind();
            var sole = new CrowdClothProbe.FootSamples(body, input.skin, scratch);
            var contacts = new CandidateContacts(input.skin, input.robe, body, scratch);
            return new LevelResult {
                asset = input.asset, sourceSha256 = input.sourceSha256, triangles = input.triangles,
                clothSource = input.robe ? input.robe.name : input.skin.name,
                skirtTriangles = contacts.SkirtCount, leftLegTriangles = contacts.LeftLegCount,
                rightLegTriangles = contacts.RightLegCount,
                restLeftPairs = contacts.restCount.left, restRightPairs = contacts.restCount.right,
                motions = motions.Select(motion => MeasureMotion(input, motion, output, ground, sole, contacts, bind, capture)).ToArray()
            };
        }
        finally
        {
            actor.position = start;
            bind();
            UnityEngine.Object.DestroyImmediate(ramp);
            UnityEngine.Object.DestroyImmediate(scratch);
        }
    }

    static MotionResult MeasureMotion(Input input, MotionInput motion, string directory, Collider ground,
        CrowdClothProbe.FootSamples feet, CandidateContacts contacts, Action bind,
        Action<Input, MotionResult, Collider, string, string> capture)
    {
        var actor = input.actor;
        var body = input.body;
        var start = actor.position;
        bool jump = motion.action == "jump";
        float travel = motion.action == "run" ? 1.7f : jump ? .65f : .84f;
        var result = new MotionResult { action = motion.action, travelM = travel,
            sourceDuration = motion.clip.length,
            samples = (Mathf.Clamp(Mathf.CeilToInt(motion.clip.length * 30) + 1, 18, 100) - 1) * 2 + 1 };
        result.worstContactSample = result.samples / 2;
        PlayableGraph graph = default;
        try
        {
            Play(recording: true);
            if (capture != null)
            {
                if (input.robe)
                {
                    result.frontScreenshotSample = result.frames.OrderByDescending(frame => frame.frontNewPairs).First().sample;
                    result.rearScreenshotSample = result.frames.OrderByDescending(frame => frame.rearNewPairs).First().sample;
                    if (result.frames[result.frontScreenshotSample].frontNewPairs == 0)
                        result.frontScreenshotSample = result.worstContactSample;
                    if (result.frames[result.rearScreenshotSample].rearNewPairs == 0)
                        result.rearScreenshotSample = result.worstContactSample;
                }
                Play(recording: false);
            }
            result.contactPassed = result.newContactFrames == 0;
            result.slopePassed = result.penetratedFrames == 0 && result.maximumShoeTravelM > .10f &&
                (jump ? result.airborneFrames > 0 && result.firstSoleM <= .04f && result.lastSoleM <= .04f
                      : result.hoverFrames <= result.samples / 4);
            return result;
        }
        finally
        {
            if (graph.IsValid()) graph.Destroy();
            actor.position = start;
            body.applyRootMotion = false;
            bind();
        }

        void Play(bool recording)
        {
            if (graph.IsValid()) graph.Destroy();
            bind();
            body.Rebind();
            body.applyRootMotion = jump;
            actor.position = new Vector3(0, CrowdMotionCheck.GroundHeight(ground, new Vector3(0, 0, -travel / 2)), -travel / 2);
            var terrain = new CrowdSlopeGrounding(actor, body, ground, feet);
            graph = PlayableGraph.Create($"群演试制 {motion.action}");
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var player = AnimationClipPlayable.Create(graph, motion.clip);
            AnimationPlayableOutput.Create(graph, motion.action, body).SetSourcePlayable(player);
            graph.Play();
            float previous = 0;
            int worst = 0;
            var initialShoe = Vector3.zero;
            for (int frame = 0; frame < result.samples; frame++)
            {
                float fraction = frame / (result.samples - 1f);
                float seconds = motion.clip.length * fraction;
                // 保留闭区间的账面末时刻，取末帧前极小量以避免循环资源在终点回绕到第一帧。
                float evaluated = frame == result.samples - 1 ? seconds - .00001f : seconds;
                float z = -travel / 2 + travel * fraction;
                float y = CrowdMotionCheck.GroundHeight(ground, new Vector3(0, 0, z));
                float lift = 0;
                if (jump)
                {
                    graph.Evaluate(evaluated - previous);
                    lift = body.rootPosition.y - actor.position.y;
                }
                else
                {
                    player.SetTime(evaluated);
                    graph.Evaluate(0);
                }
                actor.position = new Vector3(0, y + lift, z);
                terrain.Apply(jump);
                previous = evaluated;
                if (!recording)
                {
                    if (frame == result.worstContactSample)
                        capture(input, result, ground, directory, null);
                    if (input.robe && frame == result.frontScreenshotSample)
                        capture(input, result, ground, directory, "front");
                    if (input.robe && frame == result.rearScreenshotSample)
                        capture(input, result, ground, directory, "rear");
                    if (frame >= result.worstContactSample && (!input.robe ||
                        frame >= result.frontScreenshotSample && frame >= result.rearScreenshotSample))
                        break;
                    continue;
                }
                var (left, right, shoe) = feet.Measure(ground);
                float bottom = Mathf.Min(left, right);
                if (frame == 0)
                {
                    result.firstSoleM = bottom;
                    initialShoe = shoe;
                }
                result.lastSoleM = bottom;
                result.minimumSoleM = Mathf.Min(result.minimumSoleM, bottom);
                result.maximumShoeTravelM = Mathf.Max(result.maximumShoeTravelM, Vector3.Distance(initialShoe, shoe));
                result.penetratedFrames += bottom < -.03f ? 1 : 0;
                result.airborneFrames += bottom > .065f ? 1 : 0;
                result.hoverFrames += bottom > .04f ? 1 : 0;
                var count = contacts.Sample();
                if (count.newLeft + count.newRight > worst)
                {
                    worst = count.newLeft + count.newRight;
                    result.worstContactSample = frame;
                }
                result.contactSamples++;
                result.newContactFrames += count.newLeft + count.newRight > 0 ? 1 : 0;
                result.leftNewContactFrames += count.newLeft > 0 ? 1 : 0;
                result.rightNewContactFrames += count.newRight > 0 ? 1 : 0;
                result.frames.Add(new Frame { sample = frame, timeSeconds = seconds, evaluatedSeconds = evaluated, soleGroundM = bottom,
                    leftPairs = count.left, rightPairs = count.right, newLeftPairs = count.newLeft, newRightPairs = count.newRight,
                    frontNewPairs = count.front, rearNewPairs = count.rear, sideNewPairs = count.side });
            }
        }
    }

    void Capture(Input input, MotionResult result, Collider floor, string directory, string detail)
    {
        var objects = new List<GameObject>();
        var meshes = new List<Mesh>();
        var buffer = new RenderTexture(960, 540, 24, RenderTextureFormat.ARGB32);
        var image = new Texture2D(960, 540, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        int oldMask = preview.cullingMask;
        bool oldProjection = preview.orthographic;
        try
        {
            foreach (var skin in input.actor.GetComponentsInChildren<SkinnedMeshRenderer>())
            {
                var original = Instantiate(skin.sharedMesh);
                var baked = new Mesh();
                try
                {
                    skin.BakeMesh(baked);
                    if (baked.vertexCount != original.vertexCount)
                        throw new InvalidOperationException($"摄影网格无法对齐 {skin.name}");
                    original.vertices = baked.vertices;
                    original.normals = baked.normals;
                    original.RecalculateBounds();
                }
                finally { DestroyImmediate(baked); }
                meshes.Add(original);
                var part = new GameObject(skin.name) { layer = EvidenceLayer };
                objects.Add(part);
                part.transform.SetPositionAndRotation(skin.transform.position, skin.transform.rotation);
                part.transform.localScale = skin.transform.lossyScale;
                part.AddComponent<MeshFilter>().sharedMesh = original;
                part.AddComponent<MeshRenderer>().sharedMaterials = skin.sharedMaterials;
            }
            floor.GetComponent<Renderer>().sharedMaterial = groundMaterial;
            floor.gameObject.layer = EvidenceLayer - 1;
            var center = input.actor.position + Vector3.up * .84f;
            preview.transform.position = center + new Vector3(1.85f, .56f, 2.55f);
            if (detail != null)
            {
                center = input.body.GetBoneTransform(HumanBodyBones.Hips).position - Vector3.up * .20f;
                preview.transform.position = center + new Vector3(.22f, .18f, detail == "front" ? 2.3f : -2.3f);
                preview.orthographic = true;
                preview.orthographicSize = .48f;
            }
            preview.transform.LookAt(center);
            preview.cullingMask = (1 << EvidenceLayer) | (1 << (EvidenceLayer - 1));
            var visible = Render();
            image.Apply();
            if (detail != null)
            {
                string filename = $"{input.asset}-{result.action}-{detail}.png";
                File.WriteAllBytes(Path.Combine(directory, filename), image.EncodeToPNG());
                if (detail == "front")
                    result.frontScreenshot = filename;
                else
                    result.rearScreenshot = filename;
                return;
            }
            result.screenshot = $"{input.asset}-{result.action}.png";
            File.WriteAllBytes(Path.Combine(directory, result.screenshot), image.EncodeToPNG());
            preview.cullingMask &= ~(1 << EvidenceLayer);
            var empty = Render();
            result.visiblePixels = visible.Where((pixel, index) =>
                Mathf.Abs(pixel.r - empty[index].r) + Mathf.Abs(pixel.g - empty[index].g) + Mathf.Abs(pixel.b - empty[index].b) > 24).Count();
            result.magentaPixels = visible.Count(pixel => pixel.r >= 245 && pixel.b >= 245 && pixel.g <= 9);
        }
        finally
        {
            preview.cullingMask = oldMask;
            preview.orthographic = oldProjection;
            RenderTexture.active = previous;
            foreach (var item in objects) DestroyImmediate(item);
            foreach (var mesh in meshes) DestroyImmediate(mesh);
            buffer.Release();
            DestroyImmediate(buffer);
            DestroyImmediate(image);
        }

        Color32[] Render()
        {
            RenderPipeline.SubmitRenderRequest(preview, new RenderPipeline.StandardRequest { destination = buffer });
            RenderTexture.active = buffer;
            image.ReadPixels(new Rect(0, 0, 960, 540), 0, 0);
            return image.GetPixels32();
        }
    }
}
