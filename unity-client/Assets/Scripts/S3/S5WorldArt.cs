using System;
using System.Collections.Generic;
using UnityEngine;

namespace S3
{
    public sealed class S5WorldArt : ScriptableObject
    {
        [Serializable]
        public struct Entry
        {
            public string id;
            public string sha256;
            public GameObject model;
            public Vector3 entrance;
        }

        public string handoffSha256;
        public string librarySha256;
        public Entry[] biomes;
        public Entry[] landmarks;
        public Entry[] coreCharacters;
        public Entry[] secondaryCharacters;
        public Entry[] outerSeaDais;
        public Entry[] props;
        public string[] crowdVariants;
        public string[] breakageFamilies;
        public Vector3 arrayFocus;

        public bool HasCompleteLibrary => !string.IsNullOrEmpty(librarySha256) && props?.Length == 17 &&
            crowdVariants?.Length == 120 && breakageFamilies?.Length == 4 && arrayFocus.sqrMagnitude > 0;

        public const string LibraryRoot = "S5Library";
        public static string LibraryLevel(string group, string id, string state, int lod) =>
            $"{LibraryRoot}/{group}/{id}/{state}lod{lod}";

        internal sealed class Library
        {
            readonly Dictionary<string, ResourceRequest> requests = new(StringComparer.Ordinal);

            public GameObject Load(string path)
            {
                if (!Application.isPlaying) return Resources.Load<GameObject>(path);
                if (!requests.TryGetValue(path, out var request))
                {
                    request = Resources.LoadAsync<GameObject>(path);
                    requests.Add(path, request);
                }
                return request.isDone ? request.asset as GameObject : null;
            }

            public static int Level(float distanceSquared, int previous)
            {
                // 留出换档缓冲，来回走动时不反复生成同一个模型。
                float near = previous == 0 ? 26f : 22f;
                float far = previous == 2 ? 62f : 70f;
                return distanceSquared <= near * near ? 0 : distanceSquared <= far * far ? 1 : 2;
            }
        }

        public IEnumerable<(string id, GameObject model)> Actors()
        {
            const string lod = "-lod0";
            foreach (var entry in coreCharacters) yield return (entry.id, entry.model);
            foreach (var entry in secondaryCharacters)
                if (entry.id.EndsWith(lod, StringComparison.Ordinal))
                    yield return (entry.id.Substring(0, entry.id.Length - lod.Length), entry.model);
        }

        public static string StoryAsset(string identity)
        {
            const string prefix = "m2:story:";
            if (identity.StartsWith(prefix, StringComparison.Ordinal)) return identity.Substring(prefix.Length);
            return identity switch
            {
                "m2:demonic-vanguard" => "man-broad-modao-square-2",
                "m2:seven-sects-guard" => "man-lean-huangfeng-long-2",
                "m2:mulan-vanguard" => "man-broad-mulan-oval-1",
                "m2:qianyin-array-eye" => "huanglong-beam-tower-ep193",
                _ => null,
            };
        }
    }
}
