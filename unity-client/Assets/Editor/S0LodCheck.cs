using System;
using System.Linq;
using System.IO;
using UnityEditor;
using UnityEngine;
using UnityEngine.Rendering;

static class S0LodCheck
{
    static readonly float[] Thresholds = { .47f, .19f, .035f };
    static readonly float[] ProbeHeights = { .64f, .31f, .11f };
    const int ProbeLayer = 30;

    [Serializable]
    internal sealed class Result
    {
        public string slot;
        public string status = "MISSING";
        public int[] triangles;
        public int[] expectedTriangles;
        public float[] thresholds;
        public float[] probeHeights;
        public int[] selectedLevel;
        public int[] matchingPixels;
    }

    [Serializable]
    internal sealed class Provenance
    {
        public string slot = string.Empty;
        public string status = string.Empty;
        public LevelProvenance[] levels = Array.Empty<LevelProvenance>();
    }

    [Serializable]
    internal sealed class LevelProvenance
    {
        public int expectedTriangles = 0;
    }

    [Serializable]
    sealed class Inputs
    {
        public Provenance[] lodProvenance = Array.Empty<Provenance>();
    }

    internal static Provenance[] ReadProvenance(string output)
    {
        return JsonUtility.FromJson<Inputs>(File.ReadAllText(Path.Combine(output, "inputs.json"))).lodProvenance;
    }

    internal static Result SetUp(string slot, Transform model, string assetDirectory, Provenance provenance)
    {
        var result = new Result { slot = slot };
        if (!model)
            return result;
        if (provenance == null || provenance.status != "MATCHED")
        {
            result.status = provenance?.status ?? "PROVENANCE_MISSING";
            return result;
        }
        if (provenance.levels?.Length != Thresholds.Length)
        {
            result.status = "PROVENANCE_INCOMPLETE";
            return result;
        }
        result.expectedTriangles = provenance.levels.Select(level => level.expectedTriangles).ToArray();

        var prefabs = Enumerable.Range(0, Thresholds.Length)
            .Select(level => AssetDatabase.LoadAssetAtPath<GameObject>($"{assetDirectory}/{slot}/LOD{level}.glb"))
            .ToArray();
        if (prefabs.Any(prefab => !prefab))
            return result;

        result.thresholds = Thresholds;
        result.probeHeights = ProbeHeights;
        result.triangles = new int[Thresholds.Length];
        result.selectedLevel = new int[Thresholds.Length];
        result.matchingPixels = new int[Thresholds.Length];
        var original = model.GetChild(0).gameObject;
        var roots = new GameObject[Thresholds.Length];
        var levels = new LOD[Thresholds.Length];
        for (var level = 0; level < levels.Length; level++)
        {
            var instance = (GameObject)PrefabUtility.InstantiatePrefab(prefabs[level], model);
            instance.name = $"LOD{level}";
            roots[level] = instance;
            var renderers = instance.GetComponentsInChildren<MeshRenderer>().Cast<Renderer>().ToArray();
            var meshes = instance.GetComponentsInChildren<MeshFilter>()
                .Select(filter => filter.sharedMesh).Where(mesh => mesh);
            result.triangles[level] = meshes.Sum(mesh => Enumerable.Range(0, mesh.subMeshCount)
                .Where(index => mesh.GetTopology(index) == MeshTopology.Triangles)
                .Sum(index => (int)mesh.GetIndexCount(index) / 3));
            levels[level] = new LOD(Thresholds[level], renderers);
        }

        if (levels.Any(level => level.renderers.Length == 0) || result.triangles[2] <= 0 ||
            result.triangles[0] <= result.triangles[1] || result.triangles[1] <= result.triangles[2] ||
            !result.triangles.SequenceEqual(result.expectedTriangles))
        {
            result.status = "INVALID_LEVEL_GEOMETRY_OR_COUNT";
            foreach (var root in roots)
                UnityEngine.Object.DestroyImmediate(root);
            return result;
        }

        original.SetActive(false);
        var group = model.gameObject.AddComponent<LODGroup>();
        group.fadeMode = LODFadeMode.None;
        group.SetLODs(levels);
        group.RecalculateBounds();
        Probe(group, levels, result);
        result.status = result.selectedLevel.Select((selected, expected) => selected == expected).All(matches => matches)
            ? "PASS" : "WRONG_RENDERED_LEVEL";
        return result;
    }

