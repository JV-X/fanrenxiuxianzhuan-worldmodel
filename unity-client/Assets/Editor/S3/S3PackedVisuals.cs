using System.Collections.Generic;
using System.IO;
using UnityEditor;
using UnityEngine;
using UnityEngine.Experimental.Rendering;
using UnityEngine.Rendering;
using Object = UnityEngine.Object;

namespace S3
{
    sealed class S3PackedVisuals
    {
        const string Folder = "Assets/S3Generated/Packed";
        readonly Dictionary<(Texture2D, int), Texture2D> textures = new();

        public S3PackedVisuals() => Directory.CreateDirectory(Folder);

        public GameObject SaveModel(GameObject source, string stem)
        {
            var root = (GameObject)PrefabUtility.InstantiatePrefab(source);
            try
            {
                PrefabUtility.UnpackPrefabInstance(root, PrefabUnpackMode.Completely, InteractionMode.AutomatedAction);
                var pine = stem.StartsWith("Pine-", System.StringComparison.Ordinal)
                    || stem.StartsWith("tree-", System.StringComparison.Ordinal);
                PackMaterials(root, stem, 1024, pine);
                return PrefabUtility.SaveAsPrefabAsset(root, $"{Folder}/{stem}.prefab");
            }
            finally { Object.DestroyImmediate(root); }
        }

        public void PackMaterials(GameObject root, string stem, int limit, bool pine = false)
        {
            var packed = new Dictionary<Material, Material>();
            foreach (var renderer in root.GetComponentsInChildren<Renderer>(true))
            {
                var materials = renderer.sharedMaterials;
                for (var index = 0; index < materials.Length; index++)
                {
                    var original = materials[index];
                    if (!original) continue;
                    if (!packed.TryGetValue(original, out var material))
                    {
                        var path = $"{Folder}/{stem}-{packed.Count:00}.mat";
                        material = AssetDatabase.LoadAssetAtPath<Material>(path);
                        var clone = new Material(original) { name = original.name };
                        for (var prop = 0; prop < clone.shader.GetPropertyCount(); prop++)
                        {
                            if (clone.shader.GetPropertyType(prop) != ShaderPropertyType.Texture) continue;
                            var key = clone.shader.GetPropertyNameId(prop);
                            if (clone.GetTexture(key) is Texture2D texture && AssetDatabase.Contains(texture))
                                clone.SetTexture(key, Pack(texture, limit));
                        }
                        if (pine && clone.HasProperty("baseColorTexture"))
                        {
                            var baseMap = clone.GetTexture("baseColorTexture");
                            var color = clone.HasProperty("baseColorFactor") ? clone.GetColor("baseColorFactor") : Color.white;
                            clone.shader = Shader.Find("S3/Pine");
                            if (baseMap) clone.SetTexture("_BaseMap", baseMap);
                            clone.SetColor("_BaseColor", color);
                        }
                        if (material)
                        {
                            EditorUtility.CopySerialized(clone, material);
                            Object.DestroyImmediate(clone);
                        }
                        else
                        {
                            AssetDatabase.CreateAsset(clone, path);
                            material = clone;
                        }
                        packed.Add(original, material);
                    }
                    materials[index] = material;
                }
                renderer.sharedMaterials = materials;
            }
        }

        Texture2D Pack(Texture2D original, int limit)
        {
            if (textures.TryGetValue((original, limit), out var prior)) return prior;
            var linear = !GraphicsFormatUtility.IsSRGBFormat(original.graphicsFormat);
            var ratio = Mathf.Min(1f, limit / (float)Mathf.Max(original.width, original.height));
            var width = Mathf.Max(4, Mathf.RoundToInt(original.width * ratio / 4) * 4);
            var height = Mathf.Max(4, Mathf.RoundToInt(original.height * ratio / 4) * 4);
            var fingerprint = original.imageContentsHash.ToString();
            if (!original.imageContentsHash.isValid &&
                AssetDatabase.TryGetGUIDAndLocalFileIdentifier(original, out string guid, out long id))
                fingerprint = guid + "-" + id;

            var identity = $"{fingerprint}-{width}x{height}-{linear}";
            var path = $"{Folder}/T-{identity}.asset";
            var texture = AssetDatabase.LoadAssetAtPath<Texture2D>(path);
            if (!texture)
            {
                var render = RenderTexture.GetTemporary(width, height, 0, RenderTextureFormat.ARGB32,
                    linear ? RenderTextureReadWrite.Linear : RenderTextureReadWrite.sRGB);
                var previous = RenderTexture.active;
                try
                {
                    Graphics.Blit(original, render);
                    RenderTexture.active = render;
                    texture = new Texture2D(width, height, TextureFormat.RGBA32, true, linear)
                    {
                        name = original.name, wrapModeU = original.wrapModeU, wrapModeV = original.wrapModeV,
                        filterMode = FilterMode.Trilinear, anisoLevel = original.anisoLevel,
                    };
                    texture.ReadPixels(new Rect(0, 0, width, height), 0, 0);
                    texture.Apply();
                    EditorUtility.CompressTexture(texture, TextureFormat.DXT5, TextureCompressionQuality.Normal);
                    texture.Apply(false, true);
                    AssetDatabase.CreateAsset(texture, path);
                }
                finally
                {
                    RenderTexture.active = previous;
                    RenderTexture.ReleaseTemporary(render);
                }
            }
            textures.Add((original, limit), texture);
            return texture;
        }
    }
}
