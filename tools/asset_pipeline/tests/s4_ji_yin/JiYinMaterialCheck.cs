using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

public static class JiYinMaterialCheck
{
    const string Asset = "Assets/Character/JiYin-P2-local-pbr.glb";
    static readonly string[] MapProperties = { "baseColorTexture", "normalTexture", "metallicRoughnessTexture" };

    [Serializable]
    sealed class MaterialRow
    {
        public string name, shader;
        public string[] maps;
    }

    [Serializable]
    sealed class Report
    {
        public string unity, sourceSha256;
        public int meshes, triangles;
        public float heightM, bottomM;
        public MaterialRow[] materials;
    }

    public static void Check()
    {
        var prefab = AssetDatabase.LoadAssetAtPath<GameObject>(Asset);
        Require(prefab, "glTFast 未导入极阴 P2 彩版");
        var meshes = prefab.GetComponentsInChildren<MeshFilter>(true);
        Require(meshes.Length == 38 && meshes.All(filter => filter.sharedMesh), "极阴分件缺失");
        var triangleCount = meshes.Sum(filter => filter.sharedMesh.triangles.Length / 3);
        Require(triangleCount == 20904, "极阴三角面数与制作回执不一致");

        var renderers = prefab.GetComponentsInChildren<MeshRenderer>(true);
        Require(renderers.Length == meshes.Length && renderers.All(renderer => renderer.sharedMaterials.Length == 1
            && renderer.sharedMaterial), "极阴有分件未分配材质");
        var materials = renderers.Select(renderer => renderer.sharedMaterial).Distinct().OrderBy(mat => mat.name).ToArray();
        Require(materials.Length == 2, "极阴需要两套 PBR 图集");
        var rows = materials.Select(material =>
        {
            Require(material.shader && material.shader.name != "Hidden/InternalErrorShader", "极阴材质着色器丢失");
            var maps = MapProperties.Select(property =>
            {
                Require(material.HasProperty(property), $"材质 {material.name} 缺少 {property} 属性");
                var texture = material.GetTexture(property);
                Require(texture && texture.width == 2048 && texture.height == 2048, $"材质 {material.name} 缺少 2K {property}");
                return texture.name;
            }).ToArray();
            Require(maps.Distinct().Count() == MapProperties.Length, $"材质 {material.name} 的图集通道重复");
            return new MaterialRow { name = material.name, shader = material.shader.name, maps = maps };
        }).ToArray();

        float low = renderers.Min(renderer => renderer.bounds.min.y);
        float high = renderers.Max(renderer => renderer.bounds.max.y);
        Require(Mathf.Abs(low) < .01f && Mathf.Abs(high - low - 1.8f) < .01f, "极阴导入尺度或落脚发生变化");
        var args = Environment.GetCommandLineArgs();
        var output = Array.IndexOf(args, "-jiYinReport");
        Require(output >= 0 && output + 1 < args.Length, "缺少极阴回执文件路径");
        var report = new Report
        {
            unity = Application.unityVersion,
            sourceSha256 = Digest(Asset),
            meshes = meshes.Length,
            triangles = triangleCount,
            heightM = high - low,
            bottomM = low,
            materials = rows
        };
        File.WriteAllText(args[output + 1], JsonUtility.ToJson(report, true));
    }

    static string Digest(string path)
    {
        using var contents = File.OpenRead(path);
        using var hash = SHA256.Create();
        return string.Concat(hash.ComputeHash(contents).Select(value => value.ToString("x2")));
    }

    static void Require(bool condition, string message)
    {
        if (!condition)
            throw new InvalidOperationException(message);
    }
}
