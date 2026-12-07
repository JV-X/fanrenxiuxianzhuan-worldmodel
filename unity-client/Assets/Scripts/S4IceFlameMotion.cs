using UnityEngine;

[DisallowMultipleComponent]
public sealed class S4IceFlameMotion : MonoBehaviour
{
    Transform core;
    Transform crown;
    Vector3 coreScale;
    Vector3 crownPosition;
    Quaternion coreRotation;

    public void Bind(Transform flameCore, Transform flameCrown)
    {
        core = flameCore;
        crown = flameCrown;
        coreScale = core.localScale;
        coreRotation = core.localRotation;
        crownPosition = crown.localPosition;
    }

    void LateUpdate()
    {
        if (core && crown)
            Sample(Time.time);
    }

    public void Sample(float seconds)
    {
        var pulse = Mathf.Sin(seconds * 6.8f);
        var flicker = Mathf.Sin(seconds * 13.5f + .4f);
        var lift = .10f * pulse + .035f * flicker;
        core.localScale = Vector3.Scale(coreScale, new Vector3(1f - .4f * lift, 1f + lift, 1f - .4f * lift));
        core.localRotation = coreRotation * Quaternion.Euler(4f * pulse, 8f * flicker, -3.5f * flicker);
        crown.localPosition = crownPosition + new Vector3(.026f * flicker, .65f * lift, .021f * pulse);
    }
}
