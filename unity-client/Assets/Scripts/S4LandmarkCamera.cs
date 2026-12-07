using UnityEngine;

public sealed class S4LandmarkCamera : MonoBehaviour
{
    public const float Radius = .24f;
    const float Margin = .07f;
    public LayerMask blockingLayers;

    public int ObstructionCorrections { get; private set; }
    public float LastDistance { get; private set; }

    public Vector3 Resolve(Vector3 pivot, Vector3 desired)
    {
        var offset = desired - pivot;
        var distance = offset.magnitude;
        if (distance <= .001f)
            return pivot;

        var direction = offset / distance;
        if (Physics.SphereCast(pivot, Radius, direction, out var hit, distance, blockingLayers,
                QueryTriggerInteraction.Ignore))
        {
            distance = Mathf.Max(0f, hit.distance - Margin);
            ObstructionCorrections++;
        }
        LastDistance = distance;
        return pivot + direction * distance;
    }

    public void Follow(Vector3 pivot, Vector3 desired)
    {
        var eye = Resolve(pivot, desired);
        transform.position = eye;
        if ((pivot - eye).sqrMagnitude > .0001f)
            transform.rotation = Quaternion.LookRotation(pivot - eye, Vector3.up);
    }
}
