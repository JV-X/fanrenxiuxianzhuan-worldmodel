using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Security.Cryptography;
using System.Text;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEditor;
using UnityEngine;

namespace S3
{
    internal sealed class S5LibraryTextures
    {
        const uint Glb = 0x46546c67, JsonChunk = 0x4e4f534a, BinChunk = 0x004e4942;
        readonly string textureDirectory;
        readonly HashSet<string> texturePaths = new(StringComparer.Ordinal);
        readonly Dictionary<string, HashSet<string>> texturesByModel = new(StringComparer.Ordinal);

        public int Count => texturePaths.Count;

        public S5LibraryTextures(string textureDirectory) => this.textureDirectory = textureDirectory;

        public void Convert(string source, string target)
        {
            using var input = new BinaryReader(File.OpenRead(source));
            var model = ReadModel(input, source);
            if (model["images"] is not JArray images || images.Count == 0)
            {
                Save(target, File.ReadAllBytes(source));
                return;
            }
            var binBytes = input.ReadInt32();
            if (input.ReadUInt32() != BinChunk) throw new InvalidDataException($"S4 GLB 缺少 BIN（{source}）");
            var binary = input.ReadBytes(binBytes);
            var views = (JArray)model["bufferViews"];
            if (model["buffers"] is not JArray { Count: 1 } buffers || binary.Length != binBytes)
                throw new InvalidDataException($"S4 GLB 缓冲结构无效（{source}）");

            var gamma = new HashSet<int>();
            foreach (var material in model["materials"] ?? new JArray())
            {
                if (material["pbrMetallicRoughness"]?["baseColorTexture"] is JToken color)
                    gamma.Add(color.Value<int>("index"));
                if (material["emissiveTexture"] is JToken emission) gamma.Add(emission.Value<int>("index"));
            }
            var unpacked = new JArray();
            var imageMapping = new Dictionary<(int image, bool gamma), int>();
            var modelPaths = new HashSet<string>(StringComparer.Ordinal);
            texturesByModel.Add(target, modelPaths);
            var textures = (JArray)model["textures"];
            for (int index = 0; index < textures.Count; index++)
            {
                var texture = textures[index];
                var key = (image: texture.Value<int>("source"), gamma: gamma.Contains(index));
                if (!imageMapping.TryGetValue(key, out var sharedIndex))
                {
                    var image = images[key.image];
                    var view = views[image.Value<int>("bufferView")];
                    var bytes = binary.AsSpan(view.Value<int>("byteOffset"), view.Value<int>("byteLength")).ToArray();
                    var extension = image.Value<string>("mimeType") switch
                    {
                        "image/png" => ".png",
                        "image/jpeg" => ".jpg",
                        _ => throw new InvalidDataException($"S4 贴图类型不受支持（{source}）"),
                    };
                    using var sha = SHA256.Create();
                    var hash = BitConverter.ToString(sha.ComputeHash(bytes)).Replace("-", "").ToLowerInvariant();
                    string path = $"{textureDirectory}/{hash}{(key.gamma ? "-color" : "-linear")}{extension}";
                    if (texturePaths.Add(path)) Save(path, bytes);
                    modelPaths.Add(path);
                    sharedIndex = unpacked.Count;
                    imageMapping.Add(key, sharedIndex);
                    unpacked.Add(new JObject { ["uri"] = Path.GetRelativePath(Path.GetDirectoryName(target), path) });
                }
                texture["source"] = sharedIndex;
            }
            model["images"] = unpacked;

            using var packed = new MemoryStream();
            var newViews = new JArray();
            var viewMapping = new Dictionary<int, int>();
            foreach (var reference in model.SelectTokens("$..bufferView").Cast<JValue>().ToArray())
            {
                int original = reference.Value<int>();
                if (!viewMapping.TryGetValue(original, out var mapped))
                {
                    var view = (JObject)views[original].DeepClone();
                    var length = view.Value<int>("byteLength");
                    int start = view.Value<int>("byteOffset");
                    Align(packed, 0);
                    view["byteOffset"] = packed.Position;
                    packed.Write(binary, start, length);
                    mapped = newViews.Count;
                    viewMapping.Add(original, mapped);
                    newViews.Add(view);
                }
                reference.Value = mapped;
            }
            model["bufferViews"] = newViews;
            buffers[0]["byteLength"] = packed.Length;

            using var json = new MemoryStream();
            json.Write(Encoding.UTF8.GetBytes(model.ToString(Formatting.None)));
            Align(json, 32);
            Align(packed, 0);
            using var result = new MemoryStream();
            using var output = new BinaryWriter(result);
            output.Write(Glb);
            output.Write(2u);
            output.Write(checked(28 + (int)(json.Length + packed.Length)));
            output.Write((int)json.Length);
            output.Write(JsonChunk);
            json.WriteTo(result);
            output.Write((int)packed.Length);
            output.Write(BinChunk);
            packed.WriteTo(result);
            Save(target, result.ToArray());
        }

