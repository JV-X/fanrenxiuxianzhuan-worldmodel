using UnityEngine;

public sealed class S4LandmarkSpiritPouch : MonoBehaviour
{
    public S4SpiritPouch release;
    public Transform opening, releasedParent;
    public GameObject pet;
    public CapsuleCollider shape;
    public LayerMask solidLayers;
    public LODGroup lodGroup;
    public string[] sha256;
    public const float Duration = .58f;
    public Vector3 Destination { get; private set; }
    public bool Released => pet.activeSelf;
    public bool Landed { get; private set; }
    Vector3 start;
    float age;

    public bool TryBegin(Vector3 feet, Vector3 heading)
    {
        if (Released || heading.sqrMagnitude < .5f)
            return false;

        var side = Vector3.Cross(Vector3.up, heading);
        var desired = feet + heading * 1.62f - side * .56f;
        if (!Physics.Raycast(desired + Vector3.up * .65f, Vector3.down, out var floor, 1.45f,
                solidLayers, QueryTriggerInteraction.Ignore))
            return false;

        var target = floor.point + Vector3.up * .025f;
        var length = target + Vector3.up * shape.center.y - opening.position;
        if (Physics.CheckCapsule(target + Vector3.up * .25f, target + Vector3.up * .40f, shape.radius,
                solidLayers, QueryTriggerInteraction.Ignore)
            || Physics.SphereCast(opening.position, .10f, length.normalized, out _, length.magnitude,
                solidLayers, QueryTriggerInteraction.Ignore)
            || !release.TryRelease(pet))
            return false;

        Destination = target;
        start = pet.transform.position;
        pet.transform.SetParent(releasedParent, true);
        pet.transform.rotation = Quaternion.LookRotation(-heading, Vector3.up);
        age = 0f;
        return true;
    }

    public void Advance(float dt)
    {
        if (!Released || Landed)
            return;
        age = Mathf.Clamp(age + dt, 0f, Duration);
        var t = age / Duration;
        var next = Vector3.Lerp(start, Destination, t) + Vector3.up * (.42f * 4 * t * (1 - t));
        var delta = next - pet.transform.position;
        if (Physics.SphereCast(pet.transform.position + Vector3.up * shape.center.y, shape.radius,
                delta.normalized, out _, delta.magnitude, solidLayers, QueryTriggerInteraction.Ignore))
        {
            ResetPocket();
            return;
        }
        pet.transform.position = next;
        if (age == Duration)
        {
            shape.enabled = true;
            Landed = true;
        }
    }

    public void ResetPocket()
    {
        shape.enabled = false;
        pet.SetActive(false);
        pet.transform.SetParent(transform, false);
        pet.transform.SetLocalPositionAndRotation(Vector3.zero, Quaternion.identity);
        Landed = false;
    }
}
