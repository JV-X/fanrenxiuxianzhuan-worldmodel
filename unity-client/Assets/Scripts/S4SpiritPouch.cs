using UnityEngine;

public sealed class S4SpiritPouch : MonoBehaviour
{
    [SerializeField] Transform mouth;

    public void Bind(Transform opening) => mouth = opening;

    public bool TryRelease(GameObject creature)
    {
        if (!isActiveAndEnabled || !mouth || !mouth.IsChildOf(transform)
            || !creature || creature.activeSelf || creature.transform == transform
            || !creature.transform.IsChildOf(transform) || mouth.IsChildOf(creature.transform))
            return false;

        var pet = creature.transform;
        pet.SetParent(null, true);
        pet.SetPositionAndRotation(mouth.position, mouth.rotation);
        creature.SetActive(true);
        return true;
    }
}
