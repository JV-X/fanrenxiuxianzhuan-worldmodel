using System;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using UnityEditor;
using UnityEditor.Build.Reporting;
using UnityEditor.SceneManagement;
using UnityEngine;
using UnityEngine.Rendering;

public static class TianlanPlayerBuild
{
    const string Files = "Assets/Tianlan";
    const string SceneFile = Files + "/TianlanStandalone.unity";

    [Serializable] sealed class Manifest
    {
        public string sourceLabel;
        public int fps;
        public TianlanPlayer.Display[] levels;
        public TianlanPlayer.Clip[] moves;
        public Vector3 mouthInModel;
        public CodeInput[] codeInputs;
    }

    [Serializable] sealed class CodeInput
    {
        public string path, sha256;
    }

    public static void Build()
    {
        var args = Environment.GetCommandLineArgs();
        var at = Array.IndexOf(args, "-s4TianlanPlayer");
        if (at < 0 || at + 1 >= args.Length)
            throw new InvalidOperationException("缺失本地玩家包输出位置");
        var app = args[at + 1];
        AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
        var manifestPath = Files + "/manifest.json";
        var details = JsonUtility.FromJson<Manifest>(File.ReadAllText(manifestPath));
        if (details.sourceLabel != "小说补做" || details.fps != 24 ||
            details.levels.Length != 3 || details.moves.Length != 4 || details.codeInputs.Length != 15)
            throw new InvalidOperationException("天澜玩家包候选清单不符");
        foreach (var input in details.codeInputs)
            if (Digest(input.path) != input.sha256)
                throw new InvalidOperationException(input.path + " 不匹配本次构建指纹");
        for (var i = 0; i < details.levels.Length; i++)
        {
            var item = details.levels[i];
            var path = Files + "/" + item.name + ".glb";
            if (Digest(path) != item.sha256)
                throw new InvalidOperationException(item.name + " 不匹配输入指纹");
            item.prefab = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!item.prefab)
                throw new InvalidOperationException("缺少玩家包输入 " + path);
            var skin = item.prefab.GetComponentsInChildren<SkinnedMeshRenderer>().Single();
            var length = Enumerable.Range(0, skin.sharedMesh.subMeshCount)
                .Sum(id => (int)skin.sharedMesh.GetIndexCount(id) / 3);
            if (length != item.triangles || skin.bones.Select(bone => bone.name).Distinct().Count() != 25)
                throw new InvalidOperationException(item.name + " 的三角面或骨骼与候选报告不符");
            var clips = AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>().ToLookup(clip => clip.name);
            item.clips = details.moves.Select(move =>
            {
                var clip = clips[move.id].Single();
                if (Mathf.Abs(clip.length - move.endSeconds) > .0001f)
                    throw new InvalidOperationException(move.id + " 的终止帧与候选报告不符");
                return clip;
            }).ToArray();
        }
        var scene = EditorSceneManager.NewScene(NewSceneSetup.EmptyScene, NewSceneMode.Single);
        var pipeline = AssetDatabase.LoadAssetAtPath<RenderPipelineAsset>("Assets/Settings/PC_RPAsset.asset");
        GraphicsSettings.defaultRenderPipeline = pipeline;
        QualitySettings.renderPipeline = pipeline;

        var ground = GameObject.CreatePrimitive(PrimitiveType.Cube);
        ground.name = "天澜玩家包水平落地面";
        ground.transform.localScale = new Vector3(60, 1, 60);
        ground.transform.position = Vector3.down * .5f;
        ground.layer = S4BeastTrial.FloorLayer;
        ground.GetComponent<MeshRenderer>().sharedMaterial = MakeMaterial("Ground", "Universal Render Pipeline/Lit",
            new Color(.21f,.28f,.31f));

        var key = new GameObject("斜照主光").AddComponent<Light>();
        key.type = LightType.Directional;
        key.transform.rotation = Quaternion.Euler(43,-41,0);
        key.intensity = 1.6f;
        key.shadows = LightShadows.Soft;
        RenderSettings.ambientMode = AmbientMode.Flat;
        RenderSettings.ambientLight = new Color(.56f,.60f,.67f);