        public static JObject ReadModel(BinaryReader input, string source)
        {
            if (input.ReadUInt32() != Glb || input.ReadUInt32() != 2 || input.ReadUInt32() != input.BaseStream.Length)
                throw new InvalidDataException($"S4 网格文件不是 GLB 2（{source}）");
            var jsonBytes = input.ReadInt32();
            if (input.ReadUInt32() != JsonChunk) throw new InvalidDataException($"S4 GLB 缺少 JSON（{source}）");
            return JObject.Parse(Encoding.UTF8.GetString(input.ReadBytes(jsonBytes)));
        }

        public void ImportTextures()
        {
            foreach (var path in texturePaths)
            {
                if (string.IsNullOrEmpty(AssetDatabase.AssetPathToGUID(path)))
                    AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceSynchronousImport);
                if (!AssetDatabase.LoadAssetAtPath<Texture2D>(path))
                    throw new InvalidDataException($"Unity 未读入 S4 共享贴图（{path}）");
            }
        }

        public void VerifyBinding(string path, GameObject model)
        {
            if (!texturesByModel.TryGetValue(path, out var expected)) return;
            var actual = model.GetComponentsInChildren<Renderer>(true)
                .SelectMany(renderer => renderer.sharedMaterials).Where(material => material).Distinct()
                .SelectMany(material => material.GetTexturePropertyNames().Select(material.GetTexture))
                .Where(texture => texture).Select(AssetDatabase.GetAssetPath).ToHashSet(StringComparer.Ordinal);
            if (!expected.IsSubsetOf(actual))
                throw new InvalidDataException($"S4 模型未绑定全部共享贴图（{path}）");
        }

        static void Align(MemoryStream data, byte pad)
        {
            while ((data.Length & 3) != 0) data.WriteByte(pad);
        }

        static void Save(string target, byte[] bytes)
        {
            if (File.Exists(target) && File.ReadAllBytes(target).AsSpan().SequenceEqual(bytes)) return;
            Directory.CreateDirectory(Path.GetDirectoryName(target));
            File.WriteAllBytes(target, bytes);
        }
    }

    sealed class S5SharedTextureImport : AssetPostprocessor
    {
        public override uint GetVersion() => 2;

        void OnPreprocessTexture()
        {
            if (!assetPath.StartsWith("Assets/S3Generated/S5/Imports/LibraryTextures/", StringComparison.Ordinal)) return;
            var settings = (TextureImporter)assetImporter;
            settings.sRGBTexture = Path.GetFileNameWithoutExtension(assetPath).EndsWith("-color", StringComparison.Ordinal);
            settings.npotScale = TextureImporterNPOTScale.None;
            settings.maxTextureSize = 4096;
            settings.textureCompression = TextureImporterCompression.CompressedHQ;
            settings.compressionQuality = 100;
            settings.mipmapEnabled = true;
            settings.wrapMode = TextureWrapMode.Repeat;
            settings.filterMode = FilterMode.Trilinear;
        }
    }
}
