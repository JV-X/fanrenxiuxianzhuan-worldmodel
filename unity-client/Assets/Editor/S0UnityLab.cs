using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Unity.Collections;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using UnityEngine.Rendering;
using UnityEngine.SceneManagement;

public static class S0UnityLab
{
    const string Generated = "Assets/S0Generated";
    const string ScenePath = Generated + "/S0Lab.unity";
    static readonly string[] Required = { "MoJiao", "HanLi", "FlyingSword", "Pine", "RidgeRock", "StoneSteps" };
    static readonly string[] VariantGroups = { "Pine", "RidgeRock" };
    static readonly string[] HumanBoneNames = HumanTrait.BoneName;
    static readonly (string action, string[] names)[] RequiredMotions = {
        ("idle", new[] { "idle", "breathingidle" }),
        ("walk", new[] { "walk", "walking" }),
        ("run", new[] { "run", "running", "fastrun" }),
        ("stop", new[] { "stop", "runningstop", "runstop" }),
        ("jump", new[] { "jump", "jumping" }),
        ("swim", new[] { "swim", "swimming" }),
        ("sword-swing", new[] { "swordswing", "swordslash" }),
        ("hit-reaction", new[] { "hitreaction", "hitreact" }),
        ("fall-forward", new[] { "fallforward", "forwardfall" }),
        ("fall-backward", new[] { "fallbackward", "backwardfall" }),
        ("fall-left", new[] { "fallleft", "leftfall" }),
        ("fall-right", new[] { "fallright", "rightfall" }),
        ("sword-stance", new[] { "swordstance" }),
    };

    [Serializable]
    sealed class Report
    {
        public string mode;
        public string unityVersion;
        public string graphicsDevice;
        public string scene = ScenePath;
        public string automatedStatus;
        public string s0Status;
        public AssetResult[] assets;
        public string[] missingRequiredAssets;
        public string[] failedAutomatedChecks;
        public S0MoJiaoEvidence.Result moJiaoMotion;
        public SwordFlightResult swordFlight;
        public WindResult wind;
        public HitTransitionResult hitTransition;
        public StairResult stairs;
        public MotionResult[] motions;
        public MotionRequirement[] requiredMotions;
        public string[] pendingMotionGrounding;
        public RagdollResult[] falls;
        public S0LodCheck.Result[] lods;
        public string[] screenshots;
        public string[] pendingManual;
    }

    [Serializable]
    sealed class AssetResult
    {
        public string slot;
        public string importedSource;
        public string status;
        public int renderers;
        public int triangles;
        public int skinnedRenderers;
        public int bones;
        public int texturedMaterials;
        public bool humanoidAvatar;
        public S4HanLiToeCheck.Result[] toeFlex;
        public string rigStatus;
        public Vector3 boundsMin;
        public Vector3 boundsSize;
        public float floorOffset;
    }

    [Serializable]
    sealed class StairResult
    {
        public string status;
        public string colliderSource;
        public int meshColliders;
        public int samples;
        public float distance;
        public float firstSurface;
        public float lastSurface;
        public float highestCapsuleBase;
        public float largestHeightIncrease;
        public Vector3 finalCapsuleBase;
        public TreadResult[] treads = Array.Empty<TreadResult>();
    }

    [Serializable]
    sealed class TreadResult
    {
        public float rise;
        public float start;
        public float end;
    }

    [Serializable]
    sealed class MotionResult
    {
        public string name;
        public string source;
        public string status;
        public float clipSeconds;
        public bool humanoid;
        public float leftFootTravel;
        public float rightFootTravel;
        public float meshVertexTravel;
        public float minFootHeight;
        public float minMeshBottom;
        public float maxMeshBottom;
        public float firstPoseOffset;
        public S0ShoeGrounding.Result grounding;
    }

    [Serializable]
    sealed class MotionRequirement
    {
        public string action;
        public string preferredFile;
        public string status;
        public string[] files;
    }

    [Serializable]
    sealed class SwordFlightResult
    {
        public string status;
        public string poseSource;
        public float placementYawAdjustment;
        public Vector3[] restContactLocations;
        public bool[] restContactMask;
        public float turnDegrees;
        public float turnSeconds;
        public int sampledFrames;
        public int supportedFrames;
        public float minClearance;
        public float maxClearance;
        public int heelForefootSupportedFrames;
        public float minHeelForefootClearance;
        public float maxHeelForefootClearance;
        public string visualStatus;
    }

    [Serializable]
    sealed class WindResult
    {
        public string status;
        public string[] missingParts;
        public string[] drivenParts;
        public Vector3 direction;
        public int sampledFrames;
        public float[] partTipTravelMetres;
        public float maxMeshTravelMetres;
        public string visualStatus;
        public string onSwordStatus;
        public string onSwordPose;
        public float[] onSwordTipTravelMetres;
        public float onSwordMaxMeshTravelMetres;
    }

    [Serializable]
    sealed class HitTransitionResult
    {
        public string status;
        public string source;
        public float switchAtSeconds;
        public int transferredBodies;
        public float maxPositionJumpMetres;
        public float maxRotationJumpDegrees;
        public float maxInheritedSpeed;
        public int targetContactsAfterHandoff;
        public string visualStatus;
    }

    [Serializable]
    sealed class RagdollResult
    {
        public string test;
        public string status;
        public int bodies;
        public string targetCollider;
        public int contactColliders;
        public int otherContactColliders;
        public string[] targetContactBones;
        public string[] otherContactBones;
        public bool rootOverTarget;
        public Vector3 targetSize;
        public float minimumRadiusMetres;
        public float maximumRadiusMetres;
        public int skinConvexColliders;
        public float skinMinClearanceMetres;
        public int skinSampleCount;
        public int skinBelowTargetCount;
        public bool waterlineMeasured;
        public float waterlineMetres;
        public int skinBelowWaterlineCount;
        public string skinFitStatus;
        public float lowestBounds;
        public float highestBounds;
        public float lowestColliderGroundDifference;
        public float seconds;
    }

    sealed class Slot
    {
        public AssetResult report;
        public Transform model;
    }

    [MenuItem("S0/打开验收场")]
    public static void Open()
    {
        if (!File.Exists(ScenePath))
        {
            Debug.Log("请先在仓库运行 tools/asset_pipeline/run_unity_lab.sh，生成验收场。");
            return;
        }
        if (EditorSceneManager.SaveCurrentModifiedScenesIfUserWantsTo())
            EditorSceneManager.OpenScene(ScenePath);
    }

