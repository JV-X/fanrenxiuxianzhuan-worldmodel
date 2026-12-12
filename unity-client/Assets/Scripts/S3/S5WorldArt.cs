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
            return identity.StartsWith(prefix, StringComparison.Ordinal) ? identity.Substring(prefix.Length) : null;
        }
    }
}
