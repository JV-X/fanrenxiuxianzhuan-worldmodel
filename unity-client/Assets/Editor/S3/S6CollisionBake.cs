using System;
using System.IO;
using System.Linq;
using UnityEditor;
using UnityEngine;

namespace S3
{
    public static class S6CollisionBake
    {
        [MenuItem("S6/Bake Landmark Solids")]
        public static void Bake()
        {
            var art = Resources.Load<S5WorldArt>("S5WorldArt");
            if (!art || art.landmarks.Length == 0) throw new InvalidOperationException("缺少地标清单");
            var folder = Application.streamingAssetsPath;
            Directory.CreateDirectory(folder);
            var path = Path.Combine(folder, "landmarks.bytes");
            using (var file = new BinaryWriter(File.Create(path + ".tmp")))
            {
                file.Write(0x53360001);
                foreach (var entry in art.landmarks.OrderBy(e => e.id, StringComparer.Ordinal))
                {
                    var root = entry.model.transform;
                    var origin = entry.entrance;
                    foreach (var filter in root.GetComponentsInChildren<MeshFilter>())
                    {
                        var group = filter.transform;
                        while (group != root && !group.name.StartsWith("Solid_", StringComparison.Ordinal))
                            group = group.parent;
                        if (group == root || group.name == "Solid_Terrain") continue;
                        var mesh = filter.sharedMesh;
                        var points = mesh.vertices;
                        var indices = mesh.triangles;
                        var toRoot = root.worldToLocalMatrix * filter.transform.localToWorldMatrix;
                        var key = System.Text.Encoding.UTF8.GetBytes(entry.id);
                        file.Write(key.Length);
                        file.Write(key);
                        file.Write(origin.x);
                        file.Write(-origin.z);
                        file.Write(indices.Length);
                        foreach (var i in indices)
                        {
                            var p = toRoot.MultiplyPoint3x4(points[i]) - origin;
                            file.Write(p.x);
                            file.Write(p.y);
                            file.Write(-p.z);
                        }
                    }
                }
            }
            File.Copy(path + ".tmp", path, true);
            File.Delete(path + ".tmp");
            AssetDatabase.Refresh();
        }
    }
}
