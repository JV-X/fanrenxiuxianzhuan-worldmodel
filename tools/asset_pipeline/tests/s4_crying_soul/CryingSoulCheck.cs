using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
#if UNITY_EDITOR
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
#endif
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;

public sealed partial class CryingSoulCheck : MonoBehaviour
{
    const string CombatClipName = "air-dive-land";
    static readonly Vector3 ExpectedPalmOffset = new Vector3(0, .015f, 0);

    [Serializable] sealed class Inputs { public Input[] levels; }
    [Serializable] sealed class Input
    {
        public int lod, boneCount, triangles;
        public string path, sha256, combatClip;
        public GameObject prefab;
        public AnimationClip[] clips;
    }

    [SerializeField] Input[] playerLevels;
    [SerializeField] bool hammerTrial;
    [Serializable] sealed class Report
    {
        public bool passed;
        public bool standalone;
        public bool hammerTrial;
        public string unity = Application.unityVersion;
        public string graphics = SystemInfo.graphicsDeviceType.ToString();
        public List<Level> levels = new();
        public List<string> failures = new();
    }
    [Serializable] sealed class Level
    {
        public int lod, boneCount, triangles;
        public string sha256;
        public float restFloorM;
        public float rigidBodyReboundMS;
        public List<ActionResult> actions = new();
        public CombatResult combat;
        public HammerTrialReport hammer;
        public List<Capture> captures = new();
    }
    [Serializable] sealed class ActionResult
    {
        public string name, probe;
        public int steps, colliderHits;
        public float probeTravelM, maxVertexTravelM, loopProbeSeamM, minimumVertexM;
    }
    [Serializable] sealed class Capture
    {
        public string file;
        public int goldPixels, bluePixels, redPixels, changedPixelsFromRest;
        public float maxVertexTravelM;
    }
    [Serializable] sealed class CombatResult
    {
        public string name;
        public int steps, handProbeHits, frozenProbeHits;
        public float peakFloorM, lowestFloorM, landingFloorM, finalFloorM;
        public float travelM, turnDeg, diveLeanDeg, settledDriftM;
        public float maxPalmCenterErrorM, palmColliderTravelM, expectedPalmTravelM;
        public float frozenMaxCenterErrorM, frozenColliderTravelM;
        public bool frozenColliderRejected;
        public List<PalmProbeSample> palmSamples = new();
    }
    [Serializable] sealed class PalmProbeSample
    {
        public int frame;
        public string hitObject, frozenHitObject;
        public Vector3 expectedCenter, colliderCenter, frozenCenter;
        public float centerErrorM, colliderTravelM, expectedTravelM;
    }

    void Start()
    {
        var args = Environment.GetCommandLineArgs();
        var option = Array.IndexOf(args, "-soulReport");
        if (option < 0 || option + 1 >= args.Length)
            return;
        Application.runInBackground = true;
        var report = Measure(playerLevels, args[option + 1], capture: true, hammerTrial);
        Application.Quit(report.passed ? 0 : 1);
    }

#if UNITY_EDITOR
    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var inputs = LoadInputs(Argument(args, "-soulInputs"));
        var report = Measure(inputs.levels, Argument(args, "-soulReport"), args.Contains("-soulCapture"), args.Contains("-soulHammer"));
        if (!report.passed)
            throw new InvalidOperationException(string.Join("\n", report.failures));
    }

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        var inputs = LoadInputs(Argument(args, "-soulInputs"));
        PlayerSettings.runInBackground = true;
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var run = new GameObject("Crying Soul Trial").AddComponent<CryingSoulCheck>();
        run.playerLevels = inputs.levels;
        run.hammerTrial = args.Contains("-soulHammer");
        Require(!run.hammerTrial || inputs.levels.All(level => level.combatClip == CombatClipName),
            "啼魂锤柄验收需要 combat-v1 三档参战模型");
        const string scenePath = "Assets/CryingSoulPlayback.unity";
        Require(EditorSceneManager.SaveScene(scene, scenePath), "啼魂独立验收场保存失败");
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
            scenes = new[] { scenePath }, target = BuildTarget.StandaloneOSX,
            locationPathName = Argument(args, "-soulBuild")
        });
        Require(build.summary.result == BuildResult.Succeeded, $"啼魂独立程序构建失败：{build.summary.result}");
    }

    static Inputs LoadInputs(string path)
    {
        var input = JsonUtility.FromJson<Inputs>(File.ReadAllText(path));
        foreach (var level in input.levels)
        {
            using var sha = SHA256.Create();
            var actual = string.Concat(sha.ComputeHash(File.ReadAllBytes(level.path)).Select(value => value.ToString("x2")));
            Require(actual == level.sha256, $"LOD{level.lod} 的导入文件指纹不符");
            level.prefab = AssetDatabase.LoadAssetAtPath<GameObject>(level.path);
            Require(level.prefab, $"LOD{level.lod} 未能通过 glTFast 导入模型");
            level.clips = AssetDatabase.LoadAllAssetsAtPath(level.path).OfType<AnimationClip>().ToArray();
        }
        return input;
    }

    static string Argument(string[] args, string name)
    {
        var index = Array.IndexOf(args, name);
        Require(index >= 0 && index + 1 < args.Length, $"缺少 {name} 参数");
        return args[index + 1];
    }
