using UnityEngine;

public sealed class S4LandmarkContact : MonoBehaviour
{
    public string LastSide { get; private set; }
    public void Clear() => LastSide = null;

    void OnControllerColliderHit(ControllerColliderHit hit)
    {
        if (hit.normal.y < .6f)
            LastSide = hit.collider.name;
    }
}