        var camera = new GameObject("天澜玩家包相机").AddComponent<Camera>();
        var center = new Vector3(.2f,2.3f,1.55f);
        camera.transform.position = center + new Vector3(-9,5.45f,4.5f);
        camera.transform.LookAt(center);
        camera.orthographic = true;
        camera.orthographicSize = 5.5f;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = new Color(.14f,.20f,.26f);
        camera.nearClipPlane = .05f;
        camera.farClipPlane = 90;
        camera.gameObject.tag = "MainCamera";

        var target = GameObject.CreatePrimitive(PrimitiveType.Cylinder);
        target.name = "雷遁示意靶";
        target.transform.position = new Vector3(0, .38f, 8.55f);
        target.transform.localScale = new Vector3(.64f, .36f, .64f);
        target.GetComponent<Collider>().enabled = false;
        target.GetComponent<Renderer>().sharedMaterial = MakeMaterial("Target", "Universal Render Pipeline/Lit",
            new Color(.24f,.31f,.4f));

        var controller = new GameObject("S4 天澜圣兽独立互动").AddComponent<TianlanPlayer>();
        controller.displays = details.levels;
        controller.clips = details.moves;
        controller.animationFps = details.fps;
        controller.inputsSha256 = Digest(manifestPath);
        controller.mouthInModel = details.mouthInModel;
        controller.cameraView = camera;
        controller.target = target;
        controller.particleMaterial = MakeMaterial("Elemental Particles", "Tianlan/Stage Particles", Color.white);
        controller.ghostMaterial = MakeMaterial("Mist Reflection", "Universal Render Pipeline/Unlit",
            new Color(.54f,.74f,.79f,.27f), transparent: true);
        controller.arcMaterial = MakeMaterial("Lightning Cue", "Universal Render Pipeline/Unlit",
            new Color(.43f,.74f,1.0f));
        if (!EditorSceneManager.SaveScene(scene, SceneFile))
            throw new InvalidOperationException("无法保存天澜独立试验场");
        PlayerSettings.productName = "TianlanAvatar";
        PlayerSettings.defaultScreenWidth = 1280;
        PlayerSettings.defaultScreenHeight = 720;
        PlayerSettings.runInBackground = true;
        var build = BuildPipeline.BuildPlayer(new BuildPlayerOptions
        {
            scenes = new[] { SceneFile },
            target = BuildTarget.StandaloneOSX,
            locationPathName = app,
            options = BuildOptions.Development
        });
        if (build.summary.result != BuildResult.Succeeded)
            throw new InvalidOperationException("天澜独立玩家包没有构建成功：" + build.summary.result);
    }

    static string Digest(string path)
    {
        using var stream = File.OpenRead(path);
        using var sha = SHA256.Create();
        return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }

    static Material MakeMaterial(string name, string shaderName, Color color, bool transparent = false)
    {
        var shader = Shader.Find(shaderName);
        if (!shader)
            throw new InvalidOperationException("独立试件找不到着色器 " + shaderName);
        var path = $"{Files}/{name}.mat";
        var material = AssetDatabase.LoadAssetAtPath<Material>(path);
        if (!material)
        {
            material = new Material(shader);
            AssetDatabase.CreateAsset(material,path);
        }
        if (material.HasProperty("_BaseColor"))
            material.SetColor("_BaseColor",color);
        if (transparent)
        {
            material.SetFloat("_Surface",1);
            material.SetFloat("_SrcBlend",(float)BlendMode.SrcAlpha);
            material.SetFloat("_DstBlend",(float)BlendMode.OneMinusSrcAlpha);
            material.SetFloat("_ZWrite",0);
            material.EnableKeyword("_SURFACE_TYPE_TRANSPARENT");
            material.SetOverrideTag("RenderType","Transparent");
            material.renderQueue = (int)RenderQueue.Transparent;
        }
        EditorUtility.SetDirty(material);
        return material;
    }
}
