using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace S3
{
    public static class S6SoulImport
    {
        [MenuItem("S6/Import Nascent Soul")]
        public static void Import()
        {
            const string path = "Assets/S3Generated/S5/Resources/NascentSoul.glb";
            const string expected = "61c27879a3b24c39b44ae88241b7853556b081c47159370ca9ff1841a9a3c2a4";
            string source = Path.GetFullPath(Path.Combine(Application.dataPath, "../../assets/production/s4_common_kit",
                "unity-landmarks-luoyun-breakthrough-nascent-soul/project/Assets/S4LandmarksGenerated/Imports/luoyun-nascent-soul.glb"));
            using var hash = System.Security.Cryptography.SHA256.Create();
            string Digest(string file) => BitConverter.ToString(hash.ComputeHash(File.ReadAllBytes(file))).Replace("-", "").ToLowerInvariant();
            if (!File.Exists(path) || Digest(path) != expected)
            {
                if (!File.Exists(source) || Digest(source) != expected) throw new InvalidDataException("缺少已核验的落云宗元婴模型");
                Directory.CreateDirectory(Path.GetDirectoryName(path));
                File.Copy(source, path, true);
                AssetDatabase.ImportAsset(path, ImportAssetOptions.ForceSynchronousImport);
            }
            var soul = AssetDatabase.LoadAssetAtPath<GameObject>(path);
            if (!soul || soul.GetComponentsInChildren<SkinnedMeshRenderer>(true)
                .Count(r => r.sharedMesh && r.sharedMesh.GetBlendShapeIndex("Clasped") >= 0) != 3)
                throw new InvalidDataException("元婴合手动作不完整");
        }
    }
}
