using System;
using UnityEngine;

namespace S3
{
    public sealed class S3Assets : ScriptableObject
    {
        [Serializable]
        public struct Detail
        {
            public GameObject[] levels;
        }

        public GameObject hanLi;
        public GameObject sword;
        public Detail[] pines, rocks;
        public GameObject[] pineStates, rockStates;
    }
}
