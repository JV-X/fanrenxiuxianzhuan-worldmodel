using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEngine;

namespace S3
{
    public static class S5ArtImport
    {
        const string Generated = "Assets/S3Generated/S5";
        const string Catalog = Generated + "/Resources/S5WorldArt.asset";

        public static void VerifyHandoff()
        {
            var args = Environment.GetCommandLineArgs();
            var assembly = Path.GetFullPath(Argument(args, "-s5S4Project"));
            var secondaryAssembly = Argument(args, "-s5S4SecondaryProject", fallback:
                Path.Combine(Path.GetDirectoryName(Path.GetDirectoryName(assembly)), "unity-secondary-assets/project"));
            var handoff = File.ReadAllBytes(Argument(args, "-s5ArtHandoff"));
            var manifest = JObject.Parse(System.Text.Encoding.UTF8.GetString(handoff));
            if (manifest.Value<string>("format") != "s5-s4-asset-handoff-v1")
                throw new InvalidDataException("S5 资产交接清单格式无效");
            var biomes = Items((JObject)manifest["biomes"], 8);
            var landmarks = Items((JObject)manifest["landmarks"], 15);
            var characters = Items((JObject)manifest["core_characters"], 14);
            var secondary = Items((JObject)manifest["secondary_characters"], 9);
            var dais = ((JArray)manifest["outer_sea_dais_lods"]).Select((row, lod) => (id: $"dais-lod{lod}", row)).ToArray();
            if (dais.Length != 3) throw new InvalidDataException("外海传送阵台须依次提供三档");

            var placements = biomes.Concat(landmarks).Concat(characters).Concat(dais)
                .ToDictionary(item => item.id, item => VerifyFile(assembly, item.row), StringComparer.Ordinal);
            foreach (var (id, row) in secondary) placements.Add(id, VerifyFile(secondaryAssembly, row));
            Directory.CreateDirectory(Generated + "/Imports");
            Directory.CreateDirectory(Generated + "/Resources");
            foreach (var (id, source) in placements)
                File.Copy(source, ModelPath(id), overwrite: true);
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);

            var catalog = AssetDatabase.LoadAssetAtPath<S5WorldArt>(Catalog);
            var exists = catalog != null;
            if (!exists) catalog = ScriptableObject.CreateInstance<S5WorldArt>();
            catalog.handoffSha256 = Fingerprint(handoff);
            catalog.biomes = Models(biomes, skin: false);
            catalog.landmarks = Models(landmarks, skin: false, anchor: true);
            catalog.coreCharacters = Models(characters, skin: true);
            catalog.secondaryCharacters = Models(secondary, skin: true);
            VerifySecondary(catalog.secondaryCharacters, secondary);
            catalog.outerSeaDais = Models(dais, skin: false);
            if (!exists) AssetDatabase.CreateAsset(catalog, Catalog);
            EditorUtility.SetDirty(catalog);
            AssetDatabase.SaveAssets();
            Debug.Log($"S5_ART_IMPORT_PASS biomes={catalog.biomes.Length} landmarks={catalog.landmarks.Length} " +
                $"characters={catalog.coreCharacters.Length} secondary={catalog.secondaryCharacters.Length} " +
                $"dais={catalog.outerSeaDais.Length} sha256={catalog.handoffSha256}");
        }

        static void VerifySecondary(S5WorldArt.Entry[] imported, (string id, JToken row)[] expected)
        {
            for (var index = 0; index < imported.Length; index++)
            {
                var entry = imported[index];
                var triangles = entry.model.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                    .Sum(skin => TriangleCount(skin.sharedMesh)) +
                    entry.model.GetComponentsInChildren<MeshFilter>(true).Sum(filter => TriangleCount(filter.sharedMesh));
                var row = expected[index].row;
                if (triangles != row.Value<long>("triangles"))
                    throw new InvalidDataException($"次级成品的导入三角面与 S4 不符（{entry.id}）");
                if (row.Value<string>("asset") != "armored-pavilion-beast") continue;
                var nodes = entry.model.GetComponentsInChildren<Transform>(true);
                var pavilion = nodes.SingleOrDefault(node => node.name == "Pavilion");
                if (!pavilion || !pavilion.parent || pavilion.parent.name != "PavilionSocket" ||
                    !nodes.Any(node => node.name == "SaddleMount"))
                    throw new InvalidDataException($"驮亭角兽缺少独立背亭、随动挂点或鞍座（{entry.id}）");
            }
        }

