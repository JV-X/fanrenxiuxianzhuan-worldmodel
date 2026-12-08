using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static class PropAnchorCheck
{
    const float Tolerance = 0.0001f;
    const string Wings = "wind-thunder-wings-ep132";
    const string Swords = "bamboo-cloud-swords-ep087";
    const string Furnace = "high-grade-alchemy-furnace-ep029";
    const string Ice = "blue-flame-ice-lotus-ep116";
    const string GoldenBlades = "golden-mother-child-blades-ep011";
    const string Transport = "outer-sea-transport-dais-ep121";
    const string Eruption = "xutian-ice-eruption-ep116";
    const string Pouch = "spirit-pouch";

    [Serializable]
    sealed class Anchor
    {
        public string name;
        public Vector3 position;
    }

    [Serializable]
    sealed class Model
    {
        public string asset;
        public string path;
        public string sourceSha256;
        public int lod;
        public int triangles;
        public Anchor[] anchors;
        public string effectAnchor;
    }

    [Serializable]
    sealed class Inputs
    {
        public Model[] models;
        public Model formationRig;
    }

    [Serializable]
    sealed class AnchorResult
    {
        public string name;
        public Vector3 expected;
        public Vector3 actual;
        public float differenceM;
    }

    [Serializable]
    sealed class LevelResult
    {
        public string asset;
        public string sourceSha256;
        public int lod;
        public int triangles;
        public List<AnchorResult> anchors = new();
    }

    [Serializable]
    sealed class FollowResult
    {
        public string asset;
        public string anchor;
        public int lod;
        public int physicsSteps;
        public float modelMovementM;
        public float modelRotationDegrees;
        public float totalEffectMovementM;
        public float maxAttachmentErrorM;
        public int emittedParticles;
    }

    [Serializable]
    sealed class Report
    {
        public string unity;
        public string manifestSha256;
        public bool passed;
        public List<LevelResult> levels = new();
        public List<FollowResult> follow = new();
        public List<WingResult> wingPivots = new();
        public List<SwordResult> swordFormations = new();
        public List<LidResult> furnaceLids = new();
        public List<IceResult> iceFlames = new();
        public List<BladeSetResult> motherChildBlades = new();
        public List<TransportResult> transportDais = new();
        public List<EruptionResult> iceEruptions = new();
        public List<PouchResult> spiritPouches = new();
        public LightningResult lightning;
    }

    [Serializable]
    sealed class PouchResult
    {
        public int lod;
        public float releaseErrorM, mouthDriftM;
        public bool passed;
    }

    [Serializable]
    sealed class LightningResult
    {
        public int branches;
        public int loops;
        public int goldPixels;
        public float maximumTargetRadius;
    }

    [Serializable]
    sealed class SwordResult
    {
        public int lod;
        public int instances;
        public int instancedDraws;
        public float minimumSpacingMetres;
        public float smallestMotionMetres;
        public int relocatedSwords;
        public float maximumPlacementErrorM;
    }

    [Serializable]
    sealed class WingResult
    {
        public int lod;
        public float leftMotionMetres;
        public float rightMotionMetres;
        public float uncommandedMotionMetres;
    }

    [Serializable]
    sealed class LidResult
    {
        public int lod;
        public int movingMeshes;
        public float liftM;
        public float movementErrorM;
        public float stationaryErrorM;
    }

    [Serializable]
    sealed class BladeSetResult
    {
        public int lod;
        public int movingChildren;
        public int movingMeshes;
        public float shortestTravelM;
        public float returnErrorM;
        public float motherMovementM;
    }

    [Serializable]
    sealed class EruptionResult
    {
        public int lod, stones, streaks, crystals, burstBluePixels;
        public float minimumOutwardM, minimumStoneSpin, crystalDriftM, returnErrorM;
    }

    [Serializable]
    sealed class TransportResult
    {
        public int lod;
        public int lightMeshes;
        public float minimumRingRotation;
        public float returnErrorDegrees;
        public float arrivalDriftM;
        public int beamBluePixels;
    }

    [Serializable]
    sealed class IceResult
    {
        public int lod;
        public int frames;
        public float flameCoreMovementM;
        public float crownMovementM;
        public float baseMovementM;
    }

    public static void Run()
    {
        var manifest = Arg("-s4PropManifest");
        var output = Arg("-s4PropReport");
        var inputs = JsonUtility.FromJson<Inputs>(File.ReadAllText(manifest));
        var report = new Report { unity = Application.unityVersion, manifestSha256 = Sha(manifest) };
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        foreach (var asset in inputs.models.GroupBy(model => model.asset))
        {
            var levels = asset.OrderBy(model => model.lod).ToArray();
            if (!levels.Select(level => level.lod).SequenceEqual(new[] { 0, 1, 2 }))
                throw new InvalidOperationException($"道具缺档：{asset.Key}");
            var previous = int.MaxValue;
            var baseline = new Dictionary<string, Vector3>();
            foreach (var model in levels)
            {
                var instance = ImportInstance(model);
                try
                {
                    var level = Inspect(instance, model, baseline);
                    if (level.triangles >= previous)
                        throw new InvalidOperationException($"{model.asset} LOD 面数未递减");
                    previous = level.triangles;
                    report.levels.Add(level);
                    if (model.asset == Wings)
                        report.wingPivots.Add(CheckWingPivots(instance, model.lod));
                    if (model.asset == Swords)
                        report.swordFormations.Add(CheckSwordFormation(instance, model.lod, inputs.formationRig));
                    if (model.asset == Furnace)
                        report.furnaceLids.Add(CheckFurnaceLid(instance, model.lod));
                    if (model.asset == Transport)
                        report.transportDais.Add(CheckTransport(instance, model.lod, Path.GetDirectoryName(output)));
                    if (model.asset == Eruption)
                        report.iceEruptions.Add(CheckEruption(instance, model.lod, Path.GetDirectoryName(output)));
                    if (model.asset == Pouch)
                        report.spiritPouches.Add(CheckPouch(instance, model.lod));
                    if (!string.IsNullOrEmpty(model.effectAnchor))
                        report.follow.Add(CheckMovingEffect(instance, model, baseline[model.effectAnchor]));
                    if (model.asset == Ice)
                        report.iceFlames.Add(CheckIceFlame(instance, model.lod));
                    if (model.asset == GoldenBlades)
                        report.motherChildBlades.Add(CheckBladeSet(instance, model.lod));
                }
                finally
                {
                    UnityEngine.Object.DestroyImmediate(instance);
                }
            }
        }
        report.lightning = CheckBaneLightning(Path.GetDirectoryName(output));
        report.passed = inputs.models.Length > 0 && report.levels.Count == inputs.models.Length
            && report.levels.Sum(level => level.anchors.Count) == inputs.models.Sum(model => model.anchors.Length)
            && report.follow.Count == inputs.models.Count(model => !string.IsNullOrEmpty(model.effectAnchor))
            && report.wingPivots.Count == inputs.models.Count(model => model.asset == Wings)
            && report.swordFormations.Count == inputs.models.Count(model => model.asset == Swords)
            && report.furnaceLids.Count == inputs.models.Count(model => model.asset == Furnace)
            && report.iceFlames.Count == inputs.models.Count(model => model.asset == Ice)
            && report.transportDais.Count == inputs.models.Count(model => model.asset == Transport)
            && report.iceEruptions.Count == inputs.models.Count(model => model.asset == Eruption)
            && report.spiritPouches.Count == inputs.models.Count(model => model.asset == Pouch)
            && report.spiritPouches.All(row => row.passed)
            && report.motherChildBlades.Count == inputs.models.Count(model => model.asset == GoldenBlades);
        File.WriteAllText(output, JsonUtility.ToJson(report, true));
        if (!report.passed)
            throw new InvalidOperationException("道具档位、挂点或粒子随行验收数量不符");
    }

    static string Arg(string option)
    {
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, option);
        if (index < 0 || index + 1 >= args.Length)
            throw new InvalidOperationException($"缺少参数 {option}");
        return args[index + 1];
    }

    static string Sha(string path)
    {
        using var hash = SHA256.Create();
        return string.Concat(hash.ComputeHash(File.ReadAllBytes(path)).Select(value => value.ToString("x2")));
    }

    static GameObject ImportInstance(Model model)
    {
        if (Sha(model.path) != model.sourceSha256)
            throw new InvalidOperationException($"Unity 导入副本指纹不符：{model.path}");
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(model.path);
        if (!prefab)
            throw new InvalidOperationException($"Unity 未导入 GLB：{model.path}");
        return (GameObject)PrefabUtility.InstantiatePrefab(prefab);
    }

    static Transform FindAnchor(GameObject instance, string name)
    {
        var matches = instance.GetComponentsInChildren<Transform>(true).Where(node => node.name == name).ToArray();
        if (matches.Length != 1 || matches[0].GetComponent<MeshFilter>() || matches[0].GetComponent<Renderer>())
            throw new InvalidOperationException($"模型 {instance.name} 中的空挂点 {name} 缺失或重名");
        return matches[0];
    }

    static LevelResult Inspect(GameObject instance, Model model, Dictionary<string, Vector3> baseline)
    {
        var meshes = instance.GetComponentsInChildren<MeshFilter>(true).Where(filter => filter.sharedMesh).ToArray();
        var triangles = meshes.Sum(filter => Enumerable.Range(0, filter.sharedMesh.subMeshCount)
            .Where(index => filter.sharedMesh.GetTopology(index) == MeshTopology.Triangles)
            .Sum(index => (int)filter.sharedMesh.GetIndexCount(index) / 3));
        if (triangles != model.triangles || triangles <= 0)
            throw new InvalidOperationException($"{model.path} 面数 {triangles} 与 Blender {model.triangles} 不符");
        var level = new LevelResult {
            asset = model.asset, lod = model.lod, sourceSha256 = model.sourceSha256, triangles = triangles
        };
        foreach (var anchor in model.anchors)
        {
            var node = FindAnchor(instance, anchor.name);
            var actual = instance.transform.InverseTransformPoint(node.position);
            var difference = Vector3.Distance(actual, anchor.position);
            if (difference > Tolerance)
                throw new InvalidOperationException($"{model.path}/{anchor.name} 位置不符 {actual} / {anchor.position}");
            if (model.lod == 0)
                baseline.Add(anchor.name, actual);
            else if (Vector3.Distance(actual, baseline[anchor.name]) > Tolerance)
                throw new InvalidOperationException($"{model.path}/{anchor.name} 跨 LOD 偏移");
            level.anchors.Add(new AnchorResult {
                name = anchor.name, expected = anchor.position, actual = actual, differenceM = difference
            });
        }
        return level;
    }

    static BladeSetResult CheckBladeSet(GameObject instance, int lod)
    {
        var grip = FindAnchor(instance,"MotherGrip");
        grip.SetPositionAndRotation(new Vector3(2,1,3), Quaternion.Euler(14,26,51));
        var children = Enumerable.Range(1,8).Select(i => FindAnchor(instance,$"ChildBlade{i:00}")).ToArray();
        var moving = children.SelectMany(child => child.GetComponentsInChildren<MeshFilter>(true))
            .Select(filter => filter.transform).ToArray();
        var fixedParts = grip.GetComponentsInChildren<MeshFilter>(true).Select(filter => filter.transform)
            .Except(moving).ToArray();
        if (children.Any(child => child.parent != grip || child.GetComponentsInChildren<MeshFilter>().Length != 3)
            || fixedParts.Length == 0)
            throw new InvalidOperationException("金蚨子母刃缺少直属子刃或母件");
        var controller = instance.AddComponent<S4MotherChildBlades>();
        controller.Bind(grip);
        var rest = moving.Select(part => part.position).ToArray();
        var motherRest = fixedParts.Select(part => part.position).ToArray();
        controller.SetDeployed(true);
        for (var frame=0; frame<30; frame++)
            controller.Advance(1f/60f);
        var shortest = moving.Select((part,i) => Vector3.Distance(part.position,rest[i])).Min();
        var motherMovement = fixedParts.Select((part,i) => Vector3.Distance(part.position,motherRest[i])).Max();
        controller.SetDeployed(false);
        for (var frame=0; frame<30; frame++)
            controller.Advance(1f/60f);
        var error = moving.Select((part,i) => Vector3.Distance(part.position,rest[i])).Max();
        if (shortest < .19f || error > Tolerance || motherMovement > Tolerance)
            throw new InvalidOperationException($"子刃展开或收回验证失败：{shortest}/{error}/{motherMovement}");
        return new BladeSetResult { lod=lod, movingChildren=children.Length, movingMeshes=moving.Length,
            shortestTravelM=shortest, returnErrorM=error, motherMovementM=motherMovement };
    }

    static PouchResult CheckPouch(GameObject instance, int lod)
    {
        var mouth = FindAnchor(instance, "PouchMouth");
        var controller = instance.AddComponent<S4SpiritPouch>();
        controller.Bind(mouth);
        var creature = new GameObject("预置灵兽验收探针");
        try
        {
            var inactiveRequired = !controller.TryRelease(creature);
            creature.SetActive(false);
            creature.transform.SetParent(instance.transform, false);
            var start = mouth.localPosition;
            var originalPosition = instance.transform.position;
            var originalRotation = instance.transform.rotation;
            try
            {
                instance.transform.SetPositionAndRotation(new Vector3(1.2f, 1.4f, -.6f), Quaternion.Euler(17f, 42f, -32f));
                var released = controller.TryRelease(creature);
                var result = new PouchResult
                {
                    lod = lod,
                    releaseErrorM = Vector3.Distance(creature.transform.position, mouth.position),
                    mouthDriftM = Vector3.Distance(mouth.localPosition, start)
                };
                result.passed = inactiveRequired && released && creature.activeInHierarchy && creature.transform.parent == null
                    && Quaternion.Angle(creature.transform.rotation, mouth.rotation) < .05f
                    && result.releaseErrorM < Tolerance && result.mouthDriftM < Tolerance
                    && !controller.TryRelease(creature);
                return result;
            }
            finally { instance.transform.SetPositionAndRotation(originalPosition, originalRotation); }
        }
        finally { UnityEngine.Object.DestroyImmediate(creature); }
    }

    static LidResult CheckFurnaceLid(GameObject instance, int lod)
    {
        var lid = FindAnchor(instance, "LidSeat");
        var moving = lid.GetComponentsInChildren<MeshFilter>().Select(item => item.transform).ToArray();
        var stationary = instance.GetComponentsInChildren<MeshFilter>().Select(item => item.transform)
            .Except(moving).Append(FindAnchor(instance, "FurnaceMouth")).ToArray();
        var before = moving.Select(item => item.position).ToArray();
        var fixedBefore = stationary.Select(item => item.position).ToArray();
        const float lift = .14f;
        lid.position += Vector3.up * lift;
        var moveError = moving.Select((item, index) =>
            Vector3.Distance(item.position - before[index], Vector3.up * lift)).DefaultIfEmpty(1f).Max();
        var fixedError = stationary.Select((item, index) =>
            Vector3.Distance(item.position, fixedBefore[index])).Max();
        lid.position -= Vector3.up * lift;
        if (moving.Length < 4 || moveError > Tolerance || fixedError > Tolerance)
            throw new InvalidOperationException($"高阶炼丹炉开盖未分离：LOD{lod}");
        return new LidResult { lod = lod, movingMeshes = moving.Length, liftM = lift,
            movementErrorM = moveError, stationaryErrorM = fixedError };
    }

    static TransportResult CheckTransport(GameObject instance, int lod, string output)
    {
        var effect = instance.AddComponent<S4OuterSeaTransport>();
        effect.Bind();
        var beam = FindAnchor(instance, "BeamOrigin");
        var lights = beam.GetComponentsInChildren<MeshRenderer>(true);
        var bands = new[] { "OuterRingPivot", "MiddleRingPivot", "InnerRingPivot" }
            .Select(label => FindAnchor(instance, label).GetComponentsInChildren<MeshFilter>().Single().transform).ToArray();
        var rest = bands.Select(band => band.rotation).ToArray();
        var arrival = effect.ArrivalPoint.position;
        if (lights.Length != 2 || lights.Any(light => light.enabled) || effect.IsActive)
            throw new InvalidOperationException("传送阵台待机时的光柱状态错误");
        effect.Activate();
        for (var i = 0; i < 72; i++)
            effect.Advance(1f / 60f);
        var result = new TransportResult {
            lod = lod, lightMeshes = lights.Count(light => light.enabled),
            arrivalDriftM = Vector3.Distance(arrival, effect.ArrivalPoint.position),
            minimumRingRotation = bands.Select((band, i) => Quaternion.Angle(rest[i], band.rotation)).Min()
        };
        if (result.lightMeshes != 2 || result.minimumRingRotation < 10f || result.arrivalDriftM > Tolerance)
            throw new InvalidOperationException($"悬环、光柱或落点的启阵状态错误：LOD{lod}");
        effect.Activate();
        if (bands.Select((band, i) => Quaternion.Angle(rest[i], band.rotation)).Max() > .05f)
            throw new InvalidOperationException("传送阵二次触发时悬环初始姿态错误");
        effect.Advance(S4OuterSeaTransport.Duration);
        result.returnErrorDegrees = bands.Select((band, i) => Quaternion.Angle(rest[i], band.rotation)).Max();
        if (effect.IsActive || lights.Any(light => light.enabled) || result.returnErrorDegrees > .05f)
            throw new InvalidOperationException("传送阵结束后没有回到待机状态");
        if (lod == 0)
            result.beamBluePixels = CaptureBlueEffect(instance, lights, output, "transport", new Vector3(0, 1.65f, 0), 2.8f,
                () => { effect.Activate(); effect.Advance(S4OuterSeaTransport.Duration / 2f); }, effect.StopEffect);
        return result;
    }

    static EruptionResult CheckEruption(GameObject instance, int lod, string output)
    {
        var effect = instance.AddComponent<S4IceEruption>();
        effect.Bind();
        var center = FindAnchor(instance, "BurstOrigin");
        var crystals = FindAnchor(instance, "CrystalRoot").GetComponentsInChildren<MeshRenderer>(true);
        var fragments = center.GetComponentsInChildren<MeshRenderer>(true);
        var stones = fragments.Where(bit => bit.name.StartsWith("StoneChip", StringComparison.Ordinal)).ToArray();
        var rest = fragments.Select(bit => bit.transform.position).ToArray();
        var crystalRest = crystals.Select(bit => bit.transform.position).ToArray();
        var stoneRotations = stones.Select(bit => bit.transform.rotation).ToArray();
        var result = new EruptionResult { lod = lod, crystals = crystals.Length, stones = stones.Length,
            streaks = fragments.Count(bit => bit.name.StartsWith("IceStreak", StringComparison.Ordinal)) };
        if (result.crystals != 11 || result.stones != 14 || result.streaks != 20 ||
            effect.IsPlaying || fragments.Any(bit => bit.enabled) || crystals.Any(bit => !bit.enabled))
            throw new InvalidOperationException("冰坑高晶与待机飞石的分组或可见性错误");
        effect.Play();
        for (var frame = 0; frame < 36; frame++)
            effect.Advance(1f / 60f);
        result.minimumOutwardM = fragments.Select((bit, i) =>
            Vector3.Distance(bit.transform.position, center.position) - Vector3.Distance(rest[i], center.position)).Min();
        result.minimumStoneSpin = stones.Select((bit, i) => Quaternion.Angle(stoneRotations[i], bit.transform.rotation)).Min();
        result.crystalDriftM = crystals.Select((bit, i) => Vector3.Distance(crystalRest[i], bit.transform.position)).Max();
        if (!effect.IsPlaying || fragments.Any(bit => !bit.enabled) || result.minimumOutwardM < .3f ||
            result.minimumStoneSpin < 20f || result.crystalDriftM > Tolerance)
            throw new InvalidOperationException($"冰焰爆散方向、翻转或坑沿晶簇有误：LOD{lod}");
        effect.Play();
        var replayError = fragments.Select((bit, i) => Vector3.Distance(rest[i], bit.transform.position)).Max();
        effect.Advance(S4IceEruption.Duration);
        result.returnErrorM = fragments.Select((bit, i) => Vector3.Distance(rest[i], bit.transform.position)).Max();
        if (effect.IsPlaying || fragments.Any(bit => bit.enabled) || replayError > Tolerance || result.returnErrorM > Tolerance)
            throw new InvalidOperationException("冰焰爆散复位或重复触发失败");
        if (lod == 0)
            result.burstBluePixels = CaptureBlueEffect(instance, fragments, output, "ice-eruption", new Vector3(-.32f, .77f, 0), 1.95f,
                () => { effect.Play(); effect.Advance(.62f); }, effect.StopEffect);
        return result;
    }

    static int CaptureBlueEffect(GameObject instance, MeshRenderer[] moving, string output, string prefix,
        Vector3 localAim, float size, Action play, Action stop)
    {
        const int baseLayer = 27, effectLayer = 28;
        foreach (var mesh in instance.GetComponentsInChildren<MeshRenderer>(true))
            mesh.gameObject.layer = baseLayer;
        foreach (var mesh in moving)
            mesh.gameObject.layer = effectLayer;
        var rig = new GameObject("道具特效验收摄影");
        var camera = rig.AddComponent<Camera>();
        var frame = new RenderTexture(400, 400, 24);
        var pixels = new Texture2D(400, 400, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        try
        {
            var aim = instance.transform.TransformPoint(localAim);
            camera.transform.position = aim + new Vector3(4f, 2.5f, -7f);
            camera.transform.LookAt(aim);
            camera.orthographic = true;
            camera.orthographicSize = size;
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(.025f, .025f, .025f);
            camera.targetTexture = frame;
            var lamp = new GameObject("道具验收侧光").AddComponent<Light>();
            lamp.transform.SetParent(rig.transform, false);
            lamp.transform.rotation = Quaternion.Euler(50f, -34f, 0f);
            lamp.type = LightType.Directional;
            lamp.intensity = 1.25f;
            lamp.cullingMask = (1 << baseLayer) | (1 << effectLayer);
            int Capture(bool effectOnly, string file)
            {
                camera.cullingMask = effectOnly ? 1 << effectLayer : lamp.cullingMask;
                camera.Render();
                RenderTexture.active = frame;
                pixels.ReadPixels(new Rect(0, 0, frame.width, frame.height), 0, 0);
                pixels.Apply();
                if (file != null)
                    File.WriteAllBytes(Path.Combine(output, file), pixels.EncodeToPNG());
                return pixels.GetPixels32().Count(p => p.b > 72 && p.b > p.r + 20 && p.g > p.r + 8);
            }
            Capture(false, prefix + "-standby.png");
            var idle = Capture(true, null);
            play();
            Capture(false, prefix + "-active.png");
            var lit = Capture(true, null);
            stop();
            if (idle != 0 || lit < 100 || moving.Any(bit => bit.enabled))
                throw new InvalidOperationException($"{prefix} 实拍蓝光像素不足或未熄灭：{idle}/{lit}");
            return lit;
        }
        finally
        {
            camera.targetTexture = null;
            RenderTexture.active = previous;
            UnityEngine.Object.DestroyImmediate(rig);
            UnityEngine.Object.DestroyImmediate(pixels);
            UnityEngine.Object.DestroyImmediate(frame);
        }
    }

    static IceResult CheckIceFlame(GameObject instance, int lod)
    {
        var flameBase = FindAnchor(instance, "FlameBase");
        var core = FindAnchor(instance, "FlameCore");
        var crown = FindAnchor(instance, "FlameCrown");
        var rhythm = instance.AddComponent<S4IceFlameMotion>();
        rhythm.Bind(core, crown);
        var flameMesh = core.GetComponentsInChildren<MeshFilter>()
            .First(item => item.name == "FlameHeart");
        var tip = flameMesh.sharedMesh.bounds.max;
        var startMesh = flameMesh.transform.TransformPoint(tip);
        var startCrown = crown.position;
        var startBase = flameBase.position;
        var result = new IceResult { lod = lod, frames = 60 };
        for (var index = 0; index < result.frames; index++)
        {
            rhythm.Sample(index / 60f);
            result.flameCoreMovementM = Mathf.Max(result.flameCoreMovementM,
                Vector3.Distance(flameMesh.transform.TransformPoint(tip), startMesh));
            result.crownMovementM = Mathf.Max(result.crownMovementM, Vector3.Distance(crown.position, startCrown));
            result.baseMovementM = Mathf.Max(result.baseMovementM, Vector3.Distance(flameBase.position, startBase));
        }
        if (result.flameCoreMovementM < .04f || result.crownMovementM < .025f || result.baseMovementM > Tolerance)
            throw new InvalidOperationException($"乾蓝冰焰的焰心或焰顶未实际移动：LOD{lod}");
        return result;
    }

    static FollowResult CheckMovingEffect(GameObject instance, Model model, Vector3 expected)
    {
        var node = FindAnchor(instance, model.effectAnchor);
        var effect = new GameObject("Attached Particle Probe");
        effect.transform.SetParent(node, false);
        var particles = effect.AddComponent<ParticleSystem>();
        particles.useAutoRandomSeed = false;
        particles.randomSeed = 52819;
        var main = particles.main;
        main.simulationSpace = ParticleSystemSimulationSpace.Local;
        main.startLifetime = 1.0f;
        main.startSpeed = .03f;
        var emission = particles.emission;
        emission.rateOverTime = 24f;

        var original = Physics.simulationMode;
        Physics.simulationMode = SimulationMode.Script;
        var root = instance.transform;
        var body = instance.AddComponent<Rigidbody>();
        body.useGravity = false;
        body.linearVelocity = new Vector3(.41f, .26f, -.31f);
        body.angularVelocity = new Vector3(.8f, 1.7f, -.3f);
        var initialModel = root.position;
        var initialRotation = root.rotation;
        var initialEffect = effect.transform.position;
        var result = new FollowResult { asset = model.asset, lod = model.lod, anchor = model.effectAnchor };
        try
        {
            for (var frame = 0; frame < 24; frame++)
            {
                Physics.Simulate(.02f);
                result.physicsSteps++;
                result.maxAttachmentErrorM = Mathf.Max(result.maxAttachmentErrorM,
                    Vector3.Distance(effect.transform.position, root.TransformPoint(expected)));
            }
            particles.Simulate(.6f, true, true, true);
            result.emittedParticles = particles.particleCount;
            result.modelMovementM = Vector3.Distance(initialModel, root.position);
            result.modelRotationDegrees = Quaternion.Angle(initialRotation, root.rotation);
            result.totalEffectMovementM = Vector3.Distance(initialEffect, effect.transform.position);
        }
        finally
        {
            Physics.simulationMode = original;
        }
        if (result.modelMovementM < .1f || result.modelRotationDegrees < 10
            || result.totalEffectMovementM < .1f || result.maxAttachmentErrorM > Tolerance || result.emittedParticles == 0)
            throw new InvalidOperationException($"粒子挂点未随实体移动：{model.path} / {JsonUtility.ToJson(result)}");
        return result;
    }

    static WingResult CheckWingPivots(GameObject instance, int lod)
    {
        var pivots = new[] { FindAnchor(instance, "LeftWingPivot"), FindAnchor(instance, "RightWingPivot") };
        var tips = pivots.Select(pivot => pivot.GetComponentsInChildren<MeshFilter>()
            .Where(filter => filter.sharedMesh)
            .Select(filter => (node: filter.transform, point: filter.sharedMesh.bounds.center))
            .OrderByDescending(item => Vector3.Distance(item.node.TransformPoint(item.point), pivot.position))
            .First()).ToArray();
        var mount = FindAnchor(instance, "BackMount");
        var mountPosition = mount.position;
        var initial = tips.Select(tip => tip.node.TransformPoint(tip.point)).ToArray();
        var movements = new float[pivots.Length];
        var leaked = 0f;
        for (var side = 0; side < pivots.Length; side++)
        {
            var rotation = pivots[side].localRotation;
            pivots[side].localRotation = rotation * Quaternion.AngleAxis(27f, Vector3.up);
            var other = 1 - side;
            movements[side] = Vector3.Distance(initial[side], tips[side].node.TransformPoint(tips[side].point));
            leaked = Mathf.Max(leaked, Vector3.Distance(initial[other], tips[other].node.TransformPoint(tips[other].point)),
                Vector3.Distance(mountPosition, mount.position));
            pivots[side].localRotation = rotation;
        }
        if (movements.Any(distance => distance < .25f) || leaked > Tolerance)
            throw new InvalidOperationException($"风雷翅两侧枢轴串动或未带动网格：LOD{lod}");
        return new WingResult {
            lod = lod, leftMotionMetres = movements[0], rightMotionMetres = movements[1],
            uncommandedMotionMetres = leaked,
        };
    }

    static SwordResult CheckSwordFormation(GameObject instance, int lod, Model rig)
    {
        if (!SystemInfo.supportsInstancing)
            throw new InvalidOperationException("当前 Unity 图形设备不支持 GPU 实例化");
        var first = new Matrix4x4[S4SwordFormation.SwordCount];
        var next = new Matrix4x4[first.Length];
        S4SwordFormation.SetPlacements(first, 0f, Matrix4x4.identity);
        S4SwordFormation.SetPlacements(next, .8f, Matrix4x4.identity);
        var positions = first.Select(matrix => matrix.MultiplyPoint3x4(Vector3.zero)).ToArray();
        var spacing = positions.SelectMany((p, index) => positions.Skip(index + 1)
            .Select(other => Vector3.Distance(p, other))).Min();
        var motion = next.Select((matrix, index) =>
            Vector3.Distance(matrix.MultiplyPoint3x4(Vector3.zero), positions[index])).Min();
        if (spacing < .35f || motion < .5f)
            throw new InvalidOperationException($"剑阵间距或移动不足：LOD{lod}");
        var scene = new GameObject("Sword Formation Probe");
        try
        {
            var formation = scene.AddComponent<S4SwordFormation>();
            formation.SetPrototype(instance);
            formation.SamplePlacements(first, .8f);
            if (formation.FormationCenter != scene.transform)
                throw new InvalidOperationException("旧场景应继续以剑阵自己的坐标定位");
            var importedRig = ImportInstance(rig);
            importedRig.transform.SetParent(scene.transform, false);
            if (importedRig.GetComponentsInChildren<Renderer>(true).Length != 0)
                throw new InvalidOperationException("游戏阵心不应附带原片未证实的实体");
            var focus = FindAnchor(importedRig, "SwordLightFocus");
            var center = focus.parent;
            if (!center || Vector3.Distance(focus.localPosition, new Vector3(0, 2.3f, 0)) > Tolerance)
                throw new InvalidOperationException("大庚剑阵挂点层级或剑光高度错误");
            formation.FormationCenter = center;
            center.SetPositionAndRotation(new Vector3(17f, 4f, -11f), Quaternion.Euler(8f, 64f, 18f));
            formation.SamplePlacements(next, .8f);
            var error = 0f;
            var relocated = 0;
            for (var i = 0; i < first.Length; i++)
            {
                var original = first[i].MultiplyPoint3x4(Vector3.zero);
                var actual = next[i].MultiplyPoint3x4(Vector3.zero);
                error = Mathf.Max(error, Vector3.Distance(actual, center.TransformPoint(original)));
                if (Vector3.Distance(original, actual) > 5f)
                    relocated++;
            }
            if (error > Tolerance || relocated != S4SwordFormation.SwordCount)
                throw new InvalidOperationException($"阵心移动后飞剑位置不符：{error} 米 / {relocated} 柄");
            var draws = formation.Submit(.8f);
            if (draws < 1 || draws > 8)
                throw new InvalidOperationException($"飞剑网格实例化拆批过多：LOD{lod} / {draws}");
            return new SwordResult {
                lod = lod, instances = positions.Length, instancedDraws = draws,
                minimumSpacingMetres = spacing, smallestMotionMetres = motion,
                relocatedSwords = relocated, maximumPlacementErrorM = error,
            };
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(scene);
        }
    }

    static LightningResult CheckBaneLightning(string output)
    {
        var shader = Shader.Find("WorldModel/S4BaneLightning");
        if (!shader || !shader.isSupported)
            throw new InvalidOperationException("辟邪神雷着色器不可用");
        const int previewLayer = 29;
        var stage = new GameObject("Bane Lightning Probe") { layer = previewLayer };
        var material = new Material(shader);
        var frame = new RenderTexture(512, 288, 16);
        var pixels = new Texture2D(frame.width, frame.height, TextureFormat.RGB24, false);
        var original = RenderTexture.active;
        try
        {
            var caster = new GameObject("Character Hand").transform;
            var target = new GameObject("Captive").transform;
            caster.SetParent(stage.transform);
            target.SetParent(stage.transform);
            caster.position = new Vector3(-2f, .5f, 0f);
            target.position = new Vector3(2f, .7f, 0f);
            var camera = new GameObject("Evidence Camera").AddComponent<Camera>();
            camera.transform.SetParent(stage.transform);
            camera.transform.position = new Vector3(.45f, 1f, -8f);
            camera.orthographic = true;
            camera.orthographicSize = 2.8f;
            camera.clearFlags = CameraClearFlags.SolidColor;
            camera.backgroundColor = new Color(.02f, .025f, .04f);
            camera.cullingMask = 1 << previewLayer;
            camera.targetTexture = frame;

            var effect = stage.AddComponent<S4BaneLightning>();
            effect.Play(caster, target, material);
            effect.Sample(.15f);
            var bolt = stage.GetComponentsInChildren<LineRenderer>().Where(line => line.enabled).ToArray();
            var spine = bolt.First(line => line.positionCount == 17);
            if (bolt.Length != 6 || Vector3.Distance(spine.GetPosition(0), caster.position) > Tolerance ||
                Vector3.Distance(spine.GetPosition(spine.positionCount - 1), target.position) > Tolerance)
                throw new InvalidOperationException("辟邪神雷未连接发射点和目标");
            CaptureLightning("lightning-bolt.png", output, camera, frame, pixels);

            target.position += new Vector3(-1.2f, .21f, .1f);
            effect.Sample(.65f);
            var loops = stage.GetComponentsInChildren<LineRenderer>().Where(line => line.enabled).ToArray();
            var radii = loops.SelectMany(line => Enumerable.Range(0, line.positionCount).Select(index =>
                Vector3.Distance(line.GetPosition(index), target.position))).ToArray();
            var gold = CaptureLightning("lightning-net.png", output, camera, frame, pixels);
            effect.Sample(2f);
            if (loops.Length != 15 || loops.Any(line => !line.loop)
                || radii.Min() < 1.05f || radii.Max() > 1.27f || gold < 100 || stage.GetComponentsInChildren<LineRenderer>().Any(line => line.enabled))
                throw new InvalidOperationException("辟邪神雷网未闭合、未跟随或未正确结束");
            return new LightningResult { branches = bolt.Length - 1, loops = loops.Length,
                goldPixels = gold, maximumTargetRadius = radii.Max() };
        }
        finally
        {
            RenderTexture.active = original;
            UnityEngine.Object.DestroyImmediate(stage);
            UnityEngine.Object.DestroyImmediate(pixels);
            UnityEngine.Object.DestroyImmediate(frame);
            UnityEngine.Object.DestroyImmediate(material);
        }
    }

    static int CaptureLightning(string name, string output, Camera camera, RenderTexture frame, Texture2D pixels)
    {
        camera.Render();
        RenderTexture.active = frame;
        pixels.ReadPixels(new Rect(0, 0, frame.width, frame.height), 0, 0);
        pixels.Apply();
        File.WriteAllBytes(Path.Combine(output, name), pixels.EncodeToPNG());
        return pixels.GetPixels32().Count(color => color.r > 100 && color.g > 55 && color.r > color.b + 30);
    }
}