    static void Probe(LODGroup group, LOD[] levels, Result result)
    {
        var camera = new GameObject("LOD 核验相机").AddComponent<Camera>();
        camera.enabled = false;
        camera.orthographic = true;
        camera.aspect = 16f / 9f;
        camera.clearFlags = CameraClearFlags.SolidColor;
        camera.backgroundColor = Color.black;
        camera.cullingMask = 1 << ProbeLayer;
        camera.nearClipPlane = .02f;
        camera.farClipPlane = Mathf.Max(80f, group.size * 5f);
        var center = group.transform.TransformPoint(group.localReferencePoint);
        camera.transform.position = center + new Vector3(.35f, .22f, 1f).normalized * Mathf.Max(10f, group.size * 2f);
        camera.transform.LookAt(center);

        var shader = Shader.Find("Universal Render Pipeline/Unlit");
        var colors = new[] { Color.red, Color.green, Color.blue };
        var diagnosticMaterials = colors.Select(color => new Material(shader) { color = color }).ToArray();
        var original = levels.SelectMany(level => level.renderers)
            .Select(renderer => (renderer, renderer.sharedMaterials, renderer.gameObject.layer)).ToArray();
        var target = new RenderTexture(192, 108, 24, RenderTextureFormat.ARGB32);
        var image = new Texture2D(target.width, target.height, TextureFormat.RGB24, false);
        var wasActive = RenderTexture.active;
        var asyncCompilation = ShaderUtil.allowAsyncCompilation;
        var lodBias = QualitySettings.lodBias;
        var maximumLod = QualitySettings.maximumLODLevel;
        try
        {
            ShaderUtil.allowAsyncCompilation = false;
            QualitySettings.lodBias = 1f;
            QualitySettings.maximumLODLevel = 0;
            for (var level = 0; level < levels.Length; level++)
                foreach (var renderer in levels[level].renderers)
                {
                    renderer.gameObject.layer = ProbeLayer;
                    renderer.sharedMaterials = Enumerable.Repeat(diagnosticMaterials[level], renderer.sharedMaterials.Length).ToArray();
                }

            for (var view = 0; view < ProbeHeights.Length; view++)
            {
                camera.orthographicSize = group.size / (2f * ProbeHeights[view]);
                RenderPipeline.SubmitRenderRequest(camera, new RenderPipeline.StandardRequest { destination = target });
                RenderTexture.active = target;
                image.ReadPixels(new Rect(0, 0, target.width, target.height), 0, 0);
                var counts = new int[3];
                foreach (var pixel in image.GetPixels32())
                {
                    if (pixel.r > 175 && pixel.g < 70 && pixel.b < 70)
                        counts[0]++;
                    else if (pixel.g > 175 && pixel.r < 70 && pixel.b < 70)
                        counts[1]++;
                    else if (pixel.b > 175 && pixel.r < 70 && pixel.g < 70)
                        counts[2]++;
                }
                result.matchingPixels[view] = counts[view];
                result.selectedLevel[view] = Array.FindIndex(counts, count => count >= 8);
                if (counts.Count(count => count >= 8) != 1)
                    result.selectedLevel[view] = -1;
            }
        }
        finally
        {
            foreach (var (renderer, materials, layer) in original)
            {
                renderer.sharedMaterials = materials;
                renderer.gameObject.layer = layer;
            }
            QualitySettings.lodBias = lodBias;
            QualitySettings.maximumLODLevel = maximumLod;
            ShaderUtil.allowAsyncCompilation = asyncCompilation;
            RenderTexture.active = wasActive;
            target.Release();
            UnityEngine.Object.DestroyImmediate(target);
            UnityEngine.Object.DestroyImmediate(image);
            UnityEngine.Object.DestroyImmediate(camera.gameObject);
            foreach (var material in diagnosticMaterials)
                UnityEngine.Object.DestroyImmediate(material);
        }
    }
}
