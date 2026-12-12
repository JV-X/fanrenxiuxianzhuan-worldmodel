using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEditor.Animations;
using UnityEngine;

namespace S3
{
    public static class S5ArtImport
    {
        const string Generated = "Assets/S3Generated/S5";
        const string Catalog = Generated + "/Resources/S5WorldArt.asset";
        static readonly string[] Motions = { "idle", "walk", "run", "jump", "sword-swing", "hit-reaction" };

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
            var motions = Items((JObject)manifest["core_motions"], 6);
            if (!motions.Select(item => item.id).ToHashSet().SetEquals(Motions))
                throw new InvalidDataException("核心造型的 S4 动作输入无效");
            var secondary = Items((JObject)manifest["secondary_characters"], 9);
            var dais = ((JArray)manifest["outer_sea_dais_lods"]).Select((row, lod) => (id: $"dais-lod{lod}", row)).ToArray();
            if (dais.Length != 3) throw new InvalidDataException("外海传送阵台须依次提供三档");

            var placements = biomes.Concat(landmarks).Concat(characters).Concat(dais)
                .ToDictionary(item => item.id, item => VerifyFile(assembly, item.row), StringComparer.Ordinal);
            foreach (var (id, row) in secondary) placements.Add(id, VerifyFile(secondaryAssembly, row));
            var motionFiles = motions.ToDictionary(item => item.id, item => VerifyFile(assembly, item.row, suffix: ".fbx"));
            var libraryIndex = Array.IndexOf(args, "-s5LibraryHandoff");
            var props = Array.Empty<(string id, JToken row)>();
            var crowd = Array.Empty<(string id, JToken row)>();
            var breakage = Array.Empty<(string id, JToken row)>();
            var libraryFiles = new Dictionary<string, string>(StringComparer.Ordinal);
            byte[] library = null;
            string swordAnchorSource = null;
            if (libraryIndex >= 0)
            {
                library = File.ReadAllBytes(Argument(args, "-s5LibraryHandoff"));
                var source = Argument(args, "-s5S4Library", fallback: Path.GetDirectoryName(Path.GetDirectoryName(assembly)));
                var data = JObject.Parse(System.Text.Encoding.UTF8.GetString(library));
                if (data.Value<string>("format") != "s5-s4-library-handoff-v1")
                    throw new InvalidDataException("S4 全库交接格式无效");
                var propGroups = Items((JObject)data["props"], 17);
                crowd = Items((JObject)data["crowd"], 120);
                breakage = Items((JObject)data["breakage"], 4);
                if (!breakage.Select(item => item.id).ToHashSet().SetEquals(new[] { "pine", "rock", "shed", "pillar" }))
                    throw new InvalidDataException("S4 四态件类别不完整");
                swordAnchorSource = VerifyFile(source, data["formation_anchors"]["dageng-sword-array-ep159"], pathField: "file");

                void Source(string asset, JToken row) => libraryFiles.Add(asset, VerifyFile(source, row, pathField: "file"));

                JArray Levels(JToken row) => row is JArray { Count: 3 } levels ? levels :
                    throw new InvalidDataException("S4 交付模型须有三个档位");

                foreach (var (id, row) in propGroups)
                {
                    var levels = Levels(row);
                    for (var lod = 0; lod < 3; lod++)
                    {
                        var runtimePath = S5WorldArt.LibraryLevel("props", id, "", lod);
                        Source(runtimePath, levels[lod]);
                    }
                }
                foreach (var (id, row) in crowd)
                {
                    var levels = Levels(row["levels"]);
                    for (int lod = 0; lod < levels.Count; lod++)
                        Source(S5WorldArt.LibraryLevel("crowd", id, "", lod), levels[lod]);
                }
                foreach (var (id, row) in breakage)
                {
                    Source($"{S5WorldArt.LibraryRoot}/breakage/{id}/collision", row["collision"]);
                    var levels = Levels(row["levels"]);
                    for (int lod = 0; lod < levels.Count; lod++)
                        foreach (var state in new[] { "intact", "burning", "fractured", "burning_fractured" })
                            Source(S5WorldArt.LibraryLevel("breakage", id, state + "-", lod), levels[lod][state]);
                }
                props = propGroups.Select(item => (item.id, item.row[0])).ToArray();
            }
            Directory.CreateDirectory(Generated + "/Imports");
            Directory.CreateDirectory(Generated + "/Resources");
            Directory.CreateDirectory(Generated + "/Actors");
            var sharedTextures = new S5LibraryTextures(Generated + "/Imports/LibraryTextures");
            foreach (var (id, source) in placements)
                sharedTextures.Convert(source, ModelPath(id));
            foreach (var pair in motionFiles)
                File.Copy(pair.Value, MotionPath(pair.Key), overwrite: true);
            foreach (var pair in libraryFiles)
            {
                var destination = $"{Generated}/Resources/{pair.Key}.glb";
                sharedTextures.Convert(pair.Value, destination);
            }
            // 先导入共享贴图，glTFast 才能在解析模型时直接引用。
            sharedTextures.ImportTextures();
            AssetDatabase.Refresh(ImportAssetOptions.ForceSynchronousImport);
            foreach (var id in placements.Keys)
            {
                string path = ModelPath(id);
                var model = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                if (!model || !model.GetComponentInChildren<Renderer>(true))
                    throw new InvalidDataException($"Unity 未读入 S4 地标和造型网格（{id}）");
                sharedTextures.VerifyBinding(path, model);
            }
            foreach (var asset in libraryFiles.Keys)
            {
                string path = $"{Generated}/Resources/{asset}.glb";
                var model = AssetDatabase.LoadAssetAtPath<GameObject>(path);
                if (!model || !model.GetComponentInChildren<Renderer>(true))
                    throw new InvalidDataException($"Unity 未读入 S4 全库网格（{asset}）");
                sharedTextures.VerifyBinding(path, model);
            }