    public static void RunBatch()
    {
        var args = Environment.GetCommandLineArgs();
        var mode = RequireArgument(args, "-s0Mode");
        var output = RequireArgument(args, "-s0Output");
        Directory.CreateDirectory(output);

        if (SystemInfo.graphicsDeviceType == GraphicsDeviceType.Null)
            throw new InvalidOperationException("Unity 无可用图形设备，无法生成实机截图。");

        ConfigureFbxImporters();
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        BuildEnvironment(out var stepsPosition, out var slopeAnchor, out var dragonSlopeAnchor, out var waterAnchor,
            out var flatGround, out var slopeCollider, out var dragonSlopeCollider, out var waterCollider);
        var assets = new List<Slot>();
        var positions = new[] {
            new Vector3(-5.2f, 0, 2f), new Vector3(-3.3f, 0, -2.2f), new Vector3(-1.25f, 0.55f, -2.2f),
            new Vector3(0.2f, 0, 6.8f), new Vector3(6.6f, 0, 0f), stepsPosition };
        for (var i = 0; i < Required.Length; i++)
            assets.Add(Import(Required[i], positions[i]));

        for (var group = 0; group < VariantGroups.Length; group++)
        {
            for (var i = 1; i <= 5; i++)
            {
                var slot = Import($"{VariantGroups[group]}-{i:00}", Vector3.zero);
                if (mode != "baseline" || slot.model)
                    assets.Add(slot);
            }
        }

        var provenance = mode == "baseline" ? Array.Empty<S0LodCheck.Provenance>() : S0LodCheck.ReadProvenance(output);
        var lods = mode == "baseline" ? Array.Empty<S0LodCheck.Result>() : assets
            .Where(slot => slot.report.slot.StartsWith("Pine", StringComparison.Ordinal) ||
                slot.report.slot.StartsWith("RidgeRock", StringComparison.Ordinal))
            .Select(slot => S0LodCheck.SetUp(slot.report.slot, slot.model, Generated + "/LOD",
                provenance.FirstOrDefault(entry => entry.slot == slot.report.slot)))
            .ToArray();
        var lodsPassed = lods.Length == 12 && lods.All(result => result.status == "PASS");
        var pineRow = ArrangeVariants(assets, "Pine", 18f);
        var rockRow = ArrangeVariants(assets, "RidgeRock", 28f);
        var hanLi = assets[1];
        var hanLiAnimator = EnsureAvatar(hanLi.model);
        hanLi.report.humanoidAvatar = hanLiAnimator && hanLiAnimator.avatar && hanLiAnimator.avatar.isHuman && hanLiAnimator.avatar.isValid;
        if (hanLi.report.humanoidAvatar)
            hanLi.report.toeFlex = S4HanLiToeCheck.Measure(hanLi.model, hanLiAnimator);
        hanLi.report.rigStatus = RigStatus(hanLi, true);
        assets[0].report.rigStatus = RigStatus(assets[0], false);
        var moJiao = assets[0];
        var dragonMotionReport = S0MoJiaoEvidence.Validate(moJiao.model, moJiao.report.importedSource,
            Generated + "/Imports/MoJiao.motion.json", out var dragonMotion, out var dragonMotionAsset);

        var stepModel = assets[5].model;
        var colliders = stepModel ? AddStairColliders(stepModel) : Array.Empty<MeshCollider>();
        AddSceneSolidColliders(assets);
        var hanLiSolidCollider = AddActorSolidCollider(hanLi.model, "韩立实体碰撞", false);
        var moJiaoSolidCollider = AddActorSolidCollider(moJiao.model, "墨蛟实体碰撞", true);
        var stepBounds = stepModel ? RendererBounds(stepModel.gameObject) : new Bounds(stepsPosition, Vector3.zero);
        var controller = CreateProbe(new Vector3(stepsPosition.x, 0.02f, stepBounds.min.z - 0.8f));
        var stairs = ProbeStairs(controller, stepBounds, stepsPosition.y, colliders);
        var cameraPositions = new[] {
            ("01-全场", new Vector3(12, 9, -13), new Vector3(0, 0.7f, 2f)),
            ("02-韩立正轴", new Vector3(0, 0.22f, 1.1f), Vector3.zero),
            ("03-韩立背侧", new Vector3(0.76f, 0.18f, -0.9f), Vector3.zero),
            ("04-墨蛟正侧", new Vector3(0.8f, 0.44f, 0.9f), Vector3.zero),
            ("05-墨蛟反侧", new Vector3(-0.9f, 0.3f, -0.8f), Vector3.zero),
            ("06-石阶与松石", new Vector3(8f, 5.2f, -6.8f), new Vector3(4.8f, 0.7f, 0.8f)),
            ("07-斜坡", new Vector3(-13f, 4.1f, -5.8f), new Vector3(-9.6f, 0.7f, -2.6f)),
            ("08-浅水", new Vector3(28f, 8f, -11f), new Vector3(19.5f, 0.15f, -5.5f)),
            ("09-松树变体", new Vector3(0f, 15f, 6.6f), new Vector3(0f, 2.5f, 18f)),
            ("13-山石变体", new Vector3(0f, 8f, 22f), new Vector3(0f, .65f, 28f)),
            ("14-飞剑", new Vector3(0.5f, 0.7f, 1f), Vector3.zero),
            ("16-御剑", new Vector3(3f, 4f, -8f), new Vector3(1f, 2.9f, -5.8f)),
            ("17-墨蛟长坡", new Vector3(-26f, 8.6f, -13.6f), new Vector3(-20f, 2f, -3.6f)),
            ("18-韩立阵风", new Vector3(-2f, 2.4f, -4f), positions[1]),
            ("19-受击转物理", new Vector3(-12.6f, 4f, -5.4f), new Vector3(-9.2f, 1.6f, -2.1f)),
        };
        var cameras = cameraPositions.Select(view => MakeCamera(view.Item1, view.Item2, view.Item3)).ToArray();
        for (var i = 1; i < 5; i++)
        {
            var asset = assets[i < 3 ? 1 : 0];
            if (asset.model)
                Frame(cameras[i], RendererBounds(asset.model.gameObject), cameraPositions[i].Item2);
            else
                cameras[i].transform.LookAt(positions[i < 3 ? 1 : 0]);
        }

        FrameRow(cameras[8], pineRow);
        FrameRow(cameras[9], rockRow, 1f);
        var sword = assets[2].model;
        if (sword)
            Frame(cameras[10], RendererBounds(sword.gameObject), cameraPositions[10].Item2);

        var motionInputs = ListMotions().ToArray();
        var swordStand = motionInputs.Where(input => MotionName(input.source) == "swordstance")
            .SelectMany(input => input.clips).FirstOrDefault(clip => clip.humanMotion);
        var hitClip = motionInputs.Where(input => MotionName(input.source) is "hitreaction" or "hitreact")
            .SelectMany(input => input.clips).FirstOrDefault(clip => clip.humanMotion);
        var hitAnchor = new GameObject("韩立受击站位").transform;
        Physics.SyncTransforms();
        var hitRay = new Ray(slopeAnchor.position + Vector3.up * 3, Vector3.down);
        hitAnchor.position = slopeCollider.Raycast(hitRay, out var hitPoint, 8f)
            ? hitPoint.point + Vector3.up * .025f : slopeAnchor.position;
        var controls = new GameObject("验收控制").AddComponent<S0LabControls>();
        controls.cameras = cameras;
        controls.stairProbe = controller;
        controls.hanLi = hanLi.model;
        controls.moJiao = assets[0].model;
        controls.moJiaoMotionContract = dragonMotionAsset;
        controls.hanLiAnimator = hanLiAnimator;
        controls.flyingSword = sword;
        controls.swordStandingClip = swordStand;
        controls.hitReactionClip = hitClip;
        controls.hitReactionAnchor = hitAnchor;
        controls.flightViewIndex = 11;
        controls.dragonSlopeViewIndex = 12;
        var preferredOrder = new[] {
            "idle", "walk", "run", "stop", "jump", "swordswing", "swordstance",
            "hitreaction", "fallbackward", "fallforward", "fallleft", "fallright", "swim",
        };
        var humanMotionEntries = motionInputs
            .SelectMany(input => input.clips.Where(clip => clip.humanMotion).Select(clip => (input.source, clip)))
            .OrderBy(entry => {
                var key = MotionName(entry.source);
                var idx = Array.IndexOf(preferredOrder, key);
                return idx >= 0 ? idx : preferredOrder.Length;
            })
            .ThenBy(entry => entry.source, StringComparer.Ordinal)
            .ToArray();
        controls.motions = humanMotionEntries.Select(entry => entry.clip).ToArray();
        controls.motionSources = humanMotionEntries.Select(entry => entry.source).ToArray();
        controls.slopeAnchor = slopeAnchor;
        controls.dragonSlopeAnchor = dragonSlopeAnchor;
        controls.waterAnchor = waterAnchor;
        controls.groundFloor = flatGround;
        controls.hanLiSolidCollider = hanLiSolidCollider;
        controls.moJiaoSolidCollider = moJiaoSolidCollider;
        if (sword)
            controls.swordViewIndex = 10;
        controls.SelectView(0);
        var clothIndex = Array.IndexOf(args, "-s4HanLiCloth");
        S4HanLiClothCheck clothCheck = null;
        if (clothIndex >= 0)
        {
            if (clothIndex + 1 >= args.Length || !hanLi.report.humanoidAvatar)
                throw new InvalidOperationException("宽袍验收缺少模式或有效的韩立 Humanoid Avatar。");
            var clothMode = args[clothIndex + 1];
            var skin = hanLi.model.GetComponentsInChildren<SkinnedMeshRenderer>().Single(renderer => renderer.sharedMesh);
            var clearance = skin.gameObject.AddComponent<S4HanLiClothClearance>();
            clearance.Configure(hanLiAnimator, skin, clothMode != "baseline");
            clothCheck = controls.gameObject.AddComponent<S4HanLiClothCheck>();
            clothCheck.lab = controls;
            clothCheck.clearance = clearance;
            clothCheck.corrected = clothMode != "baseline";
            using var sha = System.Security.Cryptography.SHA256.Create();
            clothCheck.digest = BitConverter.ToString(sha.ComputeHash(File.ReadAllBytes(hanLi.report.importedSource)))
                .Replace("-", "").ToLowerInvariant();
        }
        EditorSceneManager.SaveScene(scene, ScenePath);

        if (clothCheck)
        {
            var clothCamera = MakeCamera("韩立宽袍核片", hanLi.model.position + new Vector3(1.9f, 1.34f, 1.84f),
                hanLi.model.position + new Vector3(0, .91f, 0));
            clothCamera.enabled = false;
            var cloth = clothCheck.Measure((action, frame, actor) => {
                clothCamera.transform.position = actor.position + new Vector3(1.9f, 1.34f, 1.84f);
                clothCamera.transform.LookAt(actor.position + Vector3.up * .91f);
                return S0MoJiaoEvidence.CaptureActorPose(actor, clothCamera, $"s4-cloth-{action}-{frame:000}", output);
            });
            UnityEngine.Object.DestroyImmediate(clothCamera.gameObject);
            File.WriteAllText(Path.Combine(output, "han-li-cloth.json"), JsonUtility.ToJson(cloth, true));
        }

        var screenshots = new List<string>();
        for (var i = 0; i < cameras.Length; i++)
        {
            if (i is 1 or 2 && !hanLi.model)
                continue;
            if (i is 3 or 4 && !assets[0].model)
                continue;
            if (i == 8 && pineRow.size == Vector3.zero || i == 9 && rockRow.size == Vector3.zero)
                continue;
            if (i == 10 && !sword || i == 11 || i >= 13)
                continue;
            screenshots.Add(Capture(cameras[i], cameras[i].name, output));
        }

        if (stairs.status == "PASS")
        {
            var probeStart = controller.transform.position;
            controller.enabled = false;
            controller.transform.position = stairs.finalCapsuleBase;
            screenshots.Add(Capture(cameras[5], "12-石阶通行终点", output));
            controller.transform.position = probeStart;
            controller.enabled = true;
        }
        S0MoJiaoEvidence.Capture(dragonMotionReport, dragonMotion, moJiao.model, output, screenshots);
        var motions = new List<MotionResult>();
        foreach (var (source, clips) in motionInputs)
        {
            if (clips.Length == 0)
                motions.Add(new MotionResult { source = source, status = "CLIP_MISSING" });
            foreach (var clip in clips)
                motions.Add(SampleMotion(hanLi, hanLiAnimator, clip, source, flatGround, cameras[1], output, motions.Count, screenshots));
        }
        var swordFlight = ProbeSwordFlight(hanLi.model, sword, hanLiAnimator, swordStand, cameras[11], output, screenshots);
        var wind = ProbeWind(hanLi.model, cameras[13], output, screenshots);
        using (var windFlight = S0SwordFlight.Create(hanLi.model, sword, hanLiAnimator, swordStand))
        {
            if (windFlight != null)
            {
                var windAtSword = ProbeWind(hanLi.model, cameras[11], output, screenshots, true);
                wind.onSwordStatus = windAtSword.status;
                wind.onSwordPose = windFlight.StandPoseSupplied ? swordStand.name : "A_POSE_DIAGNOSTIC";
                wind.onSwordTipTravelMetres = windAtSword.partTipTravelMetres;
                wind.onSwordMaxMeshTravelMetres = windAtSword.maxMeshTravelMetres;
            }
        }
        var hitTransition = ProbeHitTransition(hanLi.model, hanLiAnimator, hitClip, hitAnchor, slopeCollider,
            cameras[14], output, screenshots);
        var falls = new[] {
            ProbeFall("韩立斜坡", hanLi.model, slopeAnchor, slopeCollider, false, cameras[6], output, 0, screenshots),
            ProbeFall("墨蛟斜坡", assets[0].model, dragonSlopeAnchor, dragonSlopeCollider, true, cameras[12], output, 1, screenshots),
            ProbeFall("墨蛟浅水", assets[0].model, waterAnchor, waterCollider, true, cameras[7], output, 2, screenshots),
        };
        var requiredMotions = mode == "candidate" ? DescribeMotionCoverage(motions) : Array.Empty<MotionRequirement>();
        var requiredAssets = mode switch {
            "baseline" => assets.Take(5),
            "environment" => assets.Skip(3),
            _ => assets.AsEnumerable(),
        };
        var missingAssets = requiredAssets.Where(slot => slot.report.status == "MISSING").Select(slot => slot.report.slot).ToArray();
        var failures = requiredAssets.Where(slot => slot.report.status != "IMPORTED")
            .Select(slot => $"{slot.report.slot}: {slot.report.status}").ToList();
        if (stairs.status != "PASS" && (mode != "baseline" || stairs.status != "MISSING"))
            failures.Add($"StoneSteps: {stairs.status}");
        if (mode != "baseline" && !lodsPassed)
            failures.Add("松石 LOD 未通过，见 lods。");
        if (mode == "candidate")
        {
            if (dragonMotionReport.status != "SAMPLED")
                failures.Add($"MoJiao 连续动作: {dragonMotionReport.status}");
            failures.AddRange(assets.Take(2).Where(slot => slot.report.rigStatus != "PASS")
                .Select(slot => $"{slot.report.slot}: {slot.report.rigStatus}"));
            if (hanLi.model && hanLi.report.texturedMaterials == 0)
                failures.Add("HanLi: TEXTURES_NOT_PRESENT");
            var requireToes = Environment.GetCommandLineArgs().Contains("-s4RequireHanLiToes")
                || hanLi.report.toeFlex is { Length: > 0 };
            if (requireToes && (hanLi.report.toeFlex is not { Length: 2 } || hanLi.report.toeFlex.Any(toe => !toe.passed)))
                failures.Add("韩立鞋尖未完成双侧 Humanoid 蒙皮弯曲测试");
            failures.AddRange(requiredMotions.Where(motion => motion.status != "PASS")
                .Select(motion => $"{motion.action}: {motion.status}"));
            failures.AddRange(motions.Where(motion => !MotionPassed(motion))
                .Select(motion => $"{motion.source}/{motion.name}: {motion.status}"));
            failures.AddRange(motions.Where(motion => motion.grounding != null &&
                    motion.grounding.status is not ("CONTACT_MEASURED" or "ROOT_OFFSET_PREVIEW_MEASURED") &&
                    motion.grounding.ikStatus != "IK_GROUNDING_CONTACT_MEASURED")
                .Select(motion => $"{motion.source} 鞋底: 原动作 {motion.grounding.status}, 运行时 IK {motion.grounding.ikStatus ?? "NOT_RUN"}"));
            if (swordFlight.status != "SAMPLED")
                failures.Add($"御剑: {swordFlight.status}");
            if (wind.status != "SAMPLED")
                failures.Add($"阵风: {wind.status}");
            if (wind.onSwordStatus != "SAMPLED")
                failures.Add($"御剑阵风: {wind.onSwordStatus ?? "NOT_RUN"}");
            if (hitTransition.status != "SAMPLED")
                failures.Add($"受击到物理: {hitTransition.status}");
            failures.AddRange(falls.Where(fall => fall.status != "SIMULATED")
                .Select(fall => $"{fall.test}: {fall.status}"));
            failures.AddRange(falls.Where(fall => fall.skinFitStatus == "PENETRATION_MEASURED")
                .Select(fall => $"{fall.test} 蒙皮: {fall.skinFitStatus}"));
        }

        var report = new Report {
            mode = mode,
            unityVersion = Application.unityVersion,
            graphicsDevice = SystemInfo.graphicsDeviceName,
            automatedStatus = failures.Count == 0 ? "PASS" : "FAIL",
            s0Status = "PENDING",
            assets = assets.Select(slot => slot.report).ToArray(),
            missingRequiredAssets = missingAssets,
            failedAutomatedChecks = failures.ToArray(),
            moJiaoMotion = dragonMotionReport,
            swordFlight = swordFlight,
            wind = wind,
            hitTransition = hitTransition,
            stairs = stairs,
            motions = motions.ToArray(),
            requiredMotions = requiredMotions,
            pendingMotionGrounding = motions.Where(motion => MotionName(motion.source) is "walk" or "walking" or
                    "run" or "running" or "fastrun" or "jump" or "jumping")
                .Where(motion => motion.grounding?.ikStatus != "IK_GROUNDING_CONTACT_MEASURED")
                .Select(motion => $"{motion.source}: 原动作 {motion.grounding?.status ?? "NOT_MEASURED"}，" +
                    $"运行时双腿 IK {motion.grounding?.ikStatus ?? "NOT_RUN"}。逐帧脚底状态见 grounding。")
                .Distinct().ToArray(),
            falls = falls,
            lods = lods,
            screenshots = screenshots.ToArray(),
            pendingManual = new[] {
                "补齐正式模型多机位录屏，以独立原片帧盲测外形、正前轴与落地原点。",
                "在录屏中确认墨蛟连续摆身和盘身无断裂，以及斜坡和浅水自然贴合。",
                "在录屏中确认韩立走跑跳脚底接地、宽袖与衣摆防穿模、受击后平滑倒地。",
                "实操录制韩立御剑站姿、悬停与急转，并检查狂风下的衣袖、衣摆、发丝和剑。",
                "将松石与石阶和全览设定板对照，并人工确认五种变体的差异与色温。",
                "核对 S0 证据链、Blender 两关、Mixamo 宽袍参数和三个原片镜头修帧工时验收记录。"
            }
        };
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(report, true) + "\n");
        AssetDatabase.SaveAssets();
        if (clothCheck && args[clothIndex + 1] == "player")
        {
            var previousName = PlayerSettings.productName;
            var previousBackground = PlayerSettings.runInBackground;
            try
            {
                PlayerSettings.productName = "S4HanLi";
                PlayerSettings.runInBackground = true;
                var player = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
                    scenes = new[] { ScenePath }, target = BuildTarget.StandaloneOSX,
                    locationPathName = Path.Combine(output, "S4HanLi.app"), options = BuildOptions.Development
                });
                if (player.summary.result != BuildResult.Succeeded)
                    throw new InvalidOperationException("韩立宽袍独立 Player 构建失败。");
            }
            finally
            {
                PlayerSettings.productName = previousName;
                PlayerSettings.runInBackground = previousBackground;
            }
        }
    }

    static string RequireArgument(string[] args, string key)
    {
        var index = Array.IndexOf(args, key);
        if (index < 0 || index + 1 == args.Length)
            throw new ArgumentException($"Unity 验收缺少参数 {key}。");
        return args[index + 1];
    }

    static SwordFlightResult ProbeSwordFlight(Transform actor, Transform sword, Animator animator, AnimationClip stand,
        Camera camera, string output, List<string> screenshots)
    {
        var result = new SwordFlightResult { status = "ACTOR_OR_SWORD_MISSING", visualStatus = "PENDING" };
        using var flight = S0SwordFlight.Create(actor, sword, animator, stand);
        if (flight == null)
            return result;

        result.poseSource = flight.StandPoseSupplied ? stand.name : "A_POSE_DIAGNOSTIC";
        result.placementYawAdjustment = flight.PlacementYawAdjustment;
        result.restContactLocations = flight.NeutralContactLocations;
        result.restContactMask = flight.ContactMask(0);
        result.turnDegrees = S0SwordFlight.TurnDegrees;
        result.turnSeconds = S0SwordFlight.TurnSeconds;
        var viewRotation = camera.transform.rotation;
        var viewPosition = camera.transform.position;
        camera.transform.position = flight.ViewTarget + new Vector3(2.5f, 1.35f, -3.3f);
        camera.transform.LookAt(flight.ViewTarget);
        try
        {
            var min = float.PositiveInfinity;
            var max = float.NegativeInfinity;
            var minEdge = float.PositiveInfinity;
            var maxEdge = float.NegativeInfinity;
            const int frames = 25;
            for (var frame = 0; frame < frames; frame++)
            {
                var time = frame * S0SwordFlight.TurnSeconds / 16f - .1125f;
                var yaw = S0SwordFlight.TurnHeading(time);
                flight.SetHeading(yaw);
                var contact = flight.Probe(yaw);
                result.sampledFrames++;
                if (contact.leftSupport && contact.rightSupport)
                    result.supportedFrames++;
                if (contact.heelAndForefootSupported == 4)
                    result.heelForefootSupportedFrames++;
                if (contact.heelAndForefootSupported > 0)
                {
                    minEdge = Mathf.Min(minEdge, contact.minHeelAndForefootClearance);
                    maxEdge = Mathf.Max(maxEdge, contact.maxHeelAndForefootClearance);
                }
                if (contact.leftSupport)
                {
                    min = Mathf.Min(min, contact.leftClearance);
                    max = Mathf.Max(max, contact.leftClearance);
                }
                if (contact.rightSupport)
                {
                    min = Mathf.Min(min, contact.rightClearance);
                    max = Mathf.Max(max, contact.rightClearance);
                }
                screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor, camera, $"16-御剑-{frame:00}", output));
            }
            if (float.IsFinite(min))
            {
                result.minClearance = min;
                result.maxClearance = max;
            }
            if (float.IsFinite(minEdge))
            {
                result.minHeelForefootClearance = minEdge;
                result.maxHeelForefootClearance = maxEdge;
            }
            result.status = !flight.StandPoseSupplied ? "STAND_POSE_NOT_APPROVED"
                : result.supportedFrames == frames && result.heelForefootSupportedFrames == frames
                    && Mathf.Min(min, minEdge) >= -.015f && Mathf.Max(max, maxEdge) <= .04f
                    ? "SAMPLED" : "FOOT_SUPPORT_FAILED";
            return result;
        }
        finally
        {
            camera.transform.SetPositionAndRotation(viewPosition, viewRotation);
        }
    }

    static WindResult ProbeWind(Transform actor, Camera camera, string output, List<string> screenshots, bool onSword = false)
    {
        var wind = S0HanLiWind.Prepare(actor, out var missing);
        var result = new WindResult { status = "SECONDARY_CHAINS_MISSING", missingParts = missing, visualStatus = "PENDING" };
        if (wind == null)
            return result;
        result.drivenParts = S0HanLiWind.PartNames;
        result.direction = wind.WindDirection;
        var tips = wind.Tips;
        var rest = tips.Select(tip => tip.position).ToArray();
        var skins = actor.GetComponentsInChildren<SkinnedMeshRenderer>().Where(renderer => renderer.sharedMesh).ToArray();
        var mesh = new Mesh();
        var restVertices = skins.Select(skin => {
            skin.BakeMesh(mesh);
            return mesh.vertices;
        }).ToArray();
        result.partTipTravelMetres = new float[tips.Length];
        var bounds = RendererBounds(actor.gameObject);
        if (onSword)
            bounds.Expand(new Vector3(.65f, .38f, .65f));
        Frame(camera, bounds, new Vector3(.8f, .36f, 1f));
        try
        {
            const int frames = 25;
            for (var frame = 0; frame < frames; frame++)
            {
                wind.Apply(S0HanLiWind.ProbeSeconds * frame / (frames - 1));
                result.sampledFrames++;
                for (var index = 0; index < tips.Length; index++)
                    result.partTipTravelMetres[index] = Mathf.Max(result.partTipTravelMetres[index],
                        Vector3.Distance(rest[index], tips[index].position));
                for (var index = 0; index < skins.Length; index++)
                {
                    var skin = skins[index];
                    skin.BakeMesh(mesh);
                    result.maxMeshTravelMetres = Mathf.Max(result.maxMeshTravelMetres,
                        MaxVertexTravel(restVertices[index], mesh.vertices, skin.localToWorldMatrix));
                }
                var name = onSword ? $"20-御剑阵风-{frame:00}" : $"18-韩立阵风-{frame:00}";
                screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor, camera, name, output));
            }
            result.status = result.maxMeshTravelMetres > .005f && result.partTipTravelMetres.All(travel => travel > .003f)
                ? "SAMPLED" : "MOTION_NOT_OBSERVED";
        }
        finally
        {
            wind.Restore();
            UnityEngine.Object.DestroyImmediate(mesh);
        }
        return result;
    }

    static HitTransitionResult ProbeHitTransition(Transform actor, Animator animator, AnimationClip source, Transform anchor,
        Collider target, Camera camera, string output, List<string> screenshots)
    {
        var result = new HitTransitionResult { status = "ACTOR_OR_CLIP_MISSING", visualStatus = "PENDING" };
        if (!actor)
            return result;
        var previous = actor.position;
        actor.position = anchor.position;
        var mode = Physics.simulationMode;
        var touched = new HashSet<Collider>();
        HashSet<Collider> shapes = null;
        try
        {
            using var transition = S0HitTransition.Create(actor, animator, source);
            if (transition == null)
                return result;
            result.source = source.name;
            result.switchAtSeconds = transition.HandoffSeconds;

            var bounds = RendererBounds(actor.gameObject);
            bounds.Expand(new Vector3(1.15f, .65f, 1.4f));
            Frame(camera, bounds, new Vector3(-.92f, .5f, .79f));
            for (var frame = 0; frame <= 9; frame++)
            {
                transition.Sample(transition.HandoffSeconds * frame / 9);
                screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor, camera, $"19-受击转物理-{frame:00}", output));
            }

            using var ragdoll = transition.Transfer(out var handoff);
            if (ragdoll == null)
            {
                result.status = "RAGDOLL_NOT_CREATED";
                return result;
            }
            result.transferredBodies = handoff.bones;
            result.maxPositionJumpMetres = handoff.positionJumpMetres;
            result.maxRotationJumpDegrees = handoff.rotationJumpDegrees;
            result.maxInheritedSpeed = handoff.maximumInheritedSpeed;

            shapes = ragdoll.shapes.ToHashSet();
            foreach (var shape in shapes)
                shape.providesContacts = true;
            Physics.simulationMode = SimulationMode.Script;
            Physics.ContactEvent += TrackTargetContacts;
            screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor, camera, "19-受击转物理-10", output));
            for (var frame = 11; frame <= 33; frame++)
            {
                for (var step = 0; step < 4; step++)
                    Physics.Simulate(.02f);
                screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor, camera, $"19-受击转物理-{frame:00}", output));
            }

            result.targetContactsAfterHandoff = touched.Count;
            result.status = result.transferredBodies > 0 && result.maxPositionJumpMetres <= .002f &&
                result.maxRotationJumpDegrees <= .10f && result.targetContactsAfterHandoff > 0
                ? "SAMPLED" : "CONTINUITY_OR_TARGET_FAILED";
        }
        finally
        {
            Physics.ContactEvent -= TrackTargetContacts;
            Physics.simulationMode = mode;
            actor.position = previous;
        }
        return result;

        void TrackTargetContacts(PhysicsScene _, NativeArray<ContactPairHeader>.ReadOnly headers)
        {
            foreach (var header in headers)
                for (var index = 0; index < header.pairCount; index++)
                {
                    var pair = header.GetContactPair(index);
                    var shape = pair.collider == target ? pair.otherCollider : pair.otherCollider == target ? pair.collider : null;
                    if (!shape || !shapes.Contains(shape))
                        continue;
                    if (pair.isCollisionExit)
                        touched.Remove(shape);
                    else if (pair.contactCount > 0)
                        touched.Add(shape);
                }
        }
    }

    static void ConfigureFbxImporters()
    {
        foreach (var path in Directory.GetFiles(Generated, "*.fbx", SearchOption.AllDirectories))
        {
            var expectedType = path.Contains("/Motions/") || Path.GetFileNameWithoutExtension(path) == "HanLi"
                ? ModelImporterAnimationType.Human : ModelImporterAnimationType.Generic;
            var importer = AssetImporter.GetAtPath(path) as ModelImporter;
            if (!importer)
                continue;
            if (importer.animationType == expectedType && !importer.optimizeGameObjects)
                continue;
            importer.animationType = expectedType;
            importer.optimizeGameObjects = false;
            importer.SaveAndReimport();
        }
    }

    static Slot Import(string name, Vector3 position)
    {
        var report = new AssetResult { slot = name, status = "MISSING" };
        var source = new[] { $"{Generated}/Imports/{name}.glb", $"{Generated}/Imports/{name}.fbx" }.FirstOrDefault(File.Exists);
        if (source == null)
            return new Slot { report = report };

        report.importedSource = source;
        report.status = "IMPORT_FAILED";
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(source);
        if (!prefab)
            return new Slot { report = report };

        var model = new GameObject(name).transform;
        var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefab, SceneManager.GetActiveScene());
        instance.transform.SetParent(model, false);
        var renderers = instance.GetComponentsInChildren<Renderer>();
        var skins = instance.GetComponentsInChildren<SkinnedMeshRenderer>();
        var meshes = instance.GetComponentsInChildren<MeshFilter>().Select(filter => filter.sharedMesh)
            .Concat(skins.Select(skin => skin.sharedMesh)).Where(mesh => mesh);
        var importedBounds = RendererBounds(instance);
        report.renderers = renderers.Length;
        report.skinnedRenderers = skins.Length;
        report.bones = skins.SelectMany(skin => skin.bones).Where(bone => bone).Distinct().Count();
        report.boundsMin = importedBounds.min;
        report.boundsSize = importedBounds.size;
        report.triangles = meshes.Sum(mesh => Enumerable.Range(0, mesh.subMeshCount)
            .Where(index => mesh.GetTopology(index) == MeshTopology.Triangles)
            .Sum(index => (int)mesh.GetIndexCount(index) / 3));
        report.texturedMaterials = renderers.SelectMany(renderer => renderer.sharedMaterials)
            .Where(material => material && material.mainTexture).Distinct().Count();
        if (report.renderers == 0 || report.triangles == 0)
        {
            UnityEngine.Object.DestroyImmediate(model.gameObject);
            return new Slot { report = report };
        }

        report.status = "IMPORTED";
        report.floorOffset = -importedBounds.min.y;
        model.position = position + Vector3.up * report.floorOffset;
        return new Slot { report = report, model = model };
    }

    static Bounds RendererBounds(GameObject instance)
    {
        var renderers = instance.GetComponentsInChildren<Renderer>();
        if (renderers.Length == 0)
            return new Bounds(instance.transform.position, Vector3.zero);
        var bounds = RenderedGeometryBounds(renderers[0]);
        foreach (var renderer in renderers.Skip(1))
            bounds.Encapsulate(RenderedGeometryBounds(renderer));
        return bounds;
    }

    static Bounds RenderedGeometryBounds(Renderer renderer)
    {
        if (renderer is not SkinnedMeshRenderer skin || !skin.sharedMesh)
            return renderer.bounds;
        var mesh = new Mesh();
        try
        {
            skin.BakeMesh(mesh);
            var points = mesh.vertices;
            if (points.Length == 0)
                return renderer.bounds;
            var toWorld = skin.localToWorldMatrix;
            var bounds = new Bounds(toWorld.MultiplyPoint3x4(points[0]), Vector3.zero);
            foreach (var point in points)
                bounds.Encapsulate(toWorld.MultiplyPoint3x4(point));
            return bounds;
        }
        finally
        {
            UnityEngine.Object.DestroyImmediate(mesh);
        }
    }

    static Bounds ArrangeVariants(IEnumerable<Slot> assets, string family, float rowZ)
    {
        const float gap = 1.1f;
        var variants = assets.Where(slot => slot.model && slot.report.slot.StartsWith(family + "-", StringComparison.Ordinal))
            .Select(slot => (slot.model, bounds: RendererBounds(slot.model.gameObject))).ToArray();
        if (variants.Length == 0)
            return new Bounds();

        var rowWidth = variants.Sum(entry => entry.bounds.size.x) + gap * (variants.Length - 1);
        var left = -rowWidth * .5f;
        var rows = new List<Bounds>();
        foreach (var (model, bounds) in variants)
        {
            var shift = new Vector3(left - bounds.min.x, 0, rowZ - bounds.center.z);
            model.position += shift;
            rows.Add(new Bounds(bounds.center + shift, bounds.size));
            left += bounds.size.x + gap;
        }
        var rowBounds = rows[0];
        foreach (var bounds in rows.Skip(1))
            rowBounds.Encapsulate(bounds);
        Box(family + " 变体检视区", new Vector3(0, -.175f, rowZ),
            new Vector3(rowBounds.size.x + 4f, .35f, rowBounds.size.z + 4f),
            AssetDatabase.LoadAssetAtPath<Material>(Generated + "/青灰地面.mat"));
        return rowBounds;
    }

    static void FrameRow(Camera camera, Bounds bounds, float zDirection = -1f)
    {
        if (bounds.size == Vector3.zero)
            return;
        camera.orthographic = true;
        camera.orthographicSize = Mathf.Max(bounds.extents.x / camera.aspect, (bounds.extents.y + bounds.extents.z) * .75f) * 1.13f;
        camera.transform.position = bounds.center + new Vector3(0, 17f, zDirection * 23f);
        camera.transform.LookAt(bounds.center);
    }

    static Animator EnsureAvatar(Transform model)
    {
        if (!model)
            return null;
        var animator = model.GetComponentsInChildren<Animator>()
            .FirstOrDefault(candidate => candidate.avatar && candidate.avatar.isHuman && candidate.avatar.isValid);
        if (animator)
            return animator;

        var root = model.GetChild(0);
        var transforms = root.GetComponentsInChildren<Transform>();
        var savedPose = transforms.Select(bone => (bone.localPosition, bone.localRotation, bone.localScale)).ToArray();
        var humanBones = new List<HumanBone>();
        var byHuman = new Dictionary<string, Transform>(StringComparer.Ordinal);
        for (var i = 0; i < HumanBoneNames.Length; i++)
        {
            var label = HumanBoneNames[i];
            var expected = NormalizeBoneName(label);
            var match = transforms.FirstOrDefault(bone => NormalizeBoneName(bone.name) == expected);
            if (!match && label == "Hips")
                match = transforms.FirstOrDefault(bone => NormalizeBoneName(bone.name) == "pelvis");
            if (match)
            {
                humanBones.Add(new HumanBone { boneName = match.name, humanName = label, limit = new HumanLimit { useDefaultValues = true } });
                byHuman[label] = match;
            }
            else if (HumanTrait.RequiredBone(i))
                return null;
        }

        // 韩立建模静态姿态为双臂下垂约 49° 的 A-Pose；Unity Humanoid 构建 Avatar 要求骨架参考姿态为标准 T-Pose。
        // 这里仅在生成 Avatar 的瞬间把双臂水平拉平、双腿拉直，生成完立即还原 A-Pose，避免所有动作双臂内扣 49° 插进躯干或背后。
        Avatar avatar = null;
        try
        {
            AlignToTPose(root, byHuman);
            var skeleton = transforms.Select(bone => new SkeletonBone {
                name = bone.name, position = bone.localPosition, rotation = bone.localRotation, scale = bone.localScale
            }).ToArray();

            var desc = new HumanDescription {
                human = humanBones.ToArray(), skeleton = skeleton, armStretch = .05f, legStretch = .05f,
                upperArmTwist = .35f, lowerArmTwist = .35f, upperLegTwist = .5f, lowerLegTwist = .5f,
                feetSpacing = 0, hasTranslationDoF = false
            };
            avatar = AvatarBuilder.BuildHumanAvatar(root.gameObject, desc);
        }
        finally
        {
            for (var i = 0; i < transforms.Length; i++)
            {
                transforms[i].SetLocalPositionAndRotation(savedPose[i].localPosition, savedPose[i].localRotation);
                transforms[i].localScale = savedPose[i].localScale;
            }
        }
        if (!avatar || !avatar.isValid || !avatar.isHuman)
        {
            if (avatar)
                UnityEngine.Object.DestroyImmediate(avatar);
            return null;
        }

        var avatarPath = Generated + "/HanLi-Avatar.asset";
        AssetDatabase.DeleteAsset(avatarPath);
        avatar.name = "HanLi";
        AssetDatabase.CreateAsset(avatar, avatarPath);
        animator = root.GetComponent<Animator>();
        if (!animator)
            animator = root.gameObject.AddComponent<Animator>();
        animator.avatar = avatar;
        animator.applyRootMotion = false;
        animator.cullingMode = AnimatorCullingMode.AlwaysAnimate;
        return animator;
    }

    static string NormalizeBoneName(string label)
    {
        var normalized = new string(label.Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
        const string mixamo = "mixamorig";
        return normalized.StartsWith(mixamo, StringComparison.Ordinal) ? normalized[mixamo.Length..] : normalized;
    }

    static IEnumerable<(string source, AnimationClip[] clips)> ListMotions()
    {
        foreach (var path in Directory.GetFiles(Generated + "/Motions", "*.fbx").OrderBy(path => path, StringComparer.Ordinal))
        {
            var clips = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>()
                .Where(clip => !clip.name.StartsWith("__preview__", StringComparison.Ordinal)).ToArray();
            yield return (Path.GetFileName(path), clips);
        }
    }

    static string RigStatus(Slot slot, bool needsHumanoid)
    {
        if (!slot.model)
            return "NOT_TESTED";
        if (slot.report.skinnedRenderers == 0 || slot.report.bones < 3)
            return "SKIN_OR_BONES_MISSING";
        return needsHumanoid && !slot.report.humanoidAvatar ? "HUMANOID_AVATAR_MISSING" : "PASS";
    }

    static bool MotionPassed(MotionResult motion)
    {
        return motion.status is "SAMPLED" or "POSE_APPLIED";
    }

    static string MotionName(string file)
    {
        return new string(Path.GetFileNameWithoutExtension(file).Where(char.IsLetterOrDigit).ToArray()).ToLowerInvariant();
    }

    static MotionRequirement[] DescribeMotionCoverage(List<MotionResult> motions)
    {
        return RequiredMotions.Select(requirement => {
            var matching = motions.Where(motion => requirement.names.Contains(MotionName(motion.source))).ToArray();
            var status = matching.Length == 0 ? "MISSING"
                : matching.All(MotionPassed) ? "PASS"
                : matching.All(motion => motion.status is "ACTOR_MISSING" or "HUMANOID_AVATAR_MISSING")
                    ? "BLOCKED" : "FAIL";
            return new MotionRequirement {
                action = requirement.action, preferredFile = requirement.action + ".fbx",
                status = status, files = matching.Select(motion => motion.source).Distinct().ToArray()
            };
        }).ToArray();
    }

    static MotionResult SampleMotion(Slot actor, Animator animator, AnimationClip clip, string source, Collider ground,
        Camera camera, string output, int index, List<string> screenshots)
    {
        var result = new MotionResult {
            name = clip.name, source = source, clipSeconds = clip.length, humanoid = clip.humanMotion,
            status = "NOT_HUMANOID"
        };
        if (!clip.humanMotion || clip.length <= 0)
            return result;
        if (!actor.model || !animator)
        {
            result.status = actor.model ? "HUMANOID_AVATAR_MISSING" : "ACTOR_MISSING";
            return result;
        }

        var transforms = animator.GetComponentsInChildren<Transform>();
        var bind = transforms.Select(bone => (bone.localPosition, bone.localRotation, bone.localScale)).ToArray();
        var leftFoot = animator.GetBoneTransform(HumanBodyBones.LeftFoot);
        var rightFoot = animator.GetBoneTransform(HumanBodyBones.RightFoot);
        var skins = actor.model.GetComponentsInChildren<SkinnedMeshRenderer>().Where(skin => skin.sharedMesh).ToArray();
        if (!leftFoot || !rightFoot || skins.Length == 0)
        {
            result.status = "SKIN_OR_FEET_MISSING";
            return result;
        }

        var baked = new Mesh();
        var motionName = MotionName(source);
        var isGroundMovement = motionName is "walk" or "walking" or "run" or "running" or "fastrun" or "jump" or "jumping";
        var isFallMotion = motionName is "fallbackward" or "backwardfall" or "fallforward" or "forwardfall" or
            "fallleft" or "leftfall" or "fallright" or "rightfall";
        var useOriginalRoot = motionName is "jump" or "jumping" || isFallMotion;
        var savedActorPos = actor.model.position;
        var savedActorRot = actor.model.rotation;
        var grounding = isGroundMovement ? new S0ShoeGrounding.Sampler(animator, skins, ground, baked) : null;
        Camera shoeCamera = null;
        if (grounding != null)
        {
            var focus = actor.model.position + new Vector3(0, .36f, .06f);
            shoeCamera = MakeCamera("鞋底对拍", focus + new Vector3(1.8f, .36f, -.8f), focus);
            shoeCamera.enabled = false;
        }
        var restVertices = skins.Select(skin => {
            skin.BakeMesh(baked);
            return baked.vertices;
        }).ToArray();
        var originalRootSetting = animator.applyRootMotion;
        if (useOriginalRoot)
            animator.applyRootMotion = true;
        animator.Rebind();
        var graph = PlayableGraph.Create();
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        var playable = AnimationClipPlayable.Create(graph, clip);
        var playableOutput = AnimationPlayableOutput.Create(graph, clip.name, animator);
        playableOutput.SetSourcePlayable(playable);
        graph.Play();
        try
        {
            var wasSampledAt = 0f;
            var firstLeftFoot = Vector3.zero;
            var firstRightFoot = Vector3.zero;
            var firstVertices = new Vector3[skins.Length][];
            result.minFootHeight = float.PositiveInfinity;
            result.minMeshBottom = float.PositiveInfinity;
            result.maxMeshBottom = float.NegativeInfinity;
            var sampleCount = Mathf.Clamp(Mathf.CeilToInt(clip.length * (isGroundMovement ? 30 : 15)) + 1, 9, 91);
            for (var frame = 0; frame < sampleCount; frame++)
            {
                var seconds = clip.length * frame / (sampleCount - 1f);
                if (useOriginalRoot)
                    graph.Evaluate(seconds - wasSampledAt);
                else
                {
                    playable.SetTime(seconds);
                    graph.Evaluate(0);
                }
                wasSampledAt = seconds;
                grounding?.Sample(seconds, animator.transform.position.y, baked);
                if (shoeCamera)
                    screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor.model, shoeCamera,
                        $"22-shoe-{motionName}-{index + 1:00}-source-{frame:000}", output, 640, 360));
                if (frame == 0)
                {
                    firstLeftFoot = leftFoot.position;
                    firstRightFoot = rightFoot.position;
                }
                result.leftFootTravel = Mathf.Max(result.leftFootTravel, Vector3.Distance(firstLeftFoot, leftFoot.position));
                result.rightFootTravel = Mathf.Max(result.rightFootTravel, Vector3.Distance(firstRightFoot, rightFoot.position));
                result.minFootHeight = Mathf.Min(result.minFootHeight, leftFoot.position.y, rightFoot.position.y);
                var bottom = float.PositiveInfinity;
                for (var indexOfSkin = 0; indexOfSkin < skins.Length; indexOfSkin++)
                {
                    var skin = skins[indexOfSkin];
                    skin.BakeMesh(baked);
                    var vertices = baked.vertices;
                    var toWorld = skin.localToWorldMatrix;
                    if (frame == 0)
                    {
                        firstVertices[indexOfSkin] = vertices;
                        result.firstPoseOffset = Mathf.Max(result.firstPoseOffset,
                            MaxVertexTravel(restVertices[indexOfSkin], vertices, toWorld));
                    }
                    else
                        result.meshVertexTravel = Mathf.Max(result.meshVertexTravel,
                            MaxVertexTravel(firstVertices[indexOfSkin], vertices, toWorld));
                    foreach (var vertex in vertices)
                        bottom = Mathf.Min(bottom, toWorld.MultiplyPoint3x4(vertex).y);
                }
                result.minMeshBottom = Mathf.Min(result.minMeshBottom, bottom);
                result.maxMeshBottom = Mathf.Max(result.maxMeshBottom, bottom);
                if (frame == sampleCount / 4 || frame == sampleCount * 3 / 4)
                    screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor.model, camera,
                        $"10-动作-{index + 1:00}-{frame}", output));
            }
            var canBeFixedPose = MotionName(source) is "idle" or "breathingidle" or "swordstance";
            result.status = result.meshVertexTravel > .005f ? "SAMPLED"
                : canBeFixedPose && result.firstPoseOffset > .005f ? "POSE_APPLIED" : "POSE_STATIC";
            if (grounding != null)
            {
                result.grounding = grounding.Evaluate(motionName, clip.length, useOriginalRoot);
                if (result.grounding.status == "CONTACT_MEASURED" && result.grounding.supportPenetrationBefore > 1 &&
                    result.grounding.proposedRootLiftMetres > .005f && motionName is not ("jump" or "jumping"))
                {
                    grounding.ClearSamples();
                    var originalY = actor.model.position;
                    actor.model.position = originalY + Vector3.up * result.grounding.proposedRootLiftMetres;
                    try
                    {
                        for (var frame = 0; frame < sampleCount; frame++)
                        {
                            var seconds = clip.length * frame / (sampleCount - 1f);
                            playable.SetTime(seconds);
                            graph.Evaluate(0);
                            grounding.Sample(seconds, animator.transform.position.y, baked);
                            if (frame == sampleCount / 4 || frame == sampleCount * 3 / 4)
                                screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor.model, camera,
                                    $"21-鞋底修正预览-{index + 1:00}-{frame}", output));
                        }
                        grounding.VerifyPreview(result.grounding);
                    }
                    finally
                    {
                        actor.model.position = originalY;
                    }
                }
                if (result.grounding.supportFrames > 0)
                {
                    graph.Destroy();
                    RestoreLocalPose();
                    animator.Rebind();
                    graph = PlayableGraph.Create("韩立双腿接地对照");
                    graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
                    playable = AnimationClipPlayable.Create(graph, clip);
                    playableOutput = AnimationPlayableOutput.Create(graph, clip.name, animator);
                    playableOutput.SetSourcePlayable(playable);
                    var leftIk = new S0ShoeIk(animator, HumanBodyBones.LeftUpperLeg, HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot);
                    var rightIk = new S0ShoeIk(animator, HumanBodyBones.RightUpperLeg, HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot);
                    graph.Play();
                    grounding.ClearSamples();
                    var origin = actor.model.position;
                    try
                    {
                        var last = 0f;
                        var originalSamples = result.grounding.samples;
                        var planned = S0ShoeGrounding.PlanIk(result.grounding);
                        for (var frame = 0; frame < originalSamples.Length; frame++)
                        {
                            var frameTime = originalSamples[frame].seconds;
                            var (leftShift, rightShift, rootLift) = planned[frame];
                            actor.model.position = origin + Vector3.up * rootLift;
                            result.grounding.ikMaximumRootLiftMetres = Mathf.Max(result.grounding.ikMaximumRootLiftMetres, rootLift);
                            if (useOriginalRoot)
                                graph.Evaluate(frameTime - last);
                            else
                            {
                                playable.SetTime(frameTime);
                                graph.Evaluate(0f);
                            }
                            leftIk.Place(leftShift);
                            rightIk.Place(rightShift);
                            grounding.Sample(frameTime, animator.transform.position.y, baked);
                            last = frameTime;
                            screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor.model, shoeCamera,
                                $"22-shoe-{motionName}-{index + 1:00}-ik-{frame:000}", output, 640, 360));
                            if (frame == originalSamples.Length / 4 || frame == originalSamples.Length / 2 ||
                                frame == originalSamples.Length * 3 / 4)
                                screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor.model, camera,
                                    $"23-接地全身-{motionName}-{index + 1:00}-{frame}", output));
                        }
                        grounding.VerifyIk(result.grounding);
                    }
                    finally
                    {
                        actor.model.position = origin;
                    }
                }
            }
            return result;
        }
        finally
        {
            graph.Destroy();
            UnityEngine.Object.DestroyImmediate(baked);
            if (shoeCamera)
                UnityEngine.Object.DestroyImmediate(shoeCamera.gameObject);
            if (useOriginalRoot)
                animator.applyRootMotion = originalRootSetting;
            RestoreLocalPose();
            actor.model.SetPositionAndRotation(savedActorPos, savedActorRot);
        }

        void RestoreLocalPose()
        {
            for (var i = 0; i < transforms.Length; i++)
            {
                transforms[i].SetLocalPositionAndRotation(bind[i].Item1, bind[i].Item2);
                transforms[i].localScale = bind[i].Item3;
            }
        }
    }

    static float MaxVertexTravel(Vector3[] before, Vector3[] current, Matrix4x4 toWorld)
    {
        var biggest = 0f;
        for (var vertex = 0; vertex < current.Length; vertex += Math.Max(1, current.Length / 2000))
            biggest = Mathf.Max(biggest, toWorld.MultiplyVector(current[vertex] - before[vertex]).sqrMagnitude);
        return Mathf.Sqrt(biggest);
    }

    static RagdollResult ProbeFall(string label, Transform actor, Transform anchor, Collider target, bool longChain, Camera camera,
        string output, int index, List<string> screenshots)
    {
        var result = new RagdollResult {
            test = label, targetCollider = target.name, targetSize = target.bounds.size, status = "ACTOR_OR_RIG_MISSING"
        };
        var waterSurface = target.transform.parent ? target.transform.parent.Find("浅水水面") : null;
        if (waterSurface)
        {
            result.waterlineMeasured = true;
            result.waterlineMetres = waterSurface.GetComponent<Renderer>().bounds.max.y;
        }
        if (!actor)
            return result;
        var position = actor.position;
        var rotation = actor.rotation;
        S0Ragdoll.PlaceForDrop(actor, anchor, longChain);
        using var ragdoll = S0Ragdoll.Create(actor, longChain);
        if (ragdoll == null)
        {
            actor.SetPositionAndRotation(position, rotation);
            return result;
        }

        var oldMode = Physics.simulationMode;
        Physics.simulationMode = SimulationMode.Script;
        var limbColliders = ragdoll.shapes.ToHashSet();
        var contacts = new Dictionary<(Collider limb, Collider surface), float>();
        result.minimumRadiusMetres = ragdoll.sectionRadiiMetres.Min();
        result.maximumRadiusMetres = ragdoll.sectionRadiiMetres.Max();
        result.skinConvexColliders = limbColliders.Count(limb => limb is MeshCollider);
        foreach (var limb in limbColliders)
            limb.providesContacts = true;
        Physics.ContactEvent += TrackContacts;

        try
        {
            Physics.SyncTransforms();
            var first = ragdoll.mainBody.position;
            result.bodies = ragdoll.bodies.Length;
            const int frames = 150;
            for (var frame = 0; frame < frames; frame++)
                Physics.Simulate(.02f);

            var bounds = RendererBounds(actor.gameObject);
            result.lowestBounds = bounds.min.y;
            result.highestBounds = bounds.max.y;
            result.seconds = frames * .02f;
            var targetContacts = contacts.Where(contact => contact.Key.surface == target).ToArray();
            result.targetContactBones = targetContacts.Select(entry => entry.Key.limb.name).OrderBy(name => name).ToArray();
            result.otherContactBones = contacts.Keys.Where(pair => pair.surface != target)
                .Select(pair => pair.limb.name).Distinct().OrderBy(name => name).ToArray();
            result.contactColliders = targetContacts.Length;
            result.otherContactColliders = contacts.Keys.Where(pair => pair.surface != target)
                .Select(pair => pair.limb).Distinct().Count();
            if (targetContacts.Length > 0)
                result.lowestColliderGroundDifference = targetContacts.Min(contact => contact.Value);

            var rootPosition = ragdoll.mainBody.worldCenterOfMass;
            var rootOrigin = new Vector3(rootPosition.x, Mathf.Max(bounds.max.y, target.bounds.max.y) + .5f, rootPosition.z);
            result.rootOverTarget = Physics.Raycast(rootOrigin, Vector3.down, out var hit, 10f, 1 << 0,
                QueryTriggerInteraction.Ignore) && hit.collider == target;
            var moved = Vector3.Distance(ragdoll.mainBody.position, first) > .1f;
            if (moved && result.rootOverTarget && result.contactColliders > 0 && result.contactColliders >= result.otherContactColliders)
                result.status = "SIMULATED";
            else if (result.contactColliders > 0)
                result.status = "PARTIAL_TARGET_CONTACT";
            else if (result.otherContactColliders > 0)
                result.status = "LEFT_TARGET_SURFACE";
            else
                result.status = "NO_TARGET_CONTACT";
            if (longChain)
            {
                MeasureFallSkin(actor, target, bounds.max.y, result);
                result.skinFitStatus = result.skinSampleCount == 0 ? "NOT_MEASURED"
                    : result.skinBelowTargetCount > 0 ? "PENETRATION_MEASURED" : "NO_SAMPLED_PENETRATION";
            }
            var viewPosition = camera.transform.position;
            var viewRotation = camera.transform.rotation;
            Frame(camera, bounds, new Vector3(index == 2 ? .95f : -.72f, .54f, -.90f));
            screenshots.Add(S0MoJiaoEvidence.CaptureActorPose(actor, camera, $"11-倒地-{index + 1:00}", output));
            camera.transform.SetPositionAndRotation(viewPosition, viewRotation);
        }
        finally
        {
            Physics.ContactEvent -= TrackContacts;
            Physics.simulationMode = oldMode;
            actor.SetPositionAndRotation(position, rotation);
        }
        return result;

        void TrackContacts(PhysicsScene _, NativeArray<ContactPairHeader>.ReadOnly headers)
        {
            foreach (var header in headers)
            {
                for (var indexOfPair = 0; indexOfPair < header.pairCount; indexOfPair++)
                {
                    var pair = header.GetContactPair(indexOfPair);
                    var (limb, surface) = (pair.collider, pair.otherCollider);
                    if (!limbColliders.Contains(limb))
                        (limb, surface) = (surface, limb);
                    if (!limbColliders.Contains(limb) || !surface || surface.gameObject.layer != 0)
                        continue;
                    if (pair.isCollisionExit)
                        contacts.Remove((limb, surface));
                    else if (pair.contactCount > 0)
                    {
                        var separation = float.PositiveInfinity;
                        for (var point = 0; point < pair.contactCount; point++)
                            separation = Mathf.Min(separation, pair.GetContactPoint(point).separation);
                        contacts[(limb, surface)] = separation;
                    }
                }
            }
        }
    }

    static void MeasureFallSkin(Transform actor, Collider target, float highestPoint, RagdollResult result)
    {
        var baked = new Mesh();
        var min = float.PositiveInfinity;
        foreach (var skin in actor.GetComponentsInChildren<SkinnedMeshRenderer>().Where(skin => skin.sharedMesh))
        {
            skin.BakeMesh(baked);
            var vertices = baked.vertices;
            var matrix = skin.localToWorldMatrix;
            for (var index = 0; index < vertices.Length; index += Math.Max(1, vertices.Length / 3500))
            {
                var point = matrix.MultiplyPoint3x4(vertices[index]);
                var origin = new Vector3(point.x, Mathf.Max(highestPoint, target.bounds.max.y) + .5f, point.z);
                if (!target.Raycast(new Ray(origin, Vector3.down), out var hit, 20f))
                    continue;
                var clearance = point.y - hit.point.y;
                min = Mathf.Min(min, clearance);
                result.skinSampleCount++;
                if (clearance < -.02f)
                    result.skinBelowTargetCount++;
                if (result.waterlineMeasured && point.y < result.waterlineMetres)
                    result.skinBelowWaterlineCount++;
            }
        }
        if (result.skinSampleCount > 0)
            result.skinMinClearanceMetres = min;
        UnityEngine.Object.DestroyImmediate(baked);
    }

    static void BuildEnvironment(out Vector3 stepsPosition, out Transform slopeAnchor, out Transform dragonSlopeAnchor,
        out Transform waterAnchor, out Collider flatGround, out Collider slopeCollider, out Collider dragonSlopeCollider,
        out Collider waterCollider)
    {
        var material = new Dictionary<string, Material>();
        var shader = Shader.Find("Universal Render Pipeline/Lit");
        foreach (var color in new Dictionary<string, Color> {
            ["青灰地面"] = new Color(.32f, .39f, .36f),
            ["灰褐斜坡"] = new Color(.43f, .39f, .31f),
            ["青蓝水面"] = new Color(.17f, .43f, .5f),
            ["土色池岸"] = new Color(.48f, .45f, .34f),
            ["踏面探针"] = new Color(.95f, .66f, .19f)
        })
        {
            var path = Generated + "/" + color.Key + ".mat";
            var mat = AssetDatabase.LoadAssetAtPath<Material>(path);
            if (!mat)
            {
                mat = new Material(shader);
                AssetDatabase.CreateAsset(mat, path);
            }
            mat.color = color.Value;
            mat.SetFloat("_Smoothness", color.Key == "青蓝水面" ? .8f : .15f);
            material.Add(color.Key, mat);
        }

        var ground = material["青灰地面"];
        var edge = material["土色池岸"];
        flatGround = Box("主平地", new Vector3(-1f, -.175f, 2.5f), new Vector3(19f, .35f, 27f), ground).GetComponent<Collider>();
        Box("水潭近岸", new Vector3(10.75f, -.175f, -5.5f), new Vector3(4.5f, .35f, 20f), edge);
        Box("水潭外侧地", new Vector3(28.75f, -.175f, -5.5f), new Vector3(5.5f, .35f, 20f), ground);
        Box("水潭北岸", new Vector3(19.5f, -.175f, 1.75f), new Vector3(13f, .35f, 5.5f), edge);
        Box("水潭南岸", new Vector3(19.5f, -.175f, -12.75f), new Vector3(13f, .35f, 5.5f), edge);
        waterCollider = Box("潭底碰撞", new Vector3(19.5f, -.52f, -5.5f),
            new Vector3(13f, .26f, 9f), edge).GetComponent<Collider>();
        var waterTest = new GameObject("浅水测试区").transform;
        var water = Box("浅水水面", new Vector3(19.5f, -.15f, -5.5f), new Vector3(13f, .04f, 9f), material["青蓝水面"], false);
        water.transform.SetParent(waterTest, true);
        waterCollider.transform.SetParent(waterTest, true);
        var waterMaterial = water.GetComponent<Renderer>().sharedMaterial;
        waterMaterial.SetFloat("_Surface", 1);
        waterMaterial.SetFloat("_SrcBlend", (float)BlendMode.SrcAlpha);
        waterMaterial.SetFloat("_DstBlend", (float)BlendMode.OneMinusSrcAlpha);
        waterMaterial.SetFloat("_ZWrite", 0);
        waterMaterial.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
        waterMaterial.renderQueue = (int)RenderQueue.Transparent;
        var colorWithAlpha = waterMaterial.color;
        colorWithAlpha.a = .49f;
        waterMaterial.color = colorWithAlpha;

        var ramp = Box("20 度斜坡", new Vector3(-9.15f, .96f, -3.2f),
            new Vector3(3.5f, .26f, 5.4f), material["灰褐斜坡"]);
        ramp.transform.rotation = Quaternion.Euler(-20f, 0, 0);
        slopeCollider = ramp.GetComponent<Collider>();
        slopeAnchor = new GameObject("斜坡投放点").transform;
        slopeAnchor.position = new Vector3(-9.18f, 2.05f, -2.1f);
        var dragonRamp = Box("墨蛟 20 度长坡", new Vector3(-20f, 2f, -4f),
            new Vector3(13f, .34f, 11f), material["灰褐斜坡"]);
        dragonRamp.transform.rotation = Quaternion.Euler(-20f, 0, 0);
        dragonSlopeCollider = dragonRamp.GetComponent<Collider>();
        dragonSlopeAnchor = new GameObject("墨蛟斜坡投放点").transform;
        dragonSlopeAnchor.SetPositionAndRotation(new Vector3(-20f, 3.35f, -2.2f), Quaternion.Euler(0, 70f, 0));
        waterAnchor = new GameObject("浅水投放点").transform;
        waterAnchor.SetPositionAndRotation(new Vector3(19.5f, .75f, -5.5f), Quaternion.Euler(0, 80f, 0));
        stepsPosition = new Vector3(3.2f, 0, -3.4f);

        var sun = new GameObject("中性日光").AddComponent<Light>();
        sun.type = LightType.Directional;
        sun.color = new Color(1f, .98f, .95f);
        sun.intensity = 1.65f;
        sun.shadows = LightShadows.Soft;
        sun.transform.rotation = Quaternion.Euler(48f, -34f, 0);
        RenderSettings.ambientMode = AmbientMode.Trilight;
        RenderSettings.ambientSkyColor = new Color(.74f, .79f, .79f);
        RenderSettings.ambientEquatorColor = new Color(.56f, .62f, .61f);
        RenderSettings.ambientGroundColor = new Color(.43f, .45f, .40f);
    }

    static GameObject Box(string name, Vector3 position, Vector3 scale, Material material, bool solid = true)
    {
        var box = GameObject.CreatePrimitive(PrimitiveType.Cube);
        box.name = name;
        box.transform.position = position;
        box.transform.localScale = scale;
        box.GetComponent<Renderer>().sharedMaterial = material;
        if (!solid)
            UnityEngine.Object.DestroyImmediate(box.GetComponent<BoxCollider>());
        return box;
    }

    static void AlignToTPose(Transform root, Dictionary<string, Transform> byHuman)
    {
        if (byHuman.TryGetValue("LeftUpperArm", out var leftUpper) &&
            byHuman.TryGetValue("LeftLowerArm", out var leftLower))
        {
            var leftSign = Vector3.Dot(leftLower.position - leftUpper.position, root.right) >= 0f ? 1f : -1f;
            var leftOut = root.right * leftSign;
            AlignBoneVector(leftUpper, leftLower, leftOut);
            if (byHuman.TryGetValue("LeftHand", out var leftHand))
                AlignBoneVector(leftLower, leftHand, leftOut);
        }
        if (byHuman.TryGetValue("RightUpperArm", out var rightUpper) &&
            byHuman.TryGetValue("RightLowerArm", out var rightLower))
        {
            var rightSign = Vector3.Dot(rightLower.position - rightUpper.position, root.right) >= 0f ? 1f : -1f;
            var rightOut = root.right * rightSign;
            AlignBoneVector(rightUpper, rightLower, rightOut);
            if (byHuman.TryGetValue("RightHand", out var rightHand))
                AlignBoneVector(rightLower, rightHand, rightOut);
        }

        static void AlignBoneVector(Transform bone, Transform child, Vector3 desiredDirection)
        {
            var current = child.position - bone.position;
            if (current.sqrMagnitude < 1e-6f || desiredDirection.sqrMagnitude < 1e-6f)
                return;
            bone.rotation = Quaternion.FromToRotation(current.normalized, desiredDirection.normalized) * bone.rotation;
        }
    }

    static void AddSceneSolidColliders(List<Slot> assets)
    {
        foreach (var slot in assets)
        {
            if (!slot.model)
                continue;
            if (slot.report.slot.StartsWith("RidgeRock", StringComparison.Ordinal))
            {
                var filters = slot.model.GetComponentsInChildren<MeshFilter>()
                    .Where(filter => filter.sharedMesh &&
                        !filter.gameObject.name.Contains("LOD1", StringComparison.Ordinal) &&
                        !filter.gameObject.name.Contains("LOD2", StringComparison.Ordinal))
                    .ToArray();
                foreach (var filter in filters)
                {
                    if (filter.GetComponent<Collider>())
                        continue;
                    var collider = filter.gameObject.AddComponent<MeshCollider>();
                    collider.sharedMesh = filter.sharedMesh;
                }
            }
            else if (slot.report.slot.StartsWith("Pine", StringComparison.Ordinal))
            {
                var bounds = RendererBounds(slot.model.gameObject);
                if (bounds.size.sqrMagnitude < .01f)
                    continue;
                var trunk = new GameObject("树干实体碰撞");
                trunk.transform.SetParent(slot.model, true);
                var horizontal = Mathf.Min(bounds.size.x, bounds.size.z);
                var trunkRadius = Mathf.Clamp(horizontal * .11f, .35f, .72f);
                var trunkHeight = Mathf.Max(trunkRadius * 2.2f, bounds.size.y * .78f);
                trunk.transform.position = new Vector3(bounds.center.x, bounds.min.y + trunkHeight * .5f, bounds.center.z);
                var capsule = trunk.AddComponent<CapsuleCollider>();
                capsule.radius = trunkRadius;
                capsule.height = trunkHeight;

                var roots = new GameObject("树根实体碰撞");
                roots.transform.SetParent(slot.model, true);
                var rootRadius = Mathf.Clamp(horizontal * .20f, .75f, 1.35f);
                roots.transform.position = new Vector3(bounds.center.x, bounds.min.y + .42f, bounds.center.z);
                var rootSphere = roots.AddComponent<SphereCollider>();
                rootSphere.radius = rootRadius;
            }
        }
    }

    static Collider AddActorSolidCollider(Transform actor, string name, bool isLongBody)
    {
        if (!actor)
            return null;
        var bounds = RendererBounds(actor.gameObject);
        var holder = new GameObject(name);
        holder.transform.SetParent(actor, true);
        if (!isLongBody)
        {
            holder.transform.position = new Vector3(bounds.center.x, bounds.min.y + bounds.size.y * .5f, bounds.center.z);
            var capsule = holder.AddComponent<CapsuleCollider>();
            capsule.radius = .32f;
            capsule.height = Mathf.Max(1.2f, bounds.size.y);
            capsule.enabled = false;
            return capsule;
        }
        holder.transform.position = bounds.center;
        var box = holder.AddComponent<BoxCollider>();
        box.size = new Vector3(bounds.size.x * .65f, bounds.size.y * .85f, bounds.size.z * .75f);
        box.enabled = false;
        return box;
    }

    static MeshCollider[] AddStairColliders(Transform model)
    {
        return model.GetComponentsInChildren<MeshFilter>().Where(filter => filter.sharedMesh)
            .Select(filter => {
                var collider = filter.gameObject.AddComponent<MeshCollider>();
                collider.sharedMesh = filter.sharedMesh;
                return collider;
            }).ToArray();
    }

    static CharacterController CreateProbe(Vector3 start)
    {
        var probe = GameObject.CreatePrimitive(PrimitiveType.Capsule);
        probe.name = "石阶行走探针";
        UnityEngine.Object.DestroyImmediate(probe.GetComponent<CapsuleCollider>());
        probe.transform.position = start;
        var skin = probe.GetComponent<Renderer>();
        skin.sharedMaterial = AssetDatabase.LoadAssetAtPath<Material>(Generated + "/踏面探针.mat");
        skin.enabled = false;

        var visual = GameObject.CreatePrimitive(PrimitiveType.Capsule);
        visual.name = "探针显示";
        UnityEngine.Object.DestroyImmediate(visual.GetComponent<CapsuleCollider>());
        visual.transform.SetParent(probe.transform, false);
        visual.transform.localPosition = Vector3.up * .55f;
        visual.transform.localScale = new Vector3(.34f, .55f, .34f);
        visual.GetComponent<Renderer>().sharedMaterial = skin.sharedMaterial;
        var controller = probe.AddComponent<CharacterController>();
        controller.height = 1.1f;
        controller.center = Vector3.up * .55f;
        controller.radius = .17f;
        controller.stepOffset = .24f;
        controller.skinWidth = .025f;
        controller.minMoveDistance = 0;
        return controller;
    }

    static StairResult ProbeStairs(CharacterController controller, Bounds bounds, float floor, MeshCollider[] colliders)
    {
        var result = new StairResult { status = "MISSING", colliderSource = "", meshColliders = colliders.Length };
        if (colliders.Length == 0)
            return result;

        result.colliderSource = "StoneSteps MeshCollider";
        var start = controller.transform.position;
        var endZ = bounds.max.z - .45f;
        var lastHeight = floor;
        var sawStep = false;
        const float sampleSpacing = .06f;
        const float treadTolerance = .01f;
        var treads = new List<TreadResult>();
        TreadResult activeTread = null;
        Physics.SyncTransforms();
        for (var z = bounds.min.z + .04f; z < endZ; z += sampleSpacing)
        {
            var origin = new Vector3(start.x, bounds.max.y + .75f, z);
            var hit = Physics.RaycastAll(origin, Vector3.down, bounds.size.y + 2f)
                .Where(entry => colliders.Contains(entry.collider)).OrderBy(entry => entry.distance).FirstOrDefault();
            if (!hit.collider)
            {
                activeTread = null;
                continue;
            }
            var y = hit.point.y;
            if (hit.normal.y < .99f || y - floor < .05f)
                activeTread = null;
            else if (activeTread == null || Mathf.Abs(activeTread.rise - (y - floor)) > treadTolerance)
            {
                activeTread = new TreadResult { rise = y - floor, start = z, end = z };
                treads.Add(activeTread);
            }
            else
                activeTread.end = z;
            if (!sawStep)
                result.firstSurface = y;
            result.largestHeightIncrease = Mathf.Max(result.largestHeightIncrease, y - lastHeight);
            lastHeight = y;
            sawStep = true;
            result.samples++;
        }
        result.lastSurface = lastHeight;
        result.treads = treads.Where(tread => tread.end - tread.start + sampleSpacing >= .28f).ToArray();
        var previousRise = 0f;
        var previousEnd = bounds.min.z;
        var validTreads = result.treads.Length == 4;
        foreach (var tread in result.treads)
        {
            var rise = tread.rise - previousRise;
            validTreads &= rise is >= .10f and <= .24f && tread.start - previousEnd <= sampleSpacing * 2.25f;
            previousRise = tread.rise;
            previousEnd = tread.end;
        }

        for (var attempt = 0; attempt < 520 && controller.transform.position.z < endZ; attempt++)
        {
            controller.Move(Vector3.forward * .028f);
            controller.Move(Vector3.down * .032f);
            result.highestCapsuleBase = Mathf.Max(result.highestCapsuleBase, controller.transform.position.y);
        }
        result.finalCapsuleBase = controller.transform.position;
        result.distance = result.finalCapsuleBase.z - start.z;
        result.status = sawStep && validTreads && result.lastSurface > .25f && result.largestHeightIncrease <= .24f &&
            controller.transform.position.z >= endZ - .04f &&
            Mathf.Abs(controller.transform.position.y - result.lastSurface) <= .07f ? "PASS" : "FAIL";
        controller.enabled = false;
        controller.transform.position = start;
        controller.enabled = true;
        return result;
    }

    internal static Camera MakeCamera(string name, Vector3 position, Vector3 target)
    {
        var camera = new GameObject(name).AddComponent<Camera>();
        camera.transform.position = position;
        camera.transform.LookAt(target);
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.24f, .31f, .36f);
        camera.fieldOfView = 44f;
        camera.aspect = 16f / 9f;
        camera.nearClipPlane = .02f;
        camera.farClipPlane = 90f;
        return camera;
    }

    static void Frame(Camera camera, Bounds bounds, Vector3 direction)
    {
        var distance = Mathf.Max(bounds.extents.magnitude, .3f) /
            Mathf.Sin(camera.fieldOfView * Mathf.Deg2Rad * .5f) * 1.14f;
        camera.transform.position = bounds.center + direction.normalized * distance;
        camera.transform.LookAt(bounds.center);
    }

    internal static string Capture(Camera camera, string name, string output, int width = 1280, int height = 720)
    {
        Debug.Log($"正在采集 {name}。");
        var target = new RenderTexture(width, height, 24, RenderTextureFormat.ARGB32);
        var picture = new Texture2D(width, height, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        var asyncCompilation = ShaderUtil.allowAsyncCompilation;
        try
        {
            ShaderUtil.allowAsyncCompilation = false;
            var request = new RenderPipeline.StandardRequest { destination = target };
            if (!RenderPipeline.SupportsRenderRequest(camera, request))
                throw new InvalidOperationException($"渲染管线无法采集机位 {name}。");
            if (name == "01-全场")
                RenderPipeline.SubmitRenderRequest(camera, request);
            RenderPipeline.SubmitRenderRequest(camera, request);
            RenderTexture.active = target;
            picture.ReadPixels(new Rect(0, 0, width, height), 0, 0);
            picture.Apply();
            var pixels = picture.GetPixels32();
            var colors = new HashSet<int>();
            for (var i = 0; i < pixels.Length; i += 97)
                colors.Add(((pixels[i].r >> 3) << 10) | ((pixels[i].g >> 3) << 5) | (pixels[i].b >> 3));
            if (colors.Count < 8)
                throw new InvalidOperationException($"机位 {name} 只有 {colors.Count} 种采样颜色，请检查渲染和构图。");
            var path = name + ".png";
            File.WriteAllBytes(Path.Combine(output, path), picture.EncodeToPNG());
            return path;
        }
        finally
        {
            ShaderUtil.allowAsyncCompilation = asyncCompilation;
            RenderTexture.active = previous;
            UnityEngine.Object.DestroyImmediate(picture);
            target.Release();
            UnityEngine.Object.DestroyImmediate(target);
        }
    }
}
