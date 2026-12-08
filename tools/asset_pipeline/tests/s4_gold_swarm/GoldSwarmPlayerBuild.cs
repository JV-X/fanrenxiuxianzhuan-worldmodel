using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;

public static class GoldSwarmPlayerBuild
{
    public static void Run()
    {
        var args = Environment.GetCommandLineArgs();
        var path = args[Array.IndexOf(args, "-swarmInputs") + 1];
        var app = args[Array.IndexOf(args, "-swarmPlayer") + 1];
        var data = File.ReadAllBytes(path);
        var source = JsonUtility.FromJson<GoldSwarmInputs>(System.Text.Encoding.UTF8.GetString(data));
        if (source.levels.Length != 3)
            throw new InvalidOperationException("噬金虫独立包需要三个已验档位。");

        PlayerSettings.runInBackground = true;
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var runner = new GameObject("噬金虫亮尘验收").AddComponent<GoldSwarmPlayer>();
        runner.data = source;
        runner.inputsSha256 = Digest(data);
        runner.models = new GoldSwarmPlayer.Model[source.levels.Length];
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        for (var i = 0; i < source.levels.Length; i++)
        {
            var level = source.levels[i];
            if (Digest(File.ReadAllBytes(level.path)) != level.sha256)
                throw new InvalidOperationException($"LOD{i} 虫群与验收指纹不一致。");
            var original = AssetDatabase.LoadAssetAtPath<GameObject>(level.path);
            var clips = AssetDatabase.LoadAllAssetsAtPath(level.path).OfType<AnimationClip>().ToDictionary(clip => clip.name);
            if (!original || level.motions.Any(motion => !clips.ContainsKey(motion.name)))
                throw new InvalidOperationException($"LOD{i} 没有成功导入噬金虫模型与既有两段动作。");
            var model = (GameObject)PrefabUtility.InstantiatePrefab(original);
            var animator = model.GetComponentInChildren<Animator>(true);
            if (animator)
                animator.enabled = false;
            model.SetActive(false);
            runner.models[i] = new GoldSwarmPlayer.Model
            {
                instance = model,
                clips = level.motions.Select(motion => clips[motion.name]).ToArray()
            };
        }

        const string materialPath = "Assets/GoldSwarmDust.mat";
        var material = AssetDatabase.LoadAssetAtPath<Material>(materialPath);
        if (!material)
        {
            var shader = AssetDatabase.LoadAssetAtPath<Shader>("Assets/GoldSwarmDust.shader");
            if (!shader)
                throw new InvalidOperationException("缺少噬金虫亮尘材质。");
            material = new Material(shader);
            AssetDatabase.CreateAsset(material, materialPath);
        }
        runner.dustMaterial = material;
        runner.shot = new GameObject("同机位").AddComponent<Camera>();
        runner.shot.orthographic = true;
        runner.shot.clearFlags = CameraClearFlags.SolidColor;
        runner.shot.backgroundColor = new Color(.020f, .033f, .055f);
        const string scenePath = "Assets/GoldSwarmPlayback.unity";
        EditorSceneManager.SaveScene(scene, scenePath);
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { scenePath }, locationPathName = app,
            target = BuildTarget.StandaloneOSX, options = BuildOptions.None
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException($"噬金虫独立播放器构建失败：{build.summary.result}");
    }

    static string Digest(byte[] data)
    {
        using var sha = SHA256.Create();
        return BitConverter.ToString(sha.ComputeHash(data)).Replace("-", "").ToLowerInvariant();
    }
}
