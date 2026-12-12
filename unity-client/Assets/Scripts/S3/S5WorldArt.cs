using System;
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
    }
}
