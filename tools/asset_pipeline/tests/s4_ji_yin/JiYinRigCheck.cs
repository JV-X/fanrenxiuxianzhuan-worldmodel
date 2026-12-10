using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;

public static class JiYinRigCheck
{
    const string Model = "Assets/Character/JiYin-rigged.glb";
    static readonly string[] PhysicsBones = {
        "Hips", "Spine", "Chest", "Head", "Left_UpperArm", "Left_LowerArm",
        "Right_UpperArm", "Right_LowerArm", "Left_UpperLeg", "Left_LowerLeg",
        "Right_UpperLeg", "Right_LowerLeg"
    };

    [Serializable]
    sealed class Bones
    {
        public string name;
        public int vertices;
    }

    [Serializable]
    sealed class Report
    {
        public string sourceSha256, unity;
        public int meshes, triangles, mappedBones, leftSole, rightSole, innerLegs, appearanceParts;
        public float heightM, bottomM;
        public Bones[] dominantPhysicsSamples;
        public bool passed;
    }

    public static void Check()
    {
        var model = AssetDatabase.LoadAssetAtPath<GameObject>(Model);
        Require(model, "极阴绑定 GLB 导入失败");
        var root = new GameObject("JiYin rig check");
        try
        {
            var actor = (GameObject)PrefabUtility.InstantiatePrefab(model, root.transform);
            var skins = actor.GetComponentsInChildren<SkinnedMeshRenderer>();
            var appearanceParts = skins.Count(skin => skin.name is "JiYin_BeardTufts" or "JiYin_PauldronScales");
            Require(appearanceParts is 0 or 2 && skins.Length == 40 + appearanceParts, "极阴蒙皮分件不全");
            var avatar = S0HumanoidPose.EnsureAvatar(root.transform, "Assets/Character/JiYinAvatar.asset");
            Require(avatar && avatar.avatar && avatar.avatar.isHuman && avatar.avatar.isValid, "极阴人形 Avatar 无效");
            var mapped = Enumerable.Range(0, (int)HumanBodyBones.LastBone)
                .Count(index => avatar.GetBoneTransform((HumanBodyBones)index));
            Require(mapped == 21 && avatar.GetBoneTransform(HumanBodyBones.LeftToes)
                && avatar.GetBoneTransform(HumanBodyBones.RightToes), "极阴人形映射或鞋尖不全");
            var materials = skins.Select(skin => skin.sharedMaterial).Distinct().ToArray();
            Require(materials.Length == 3 + appearanceParts, "极阴绑定版 PBR 图集不全");
            foreach (var material in materials)
            {
                Require(material && material.shader && material.shader.name != "Hidden/InternalErrorShader", "极阴着色器缺失");
                foreach (var property in new[] { "baseColorTexture", "normalTexture", "metallicRoughnessTexture" })
                {
                    var texture = material.HasProperty(property) ? material.GetTexture(property) : null;
                    var size = material.name is "JiYin-portrait-and-armor" or "JiYin-robe" ? 2048 : 256;
                    Require(texture && texture.width == size && texture.height == size, $"极阴材质缺少 {size} 像素的 {property}");
                }
            }
            var report = ReadSkin(skins);
            CheckLegCoverage(skins, avatar);
            report.innerLegs = 2;
            report.appearanceParts = appearanceParts;
            report.unity = Application.unityVersion;
            report.mappedBones = mapped;
            using var hash = SHA256.Create();
            using var contents = File.OpenRead(Model);
            report.sourceSha256 = string.Concat(hash.ComputeHash(contents).Select(value => value.ToString("x2")));
            report.passed = true;
            var arguments = Environment.GetCommandLineArgs();
            var output = Array.IndexOf(arguments, "-jiYinRigReport");
            Require(output >= 0 && output + 1 < arguments.Length, "缺少极阴绑定回执路径");
            File.WriteAllText(arguments[output + 1], JsonUtility.ToJson(report, true));
        }
        finally { UnityEngine.Object.DestroyImmediate(root); }
    }

