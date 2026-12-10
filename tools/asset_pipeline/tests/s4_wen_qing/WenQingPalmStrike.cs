using System;
using UnityEngine;

public sealed class WenQingPalmStrike : MonoBehaviour
{
    public const int TargetLayer = 10;
    public Transform hand;
    public Collider target, miss;

    [Serializable]
    public sealed class Evidence
    {
        public int hits, hitFrame = -1, contactFrames, missContacts, targetHp = 100, missHp = 100;
        public float tipTravelM;
        public Vector3 targetPosition, missPosition;
    }

    public Evidence Results { get; private set; }
    readonly Collider[] contacts = new Collider[4];
    Vector3 previousPalm, previousTip;
    bool hasPrevious;

    public void Begin(Vector3 origin)
    {
        Results = new Evidence
        {
            targetPosition = origin + new Vector3(.42f, 1.15f, .58f),
            missPosition = origin + new Vector3(-2.4f, 1.15f, .58f),
        };
        target.transform.position = Results.targetPosition;
        miss.transform.position = Results.missPosition;
        target.GetComponent<Renderer>().SetPropertyBlock(null);
        target.gameObject.SetActive(true);
        miss.gameObject.SetActive(true);
        hasPrevious = false;
    }

    public (Vector3 palm, Vector3 tip) Sample(int frame, float seconds)
    {
        var palm = hand.position;
        var tip = palm + transform.forward * .29f;
        if (hasPrevious)
        {
            Results.tipTravelM += Vector3.Distance(previousTip, tip);
            if (seconds is >= .67f and <= 1.18f)
                Sweep(frame, palm, tip);
        }
        previousPalm = palm;
        previousTip = tip;
        hasPrevious = true;
        return (palm, tip);
    }

    void Sweep(int frame, Vector3 palm, Vector3 tip)
    {
        Physics.SyncTransforms();
        var travel = Mathf.Max(Vector3.Distance(palm, previousPalm), Vector3.Distance(tip, previousTip));
        int steps = Mathf.Max(1, Mathf.CeilToInt(travel / .025f));
        bool near = false, far = false;
        for (int index = 1; index <= steps; index++)
        {
            float t = index / (float)steps;
            int count = Physics.OverlapCapsuleNonAlloc(Vector3.Lerp(previousPalm, palm, t),
                Vector3.Lerp(previousTip, tip, t), .048f, contacts, 1 << TargetLayer, QueryTriggerInteraction.Collide);
            for (int contact = 0; contact < count; contact++)
            {
                near |= contacts[contact] == target;
                far |= contacts[contact] == miss;
            }
        }
        if (far)
        {
            Results.missContacts++;
            Results.missHp = 76;
        }
        if (!near)
            return;
        Results.contactFrames++;
        if (Results.hits != 0)
            return;
        Results.hits = 1;
        Results.hitFrame = frame;
        Results.targetHp -= 24;
        var appearance = new MaterialPropertyBlock();
        appearance.SetColor("_BaseColor", new Color(.62f, .20f, .10f));
        target.GetComponent<Renderer>().SetPropertyBlock(appearance);
    }

    public void End()
    {
        target.gameObject.SetActive(false);
        miss.gameObject.SetActive(false);
    }
}
