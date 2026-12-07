using System;
using UnityEngine;

[Serializable]
public sealed class S4BreakageLane
{
    public string asset;
    public Collider floor;
    public S4Breakable intact;
    public S4Breakable source;
    public S4Breakable neighbor;
}
