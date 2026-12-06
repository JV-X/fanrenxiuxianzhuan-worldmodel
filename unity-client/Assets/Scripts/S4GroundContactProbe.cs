using System.Collections.Generic;
using UnityEngine;

public sealed class S4GroundContactProbe : MonoBehaviour
{
    public Collider floor;
    public bool HasContact { get; private set; }
    public readonly HashSet<string> HitObjects = new();

    public void ClearContacts()
    {
        HasContact = false;
        HitObjects.Clear();
    }

    void OnCollisionEnter(Collision collision)
    {
        if (collision.contactCount == 0)
            return;
        HitObjects.Add(collision.collider.name);
        if (collision.collider == floor)
            HasContact = true;
    }
}