#endif

    static Report Measure(Input[] levels, string output, bool capture, bool hammerTrial)
    {
        var report = new Report { standalone = !Application.isEditor, hammerTrial = hammerTrial };
        var directory = Path.GetDirectoryName(output);
        Directory.CreateDirectory(directory);
        if (capture && SystemInfo.graphicsDeviceType != GraphicsDeviceType.Metal)
            report.failures.Add("啼魂截图需要 Metal 图形设备。");
        foreach (var input in levels)
        {
            try
            {
                var level = Check(input, directory, capture, hammerTrial);
                report.levels.Add(level);
                if (hammerTrial && !level.hammer.pass)
                    report.failures.Add($"LOD{input.lod} 锤柄交互未通过：{string.Join("、", level.hammer.cases.Where(row => !row.pass).Select(row => row.name))}");
            }
            catch (Exception error) { report.failures.Add($"LOD{input.lod}：{error.Message}"); }
        }
        report.passed = report.failures.Count == 0 && report.levels.Count == 3;
        File.WriteAllText(output, JsonUtility.ToJson(report, true) + "\n");
        return report;
    }

    static void Require(bool ok, string message)
    {
        if (!ok) throw new InvalidOperationException(message);
    }

    static Level Check(Input input, string directory, bool capture, bool hammerTrial)
    {
        var model = Instantiate(input.prefab);
        var cooked = new Mesh();
        var collisionMaterial = new PhysicsMaterial("Crying Soul Contact") { bounciness = .85f, bounceCombine = PhysicsMaterialCombine.Maximum };
        try
        {
            var skin = model.GetComponentsInChildren<SkinnedMeshRenderer>().Single();
            var joints = skin.bones.ToDictionary(bone => bone.name);
            Require(joints.Count == input.boneCount, $"Unity 读取 {joints.Count} 节蒙皮骨骼");
            Require(joints["TailTuft"].parent == joints["Tail.05"], "红尾簇骨链与 Blender 不一致");
            var triangles = Enumerable.Range(0, skin.sharedMesh.subMeshCount).Sum(index => (int)skin.sharedMesh.GetIndexCount(index) / 3);
            Require(triangles == input.triangles, $"Unity 读取 {triangles} 三角面，与 Blender 不同");
            var animator = model.GetComponentInChildren<Animator>() ?? model.AddComponent<Animator>();
            animator.runtimeAnimatorController = null;
            animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
            skin.updateWhenOffscreen = true;
            var clips = input.clips.ToDictionary(clip => clip.name);
            var actualCombat = clips.ContainsKey(CombatClipName);
            Require((input.combatClip ?? "") == (actualCombat ? CombatClipName : "")
                && clips.ContainsKey("look-and-guard") && clips.ContainsKey("tail-sweep")
                && clips.Count == (actualCombat ? 3 : 2), "Unity 导入的动作表与三档 GLB 清单不一致");
            var level = new Level { lod = input.lod, boneCount = joints.Count, triangles = triangles, sha256 = input.sha256 };
            var chest = Collider(joints["Chest"], new Vector3(0, .055f, 0), .08f, collisionMaterial);
            var palm = Collider(joints["Hand.R"], new Vector3(0, .015f, 0), .022f, collisionMaterial);
            var tuft = Collider(joints["TailTuft"], new Vector3(0, .024f, 0), .027f, collisionMaterial);
            foreach (var action in new[] { (Name: "look-and-guard", Bone: "Hand.R", Hit: palm), (Name: "tail-sweep", Bone: "TailTuft", Hit: tuft) })
                level.actions.Add(Play(model, skin, animator, clips[action.Name], joints[action.Bone], action.Hit, cooked));
            clips["look-and-guard"].SampleAnimation(model, 0);
            level.restFloorM = WorldVertices(skin, cooked).Min(point => point.y);
            Require(Mathf.Abs(level.restFloorM) <= .003f, $"休止最低点 {level.restFloorM:F5} 米");
            level.rigidBodyReboundMS = FireProbe(chest, collisionMaterial);
            Require(level.rigidBodyReboundMS < -.15f, $"胸部碰撞球未反弹，末速 {level.rigidBodyReboundMS:F3} 米/秒");
            if (capture && input.lod == 0)
            {
                var frontCamera = new Vector3(1.05f, .67f, 1.7f);
                skin.BakeMesh(cooked);
                level.captures.Add(Photograph(skin, cooked, directory, "rest-metal.png", frontCamera, false,
                    out var restPixels));
                level.captures.Add(PhotographPose(skin, cooked, animator, clips["look-and-guard"], joints["Hand.R"],
                    directory, "guard-metal.png", frontCamera, false, restPixels));
                level.captures.Add(PhotographPose(skin, cooked, animator, clips["tail-sweep"], joints["TailTuft"],
                    directory, "tail-metal.png", new Vector3(1.72f, .64f, -.37f), true));
            }
            if (actualCombat)
                level.combat = PlayCombat(model, skin, animator, clips[CombatClipName], joints["Hips"],
                    joints["Chest"], joints["Hand.R"], palm, cooked, directory, capture && input.lod == 0 ? level.captures : null);
            if (hammerTrial)
            {
                Require(actualCombat, "啼魂锤柄验收需要 combat-v1 三档参战模型");
                level.hammer = PlayHammerTrial(model, skin, animator, clips[CombatClipName], palm, cooked,
                    directory, capture && input.lod == 0 ? level.captures : null);
            }
            return level;
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(collisionMaterial);
            UnityEngine.Object.DestroyImmediate(cooked);
            UnityEngine.Object.DestroyImmediate(model);
        }
    }

    static Capture PhotographPose(SkinnedMeshRenderer skin, Mesh cooked, Animator animator, AnimationClip clip,
                                  Transform probe, string directory, string filename, Vector3 camera, bool tail,
                                  Color32[] restPixels = null)
    {
        var timeline = PlayableGraph.Create("Capture " + clip.name);
        try
        {
            timeline.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var output = AnimationPlayableOutput.Create(timeline, "Capture Pose", animator);
            var motion = AnimationClipPlayable.Create(timeline, clip);
            output.SetSourcePlayable(motion);
            timeline.Play();
            timeline.Evaluate(0);
            var rest = probe.position;
            var restVertices = WorldVertices(skin, cooked);
            for (int step = 0; step < 24; step++) timeline.Evaluate(1f / 24);
            Require(Vector3.Distance(rest, probe.position) > .035f, $"{filename} 没有进入动作画面");
            var posedVertices = WorldVertices(skin, cooked);
            var travel = posedVertices.Zip(restVertices, Vector3.Distance).Max();
            Require(travel > .04f, $"{filename} 摄影网格的最大位移只有 {travel:F4} 米");
            var result = Photograph(skin, cooked, directory, filename, camera, tail, out _, restPixels);
            result.maxVertexTravelM = travel;
            return result;
        }
        finally { timeline.Destroy(); }
    }

    static SphereCollider Collider(Transform joint, Vector3 center, float radius, PhysicsMaterial material)
    {
        var collision = joint.gameObject.AddComponent<SphereCollider>();
        collision.radius = radius;
        collision.center = center;
        collision.sharedMaterial = material;
        return collision;
    }

    static Vector3[] WorldVertices(SkinnedMeshRenderer skin, Mesh cooked)
    {
        skin.BakeMesh(cooked);
        return cooked.vertices.Select(point => skin.transform.TransformPoint(point)).ToArray();
    }

    static ActionResult Play(GameObject model, SkinnedMeshRenderer skin, Animator animator, AnimationClip clip,
                             Transform probe, SphereCollider collider, Mesh cooked)
    {
        Require(Mathf.Abs(clip.length - 3) < .009f, $"{clip.name} 时长 {clip.length:F3} 秒");
        clip.SampleAnimation(model, 0);
        var initialMesh = WorldVertices(skin, cooked);
        var timeline = PlayableGraph.Create(clip.name);
        try
        {
            timeline.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var output = AnimationPlayableOutput.Create(timeline, "Soul Motion", animator);
            var motion = AnimationClipPlayable.Create(timeline, clip);
            output.SetSourcePlayable(motion);
            timeline.Play();
            timeline.Evaluate(0);
            var initialProbe = probe.position;
            var row = new ActionResult { name = clip.name, probe = probe.name, minimumVertexM = float.MaxValue };
            for (int frame = 1; frame <= 72; frame++)
            {
                timeline.Evaluate(1f / 24);
                row.steps++;
                row.probeTravelM = Mathf.Max(row.probeTravelM, Vector3.Distance(initialProbe, probe.position));
                if (frame % 6 != 0) continue;
                var posed = WorldVertices(skin, cooked);
                row.minimumVertexM = Mathf.Min(row.minimumVertexM, posed.Min(point => point.y));
                row.maxVertexTravelM = Mathf.Max(row.maxVertexTravelM, posed.Zip(initialMesh, Vector3.Distance).Max());
                Physics.SyncTransforms();
                var center = collider.transform.TransformPoint(collider.center);
                if (collider.Raycast(new Ray(center + Vector3.back * .48f, Vector3.forward), out _, 1))
                    row.colliderHits++;
            }
            row.loopProbeSeamM = Vector3.Distance(initialProbe, probe.position);
            Require(row.steps == 72 && row.colliderHits == 12 && row.probeTravelM > .035f && row.maxVertexTravelM > .04f
                && row.loopProbeSeamM < .005f && row.minimumVertexM > -.005f,
                $"{clip.name} 探针位移 {row.probeTravelM:F4}、网格位移 {row.maxVertexTravelM:F4}、闭环 {row.loopProbeSeamM:F4}、最低点 {row.minimumVertexM:F4} 米，碰撞 {row.colliderHits}/12");
            return row;
        }
        finally { timeline.Destroy(); }
    }

    static CombatResult PlayCombat(GameObject model, SkinnedMeshRenderer skin, Animator animator, AnimationClip clip,
                                   Transform hips, Transform chest, Transform hand, SphereCollider palm, Mesh cooked,
                                   string directory, List<Capture> captures)
    {
        Require(Mathf.Abs(clip.length - 2.5f) < .009f, $"参战动作时长错误：{clip.length:F3} 秒");
        clip.SampleAnimation(model, 0);
        var initialPosition = hips.position;
        var initialRotation = hips.rotation;
        var initialTorso = chest.position - hips.position;
        var focus = initialPosition;
        if (captures != null)
        {
            clip.SampleAnimation(model, clip.length - .001f);
            focus = (initialPosition + hips.position) / 2 + Vector3.up * .33f;
            clip.SampleAnimation(model, 0);
        }
        var graph = PlayableGraph.Create(clip.name);
        var frozenObject = new GameObject("Frozen Palm Control");
        try
        {
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var output = AnimationPlayableOutput.Create(graph, "Soul Combat", animator);
            output.SetSourcePlayable(AnimationClipPlayable.Create(graph, clip));
            graph.Play();
            graph.Evaluate(0);
            var startMesh = WorldVertices(skin, cooked);
            var row = new CombatResult { name = clip.name, lowestFloorM = startMesh.Min(point => point.y) };
            var initialExpectedPalm = hand.TransformPoint(ExpectedPalmOffset);
            frozenObject.transform.position = initialExpectedPalm;
            var frozenPalm = frozenObject.AddComponent<SphereCollider>();
            frozenPalm.radius = .022f;
            Physics.SyncTransforms();
            var initialPalm = palm.bounds.center;
            var initialFrozen = frozenPalm.bounds.center;
            Require(Vector3.Distance(initialExpectedPalm, initialPalm) < .002f
                && ProbePalm(initialExpectedPalm, palm) == hand.name, "起始帧的右掌碰撞体或探针未对齐");
            Require(Vector3.Distance(initialExpectedPalm, initialFrozen) < .002f
                && ProbePalm(initialExpectedPalm, frozenPalm) == frozenObject.name, "冻结对照组未在起始掌心激活");
            var settled = initialPosition;
            var camera = focus + new Vector3(2, .78f, 1.45f);
            Color32[] startPixels = null;
            if (captures != null)
                captures.Add(Photograph(skin, cooked, directory, "combat-start-metal.png", camera, false,
                    out startPixels, lookTarget: focus, zoom: .76f, requirePalette: false));
            for (int frame = 1; frame <= 60; frame++)
            {
                // 即使资源被导入为循环，最后采样仍停在末端姿态。
                graph.Evaluate(frame == 60 ? 1f / 24 - .0001f : 1f / 24);
                row.steps++;
                var posed = WorldVertices(skin, cooked);
                var floor = posed.Min(point => point.y);
                row.lowestFloorM = Mathf.Min(row.lowestFloorM, floor);
                row.peakFloorM = Mathf.Max(row.peakFloorM, floor);
                if (frame == 27) row.turnDeg = Quaternion.Angle(initialRotation, hips.rotation);
                if (frame == 34) row.diveLeanDeg = Vector3.Angle(initialTorso, chest.position - hips.position);
                if (frame == 44) row.landingFloorM = floor;
                if (frame == 57) settled = hips.position;
                if (frame == 60) row.finalFloorM = floor;
                if (frame % 6 == 0)
                {
                    Physics.SyncTransforms();
                    var expected = hand.TransformPoint(ExpectedPalmOffset);
                    var physicsCenter = palm.bounds.center;
                    var frozenCenter = frozenPalm.bounds.center;
                    var sample = new PalmProbeSample {
                        frame = frame, expectedCenter = expected, colliderCenter = physicsCenter, frozenCenter = frozenCenter,
                        hitObject = ProbePalm(expected, palm), frozenHitObject = ProbePalm(expected, frozenPalm),
                        centerErrorM = Vector3.Distance(expected, physicsCenter),
                        expectedTravelM = Vector3.Distance(initialExpectedPalm, expected),
                        colliderTravelM = Vector3.Distance(initialPalm, physicsCenter),
                    };
                    row.palmSamples.Add(sample);
                    if (sample.hitObject == hand.name) row.handProbeHits++;
                    if (sample.frozenHitObject == frozenObject.name) row.frozenProbeHits++;
                    row.maxPalmCenterErrorM = Mathf.Max(row.maxPalmCenterErrorM, sample.centerErrorM);
                    row.expectedPalmTravelM = Mathf.Max(row.expectedPalmTravelM, sample.expectedTravelM);
                    row.palmColliderTravelM = Mathf.Max(row.palmColliderTravelM, sample.colliderTravelM);
                    row.frozenMaxCenterErrorM = Mathf.Max(row.frozenMaxCenterErrorM, Vector3.Distance(expected, frozenCenter));
                    row.frozenColliderTravelM = Mathf.Max(row.frozenColliderTravelM, Vector3.Distance(initialFrozen, frozenCenter));
                }
                if (captures == null || frame != 9 && frame != 27 && frame != 34 && frame != 47 && frame != 60)
                    continue;
                var photo = Photograph(skin, cooked, directory, $"combat-{frame + 1:00}-metal.png", camera, false,
                    out _, startPixels, lookTarget: focus, zoom: .76f, requirePalette: false);
                photo.maxVertexTravelM = posed.Zip(startMesh, Vector3.Distance).Max();
                captures.Add(photo);
            }
            row.travelM = Vector3.ProjectOnPlane(hips.position - initialPosition, Vector3.up).magnitude;
            row.settledDriftM = Vector3.Distance(hips.position, settled);
            Require(PalmFollowsBone(row.handProbeHits, row.maxPalmCenterErrorM, row.palmColliderTravelM, row.expectedPalmTravelM),
                $"手部碰撞体未跟随：命中 {row.handProbeHits}/10，最大中心误差 {row.maxPalmCenterErrorM:F4} 米，"
                + $"实测位移 {row.palmColliderTravelM:F4} 米，手骨预期 {row.expectedPalmTravelM:F4} 米");
            row.frozenColliderRejected = !PalmFollowsBone(row.frozenProbeHits, row.frozenMaxCenterErrorM,
                row.frozenColliderTravelM, row.expectedPalmTravelM);
            Require(row.frozenColliderRejected && row.frozenProbeHits < 10
                && row.frozenMaxCenterErrorM > .15f && row.frozenColliderTravelM < .002f,
                $"冻结对照没有被正确排除：命中 {row.frozenProbeHits}/10，最大误差 {row.frozenMaxCenterErrorM:F4} 米，"
                + $"位移 {row.frozenColliderTravelM:F4} 米");
            Require(row.steps == 60 && row.peakFloorM > .4f && row.lowestFloorM > -.004f
                && Mathf.Abs(row.landingFloorM) < .004f && Mathf.Abs(row.finalFloorM) < .004f
                && row.travelM > .60f && row.turnDeg > 45 && row.diveLeanDeg > 35 && row.settledDriftM < .003f,
                $"参战动作复验失败：最高 {row.peakFloorM:F3}、最低 {row.lowestFloorM:F3}、落地 {row.landingFloorM:F3}、"
                + $"结束 {row.finalFloorM:F3}、前移 {row.travelM:F3}、末端漂移 {row.settledDriftM:F4} 米，"
                + $"转身 {row.turnDeg:F1}°、俯冲 {row.diveLeanDeg:F1}°、手部碰撞 {row.handProbeHits}/10");
            return row;
        }
        finally
        {
            graph.Destroy();
            UnityEngine.Object.DestroyImmediate(frozenObject);
        }
    }

    static string ProbePalm(Vector3 expected, SphereCollider target)
    {
        const float halfLength = .065f;
        var ray = new Ray(expected + Vector3.down * halfLength, Vector3.up);
        foreach (var hit in Physics.RaycastAll(ray, 2 * halfLength, Physics.AllLayers, QueryTriggerInteraction.Ignore))
            if (hit.collider == target)
                return hit.collider.gameObject.name;
        return null;
    }

    static bool PalmFollowsBone(int hits, float centerErrorM, float colliderTravelM, float expectedTravelM)
    {
        return hits == 10 && centerErrorM < .002f && expectedTravelM > .15f
            && Mathf.Abs(colliderTravelM - expectedTravelM) < .002f;
    }

    static float FireProbe(SphereCollider chest, PhysicsMaterial material)
    {
        var previousSimulation = Physics.simulationMode;
        var previousBounce = Physics.bounceThreshold;
        var sphere = new GameObject("Dynamic Contact Probe");
        try
        {
            var target = chest.transform.TransformPoint(chest.center);
            sphere.transform.position = target + Vector3.back * .36f;
            var collider = sphere.AddComponent<SphereCollider>();
            collider.radius = .021f;
            collider.sharedMaterial = material;
            var body = sphere.AddComponent<Rigidbody>();
            body.useGravity = false;
            body.collisionDetectionMode = CollisionDetectionMode.ContinuousDynamic;
            body.linearVelocity = Vector3.forward * 1.4f;
            Physics.simulationMode = SimulationMode.Script;
            Physics.bounceThreshold = .01f;
            Physics.SyncTransforms();
            for (int step = 0; step < 36; step++) Physics.Simulate(1f / 120);
            return body.linearVelocity.z;
        }
        finally
        {
            Physics.simulationMode = previousSimulation;
            Physics.bounceThreshold = previousBounce;
            UnityEngine.Object.DestroyImmediate(sphere);
        }
    }

    static Capture Photograph(SkinnedMeshRenderer skin, Mesh cooked, string directory, string filename,
                              Vector3 position, bool tail, out Color32[] buffer, Color32[] restPixels = null,
                              Vector3? lookTarget = null, float zoom = .437f, bool requirePalette = true)
    {
        // 编辑器直接渲染可能使用上一次蒙皮结果，让镜头拍摄这次验收用的同一份烘焙网格。
        var snapshot = new GameObject("Crying Soul Pose");
        snapshot.transform.SetParent(skin.transform, false);
        snapshot.AddComponent<MeshFilter>().sharedMesh = cooked;
        snapshot.AddComponent<MeshRenderer>().sharedMaterials = skin.sharedMaterials;
        var skinEnabled = skin.enabled;
        var camera = new GameObject("Crying Soul Camera").AddComponent<Camera>();
        var lights = new[] { MakeLight(new Vector3(27, -42, 0), .95f), MakeLight(new Vector3(35, 152, 0), .66f) };
        var frame = new RenderTexture(720, 648, 24);
        var pixels = new Texture2D(frame.width, frame.height, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        try
        {
            skin.enabled = false;
            camera.transform.position = position;
            camera.transform.LookAt(lookTarget ?? new Vector3(0, .379f, tail ? -.09f : -.033f));
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(.135f, .149f, .175f);
            camera.orthographic = true;
            camera.orthographicSize = zoom;
            camera.targetTexture = frame;
            camera.Render();
            RenderTexture.active = frame;
            pixels.ReadPixels(new Rect(0, 0, frame.width, frame.height), 0, 0);
            pixels.Apply();
            buffer = pixels.GetPixels32();
            var result = new Capture
            {
                file = filename,
                goldPixels = buffer.Count(pixel => pixel.r > 68 && pixel.g > pixel.b * 1.32f && pixel.r > pixel.g),
                bluePixels = buffer.Count(pixel => pixel.b > 70 && pixel.b > pixel.r * 1.55f && pixel.g > pixel.r * 1.20f),
                redPixels = buffer.Count(pixel => pixel.r > 62 && pixel.r > pixel.g * 1.52f && pixel.r > pixel.b * 1.36f),
            };
            if (restPixels != null)
            {
                result.changedPixelsFromRest = buffer.Zip(restPixels, (pose, rest) =>
                    Math.Abs(pose.r - rest.r) + Math.Abs(pose.g - rest.g) + Math.Abs(pose.b - rest.b) > 30).Count(changed => changed);
                Require(result.changedPixelsFromRest > 200,
                    $"{filename} 的同机位可见变化只有 {result.changedPixelsFromRest} 像素");
            }
            Require(!requirePalette || result.goldPixels > 1200 && result.bluePixels > 100 && result.redPixels > 30,
                $"{filename} 缺少金毛、蓝脸或红尾：{result.goldPixels}/{result.bluePixels}/{result.redPixels}");
            File.WriteAllBytes(Path.Combine(directory, filename), pixels.EncodeToPNG());
            return result;
        }
        finally
        {
            RenderTexture.active = previous;
            skin.enabled = skinEnabled;
            UnityEngine.Object.DestroyImmediate(snapshot);
            UnityEngine.Object.DestroyImmediate(frame);
            UnityEngine.Object.DestroyImmediate(pixels);
            UnityEngine.Object.DestroyImmediate(camera.gameObject);
            foreach (var light in lights) UnityEngine.Object.DestroyImmediate(light.gameObject);
        }
    }

    static Light MakeLight(Vector3 rotation, float intensity)
    {
        var light = new GameObject("Neutral Light").AddComponent<Light>();
        light.type = LightType.Directional;
        light.intensity = intensity;
        light.transform.eulerAngles = rotation;
        return light;
    }
}
