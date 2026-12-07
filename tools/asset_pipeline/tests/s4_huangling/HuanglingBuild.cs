using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class HuanglingBuild
{
    [Serializable] sealed class Lod { public string file, sha256; public int triangles; }
    [Serializable] sealed class Inputs { public Lod[] lods; }

    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var destination = args[Array.IndexOf(args, "-huanglingBuild") + 1];
        var report = args[Array.IndexOf(args, "-huanglingInputs") + 1];
        var rows = JsonUtility.FromJson<Inputs>(File.ReadAllText(report)).lods;
        PlayerSettings.runInBackground = true;
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var test = new GameObject("黄灵鼎施用").AddComponent<HuanglingPlayer>();
        test.models = new GameObject[3];
        test.sourceHashes = rows.Select(r => r.sha256).ToArray();
        test.triangles = rows.Select(r => r.triangles).ToArray();
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        for (int i = 0; i < 3; i++)
        {
            var file = "Assets/Props/huangling-ding-ep194/" + rows[i].file;
            using var sha = SHA256.Create();
            var actual = string.Concat(sha.ComputeHash(File.ReadAllBytes(file)).Select(b => b.ToString("x2")));
            if (actual != rows[i].sha256)
                throw new InvalidOperationException($"LOD{i} 复制后的文件指纹不符");
            var asset = AssetDatabase.LoadAssetAtPath<GameObject>(file);
            test.models[i] = (GameObject)PrefabUtility.InstantiatePrefab(asset);
            test.models[i].SetActive(false);
        }
        const string materialPath = "Assets/HuanglingLight.mat";
        test.lightMaterial = AssetDatabase.LoadAssetAtPath<Material>(materialPath);
        if (!test.lightMaterial)
        {
            var shader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/S4HuanglingDingLight.shader");
            test.lightMaterial = new Material(shader);
            AssetDatabase.CreateAsset(test.lightMaterial, materialPath);
        }
        var lamp = new GameObject("侧光").AddComponent<Light>();
        lamp.type = LightType.Directional;
        lamp.intensity = 1.4f;
        lamp.transform.rotation = Quaternion.Euler(47, -27, 0);
        RenderSettings.ambientMode = UnityEngine.Rendering.AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.50f, .52f, .57f);
        var camera = new GameObject("摄影机").AddComponent<Camera>();
        camera.transform.position = new Vector3(.45f, .50f, -1.23f);
        camera.transform.LookAt(new Vector3(0, .27f, 0));
        camera.orthographic = true;
        camera.orthographicSize = .49f;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.015f,.024f,.029f);
        test.shot = camera;
        const string scenePath = "Assets/HuanglingPlayback.unity";
        EditorSceneManager.SaveScene(scene, scenePath);
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions {
            scenes = new[] { scenePath }, locationPathName = destination,
            target = BuildTarget.StandaloneOSX, options = BuildOptions.None
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"黄灵鼎播放器构建失败：{build.summary.result}");
    }
}