        static long TriangleCount(Mesh mesh) => mesh == null ? 0 : Enumerable.Range(0, mesh.subMeshCount)
            .Where(index => mesh.GetTopology(index) == MeshTopology.Triangles)
            .Sum(index => (long)mesh.GetIndexCount(index) / 3);

        static (string id, JToken row)[] Items(JObject group, int expected)
        {
            var entries = group.Properties().Select(property => (property.Name, property.Value)).ToArray();
            if (entries.Length != expected || entries.Any(entry => !ValidId(entry.Name)))
                throw new InvalidDataException($"S5 资产组编号或件数无效，须有 {expected} 项");
            return entries;
        }

        static bool ValidId(string id) => id.Length > 0 && id.All(ch => ch == '-' || ch is >= 'a' and <= 'z' or >= '0' and <= '9');

        static string VerifyFile(string project, JToken row)
        {
            var source = Path.GetFullPath(Path.Combine(project, row.Value<string>("from_project")));
            if (!source.StartsWith(project.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar,
                StringComparison.Ordinal) || Path.GetExtension(source) != ".glb")
                throw new InvalidDataException("S4 数据文件必须位于已验收的 Unity 项目内");
            using var stream = File.OpenRead(source);
            using var sha = SHA256.Create();
            var digest = LowerHex(sha.ComputeHash(stream));
            if (digest != row.Value<string>("sha256"))
                throw new InvalidDataException($"资产指纹已改变（{source}）");
            return source;
        }

        static S5WorldArt.Entry[] Models(IEnumerable<(string id, JToken row)> rows, bool skin, bool anchor = false) => rows.Select(item =>
        {
            var model = AssetDatabase.LoadAssetAtPath<GameObject>(ModelPath(item.id));
            if (!model || (skin ? model.GetComponentInChildren<SkinnedMeshRenderer>(true) == null
                : model.GetComponentInChildren<MeshFilter>(true) == null))
                throw new InvalidDataException($"Unity 未装入预期网格（{item.id}）");
            var entrance = Vector3.zero;
            if (anchor)
            {
                if (item.row["source_anchor"] is JObject point)
                    entrance = new Vector3(point.Value<float>("x"), point.Value<float>("y"), point.Value<float>("z"));
                else if (item.id == "outer-sea-transport-hall")
                {
                    var start = model.GetComponentsInChildren<Transform>(true).Single(child => child.name == "HallStart");
                    entrance = model.transform.InverseTransformPoint(start.position);
                }
                else throw new InvalidDataException($"地标缺少已验收的入口（{item.id}）");
            }
            return new S5WorldArt.Entry
            {
                id = item.id, sha256 = item.row.Value<string>("sha256"), model = model, entrance = entrance,
            };
        }).ToArray();

        static string ModelPath(string id) => $"{Generated}/Imports/{id}.glb";

        static string Fingerprint(byte[] contents)
        {
            using var sha = SHA256.Create();
            return LowerHex(sha.ComputeHash(contents));
        }

        static string LowerHex(byte[] bytes) => BitConverter.ToString(bytes).Replace("-", "").ToLowerInvariant();

        static string Argument(string[] args, string name, string fallback = null)
        {
            var index = Array.IndexOf(args, name);
            if (index < 0 && fallback != null) return Path.GetFullPath(fallback);
            if (index < 0 || index == args.Length - 1) throw new ArgumentException($"缺少 {name}");
            return Path.GetFullPath(args[index + 1]);
        }
    }
}
