using UnityEngine;

public sealed class S4LandmarkHanLiDisplay : MonoBehaviour
{
    public SkinnedMeshRenderer skin;
    public string sha256;

    public void Face(Vector3 direction)
    {
        direction.y = 0;
        if (direction.sqrMagnitude > .01f)
            transform.rotation = Quaternion.LookRotation(direction, Vector3.up);
    }
}