            var catalog = AssetDatabase.LoadAssetAtPath<S5WorldArt>(Catalog);
            var exists = catalog != null;
            if (!exists) catalog = ScriptableObject.CreateInstance<S5WorldArt>();
            catalog.handoffSha256 = Fingerprint(handoff);
            catalog.biomes = Models(biomes, skin: false);
            catalog.landmarks = Models(landmarks, skin: false, anchor: true);
            var controller = HumanMotions(motions);
            foreach (var (id, _) in crowd)
            for (int lod = 0; lod < 3; lod++)
            {
                string path = $"{Generated}/Resources/{S5WorldArt.LibraryLevel("crowd", id, "", lod)}";
                var model = AssetDatabase.LoadAssetAtPath<GameObject>(path + ".glb");
                MakeActor(new S5WorldArt.Entry { id = $"{id}-lod{lod}", model = model }, controller,
                    $"{Generated}/Actors/{id}-lod{lod}", path + "-actor");
            }
            catalog.coreCharacters = Models(characters, skin: true).Select(entry => AnimatedActor(entry, controller)).ToArray();
            var secondaryModels = Models(secondary, skin: true);
            VerifySecondary(secondaryModels, secondary);
            catalog.secondaryCharacters = secondaryModels.Select(entry => AnimatedActor(entry, controller)).ToArray();
            catalog.outerSeaDais = Models(dais, skin: false);
            catalog.librarySha256 = library == null ? "" : Fingerprint(library);
            catalog.props = props.Select(item => new S5WorldArt.Entry
                { id = item.id, sha256 = item.row.Value<string>("sha256") }).ToArray();
            catalog.crowdVariants = crowd.Select(item => item.id).ToArray();
            catalog.breakageFamilies = breakage.Select(item => item.id).ToArray();
            if (swordAnchorSource != null)
            {
                using var stream = new BinaryReader(File.OpenRead(swordAnchorSource));
                var nodes = (JArray)S5LibraryTextures.ReadModel(stream, swordAnchorSource)["nodes"];
                var center = nodes.Single(node => node.Value<string>("name") == "DagengFormationCenter");
                var focus = center["children"].Values<int>().Select(index => nodes[index])
                    .Single(node => node.Value<string>("name") == "SwordLightFocus");
                var offset = focus["translation"].Values<float>().ToArray();
                if (offset.Length != 3 || offset[0] != 0 || offset[1] <= 0 || offset[2] != 0)
                    throw new InvalidDataException("大庚剑阵缺少已验收的中心挂点");
                catalog.arrayFocus = Vector3.up * offset[1];
            }
            if (!exists) AssetDatabase.CreateAsset(catalog, Catalog);
            EditorUtility.SetDirty(catalog);
            AssetDatabase.SaveAssets();
            Debug.Log($"S5_ART_IMPORT_PASS biomes={catalog.biomes.Length} landmarks={catalog.landmarks.Length} " +
                $"characters={catalog.coreCharacters.Length} secondary={catalog.secondaryCharacters.Length} " +
                $"dais={catalog.outerSeaDais.Length} props={catalog.props.Length} crowd={crowd.Length} " +
                $"breakage={breakage.Length} libraryModels={libraryFiles.Count} libraryTextures={sharedTextures.Count} " +
                $"sha256={catalog.handoffSha256}");
        }

        static RuntimeAnimatorController HumanMotions(IEnumerable<(string id, JToken row)> rows)
        {
            using var sha = SHA256.Create();
            var clips = rows.ToDictionary(item => item.id,
                item => S4LandmarkLab.ReadHanLiClip(MotionPath(item.id), item.row.Value<string>("sha256"), sha));
            return MotionController("Human", Motions.Select(name => (name, clips[name])), "idle", human: true);
        }

