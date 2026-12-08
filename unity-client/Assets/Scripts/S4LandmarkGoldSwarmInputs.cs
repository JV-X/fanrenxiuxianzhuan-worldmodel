using System;
using UnityEngine;

[Serializable]
public sealed class GoldSwarmInputs
{
    public Level[] levels;

    [Serializable]
    public sealed class Level
    {
        public int lod, count;
        public string path, sha256;
        public Motion[] motions;
    }

    [Serializable]
    public sealed class Motion
    {
        public string name;
        public float time;
        public Agent[] agents;
    }

    [Serializable]
    public sealed class Agent
    {
        public string name;
        public Vector3 start, sample;
    }
}