    static Report ReadSkin(SkinnedMeshRenderer[] skins)
    {
        var mesh = new Mesh();
        var report = new Report { meshes = skins.Length, bottomM = float.PositiveInfinity };
        var top = float.NegativeInfinity;
        var samples = PhysicsBones.ToDictionary(bone => bone, _ => 0);
        try
        {
            foreach (var skin in skins)
            {
                var shared = skin.sharedMesh;
                Require(shared && shared.isReadable, $"极阴 {skin.name} 蒙皮不可读");
                report.triangles += shared.triangles.Length / 3;
                skin.BakeMesh(mesh);
                var weights = shared.boneWeights;
                var vertices = mesh.vertices;
                Require(weights.Length == vertices.Length, $"极阴 {skin.name} 蒙皮不完整");
                for (var index = 0; index < vertices.Length; index++)
                {
                    var value = weights[index];
                    Require(Mathf.Abs(value.weight0 + value.weight1 + value.weight2 + value.weight3 - 1f) < .001f,
                        $"极阴 {skin.name} 存在未归一权重点");
                    var bone = skin.bones[value.boneIndex0];
                    while (bone && !samples.ContainsKey(bone.name)) bone = bone.parent;
                    if (bone) samples[bone.name]++;
                    var y = skin.transform.TransformPoint(vertices[index]).y;
                    report.bottomM = Mathf.Min(y, report.bottomM);
                    top = Mathf.Max(y, top);
                    if (y <= .052f && skin.name == "JiYinP2_11") report.leftSole++;
                    if (y <= .052f && skin.name == "JiYinP2_10") report.rightSole++;
                }
            }
        }
        finally { UnityEngine.Object.DestroyImmediate(mesh); }
        report.heightM = top - report.bottomM;
        report.dominantPhysicsSamples = samples.Select(row => new Bones { name = row.Key, vertices = row.Value }).ToArray();
        Require(report.triangles >= 22416 && Mathf.Abs(report.heightM - 1.8f) < .01f && Mathf.Abs(report.bottomM) < .01f,
            "极阴原网格面数、身高或脚底变化");
        Require(report.leftSole >= 20 && report.rightSole >= 20, "极阴鞋底样本不足");
        var shortBones = samples.Where(row => row.Value < 8).Select(row => row.Key).ToArray();
        Require(shortBones.Length == 0, $"极阴存在贴体碰撞采样不足的骨骼 {string.Join(", ", shortBones)}");
        return report;
    }

    static void CheckLegCoverage(SkinnedMeshRenderer[] skins, Animator avatar)
    {
        var scratch = new Mesh();
        try
        {
            foreach (var (name, shoe, shin, ankle) in new[] {
                ("Left", "JiYinP2_11", HumanBodyBones.LeftLowerLeg, HumanBodyBones.LeftFoot),
                ("Right", "JiYinP2_10", HumanBodyBones.RightLowerLeg, HumanBodyBones.RightFoot) })
            {
                var leg = skins.Single(skin => skin.name == $"JiYin_InnerLeg_{name}");
                var boot = skins.Single(skin => skin.name == shoe);
                var knee = avatar.GetBoneTransform(shin);
                var foot = avatar.GetBoneTransform(ankle);
                var rest = knee.localRotation;
                try
                {
                    foreach (var degrees in new[] { 0f, -49f, 65f })
                    {
                        knee.localRotation = rest * Quaternion.AngleAxis(degrees, Vector3.right);
                        var direction = (foot.position - knee.position).normalized;
                        var cuffVertices = Positions(leg).Where(point =>
                            Vector3.Dot(point - foot.position, direction) >= -.045f).ToArray();
                        var shoeVertices = Positions(boot);
                        var overlap = cuffVertices.Any(point => shoeVertices.Any(shoePoint => Vector3.Distance(point, shoePoint) < .038f));
                        Require(overlap, $"极阴{name}侧裤腿与鞋口在 {degrees}° 屈膝时断开");
                    }
                }
                finally { knee.localRotation = rest; }
            }
        }
        finally { UnityEngine.Object.DestroyImmediate(scratch); }

        Vector3[] Positions(SkinnedMeshRenderer skin)
        {
            skin.BakeMesh(scratch);
            return scratch.vertices.Select(skin.transform.TransformPoint).ToArray();
        }
    }

    static void Require(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }
}