        static AnimatorController MotionController(string stem, IEnumerable<(string name, AnimationClip clip)> clips,
            string defaultMotion, bool human)
        {
            var path = $"{Generated}/Actors/{stem}.controller";
            var controller = AssetDatabase.LoadAssetAtPath<AnimatorController>(path)
                ?? AnimatorController.CreateAnimatorControllerAtPath(path);
            var machine = controller.layers[0].stateMachine;
            foreach (var child in machine.states) machine.RemoveState(child.state);
            foreach (var clip in AssetDatabase.LoadAllAssetsAtPath(path).OfType<AnimationClip>())
                UnityEngine.Object.DestroyImmediate(clip, true);
            foreach (var (name, source) in clips)
            {
                var state = machine.AddState(name);
                if (human)
                {
                    var playable = UnityEngine.Object.Instantiate(source);
                    playable.name = name;
                    var settings = AnimationUtility.GetAnimationClipSettings(playable);
                    settings.loopTime = name is "idle" or "walk" or "run";
                    AnimationUtility.SetAnimationClipSettings(playable, settings);
                    AssetDatabase.AddObjectToAsset(playable, path);
                    state.motion = playable;
                }
                else state.motion = source;
                if (name == defaultMotion) machine.defaultState = state;
            }
            return controller;
        }

        static S5WorldArt.Entry AnimatedActor(S5WorldArt.Entry entry, RuntimeAnimatorController humanMotions) =>
            MakeActor(entry, humanMotions, $"{Generated}/Actors/{entry.id}", $"{Generated}/Actors/{entry.id}");

        static S5WorldArt.Entry MakeActor(S5WorldArt.Entry entry, RuntimeAnimatorController humanMotions,
            string avatarPath, string prefabPath)
        {
            var actor = new GameObject(entry.id);
            try
            {
                var model = (GameObject)PrefabUtility.InstantiatePrefab(entry.model, actor.transform);
                var beast = entry.id.StartsWith("armored-pavilion-beast-", StringComparison.Ordinal);
                Animator animator;
                if (beast)
                {
                    animator = model.GetComponentInChildren<Animator>() ?? model.AddComponent<Animator>();
                    var clips = AssetDatabase.LoadAllAssetsAtPath(ModelPath(entry.id)).OfType<AnimationClip>()
                        .ToLookup(clip => clip.name);
                    var names = new[] { "run", "turn", "hit" };
                    animator.runtimeAnimatorController = MotionController(entry.id, names.Select(name => (name, clips[name].Single())),
                        "run", human: false);
                }
                else
                {
                    animator = S0HumanoidPose.EnsureAvatar(actor.transform, avatarPath + "-avatar.asset");
                    if (!animator || !animator.isHuman || !animator.GetBoneTransform(HumanBodyBones.LeftToes) ||
                        !animator.GetBoneTransform(HumanBodyBones.RightToes))
                        throw new InvalidDataException($"S5 造型的 Humanoid 缺少已验收的鞋尖（{entry.id}）");
                    var left = animator.GetBoneTransform(HumanBodyBones.LeftUpperLeg);
                    var right = animator.GetBoneTransform(HumanBodyBones.RightUpperLeg);
                    var toe = animator.GetBoneTransform(HumanBodyBones.RightToes);
                    var foot = animator.GetBoneTransform(HumanBodyBones.RightFoot);
                    var front = Vector3.Cross(Vector3.up, right.position - left.position).normalized;
                    if (Vector3.Dot(toe.position - foot.position, front) < 0) front = -front;
                    model.transform.rotation = Quaternion.FromToRotation(front, Vector3.forward) * model.transform.rotation;
                    animator.runtimeAnimatorController = humanMotions;
                }
                animator.applyRootMotion = false;
                animator.cullingMode = AnimatorCullingMode.CullUpdateTransforms;
                var bottom = model.GetComponentsInChildren<Renderer>().Min(renderer => renderer.bounds.min.y);
                model.transform.localPosition -= Vector3.up * bottom;
                entry.model = PrefabUtility.SaveAsPrefabAsset(actor, prefabPath + ".prefab");
                if (!entry.model) throw new InvalidDataException($"Unity 未能保存角色预制体（{entry.id}）");
                return entry;
            }
            finally { UnityEngine.Object.DestroyImmediate(actor); }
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

        static string VerifyFile(string project, JToken row, string suffix = ".glb", string pathField = "from_project")
        {
            var source = Path.GetFullPath(Path.Combine(project, row.Value<string>(pathField)));
            if (!source.StartsWith(project.TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar,
                StringComparison.Ordinal) || Path.GetExtension(source) != suffix)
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
        static string MotionPath(string id) => $"{Generated}/Imports/core-{id}.fbx";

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
