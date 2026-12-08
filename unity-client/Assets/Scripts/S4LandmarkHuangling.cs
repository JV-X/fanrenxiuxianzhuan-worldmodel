using System;
using System.Collections.Generic;
using UnityEngine;

public sealed class S4LandmarkHuangling : MonoBehaviour
{
    public S4HuanglingDing ding;
    public Transform effectAnchor;
    public Material material;
    public string sha256;
    public int triangles;
    public Vector3 approach, shotEye, shotTarget;
    public float interactionRadius, verticalTolerance, shotFov;

    [Serializable]
    public sealed class Audit
    {
        public string sha256;
        public int triangles, supportedSteps, jadePixels, goldPixels, goldParticles, activeChangedPixels, resetChangedPixels;
        public bool farRejected, highRejected, discAreaRejected, nearTrigger, repeatRejected, wardUnchanged, shotClear;
        public bool reset, replay, pass;
        public float liftM, scaleRatio, positionResetM, scaleResetM, effectAnchorErrorM;
        public string[] screenshots;
    }

    void Awake() => ding.Bind(material);

    internal bool InReach(Vector3 feet)
    {
        var local = transform.parent.InverseTransformPoint(feet);
        var offset = local - transform.localPosition;
        return offset.x * offset.x + offset.z * offset.z <= interactionRadius * interactionRadius
            && Mathf.Abs(local.y - approach.y) <= verticalTolerance;
    }

    internal bool TryPlay(Vector3 feet)
    {
        if (!InReach(feet) || ding.IsPlaying)
            return false;
        ding.Play();
        return ding.IsPlaying;
    }

    internal void ResetEffect() => ding.StopEffect();

    internal IEnumerable<YieldInstruction> Measure(Audit result, Camera camera, CharacterController actor,
        LayerMask blockingLayers, S4LandmarkHuanglong defense, string output)
    {
        result.sha256 = sha256;
        result.triangles = triangles;
        var actorStart = actor.transform.position;
        var actorEnabled = actor.enabled;
        var cameraStart = camera.transform.position;
        var cameraRotation = camera.transform.rotation;
        var cameraFov = camera.fieldOfView;
        var site = transform.parent;
        var position = ding.transform.localPosition;
        var scale = ding.transform.localScale;
        var effect = effectAnchor.Find("HuanglingField");
        var field = effect.gameObject;
        var wardClosed = defense.shield.enabled;
        var discLight = defense.discLight.intensity;
        bool WardUnchanged() => defense.shield.enabled == wardClosed && defense.WardInSync &&
            Mathf.Approximately(defense.discLight.intensity, discLight);

        try
        {
            ResetEffect();
            var start = new Vector3(0, approach.y + .06f, approach.z);
            actor.enabled = false;
            actor.transform.position = site.TransformPoint(start);
            actor.enabled = true;
            Physics.SyncTransforms();
            result.farRejected = !TryPlay(actor.transform.position) && !ding.IsPlaying;
            result.highRejected = !TryPlay(site.TransformPoint(approach + Vector3.up * 2f)) && !ding.IsPlaying;
            result.discAreaRejected = !TryPlay(defense.discFocus.position) && !ding.IsPlaying;
            var direction = site.TransformDirection(Vector3.right * Mathf.Sign(approach.x));
            for (var i = 0; i < 12 && !InReach(actor.transform.position); i++)
            {
                actor.Move(direction * .10f + Vector3.down * .065f);
                if (Physics.Raycast(actor.transform.position + Vector3.up * .52f, Vector3.down,
                    out var hit, 1.12f, blockingLayers, QueryTriggerInteraction.Ignore)
                    && hit.collider.name == "Solid_HuanglongCourt")
                    result.supportedSteps++;
            }

            var eye = site.TransformPoint(shotEye);
            var target = site.TransformPoint(shotTarget);
            result.shotClear = !Physics.CheckSphere(eye, S4LandmarkCamera.Radius, blockingLayers, QueryTriggerInteraction.Ignore)
                && !Physics.Linecast(eye, target, blockingLayers, QueryTriggerInteraction.Ignore);
            camera.transform.SetPositionAndRotation(eye, Quaternion.LookRotation(target - eye, Vector3.up));
            camera.fieldOfView = shotFov;
            result.screenshots = new[] { "huangling-idle.png", "huangling-active.png", "huangling-reset.png" };
            var idle = S4LandmarkTour.CaptureFrame(camera, output, result.screenshots[0], Screen.width, Screen.height);

            result.nearTrigger = TryPlay(actor.transform.position);
            if (!result.nearTrigger)
                yield break;
            result.repeatRejected = !TryPlay(actor.transform.position);
            ding.Advance(1.10f);
            result.liftM = ding.transform.localPosition.y - position.y;
            result.scaleRatio = ding.transform.localScale.y / scale.y;
            result.effectAnchorErrorM = Vector3.Distance(effect.position, effectAnchor.position);
            result.goldParticles = effect.GetComponent<ParticleSystem>().particleCount;
            var active = S4LandmarkTour.CaptureFrame(camera, output, result.screenshots[1], Screen.width, Screen.height);
            var layers = field.GetComponentsInChildren<Renderer>();
            foreach (var item in layers)
                item.enabled = false;
            var withoutLight = S4LandmarkTour.CaptureFrame(camera, null, null, Screen.width, Screen.height);
            foreach (var item in layers)
                item.enabled = true;
            ReadLight(active, withoutLight, result);
            result.activeChangedPixels = S4LandmarkTour.PixelDifference(idle, active);
            result.wardUnchanged = WardUnchanged() && !defense.ToggleNearby() && WardUnchanged();

            var finish = Time.realtimeSinceStartupAsDouble + 5.5;
            while (ding.IsPlaying && Time.realtimeSinceStartupAsDouble < finish)
                yield return null;
            result.positionResetM = Vector3.Distance(ding.transform.localPosition, position);
            result.scaleResetM = Vector3.Distance(ding.transform.localScale, scale);
            result.reset = !ding.IsPlaying && !field.activeSelf && result.positionResetM < .0001f && result.scaleResetM < .0001f;
            var reset = S4LandmarkTour.CaptureFrame(camera, output, result.screenshots[2], Screen.width, Screen.height);
            result.resetChangedPixels = S4LandmarkTour.PixelDifference(idle, reset);
            result.replay = TryPlay(actor.transform.position) && ding.IsPlaying;
            ResetEffect();
            result.replay &= !ding.IsPlaying && !field.activeSelf &&
                Vector3.Distance(ding.transform.localPosition, position) < .0001f;
            result.wardUnchanged &= WardUnchanged();
            result.pass = result.farRejected && result.highRejected && result.discAreaRejected && result.nearTrigger
                && result.repeatRejected && result.wardUnchanged && result.supportedSteps >= 6 && result.shotClear
                && Mathf.Abs(result.liftM - .18f * scale.y) < .0001f && Mathf.Abs(result.scaleRatio - 1.62f) < .0001f
                && result.effectAnchorErrorM < .0001f && result.goldParticles == 152 && result.activeChangedPixels > 700
                && result.jadePixels > 200 && result.goldPixels > 25 && result.reset && result.replay;
        }
        finally
        {
            ResetEffect();
            actor.enabled = false;
            actor.transform.position = actorStart;
            actor.enabled = actorEnabled;
            Physics.SyncTransforms();
            camera.transform.SetPositionAndRotation(cameraStart, cameraRotation);
            camera.fieldOfView = cameraFov;
        }
    }

    static void ReadLight(Color32[] lit, Color32[] plain, Audit audit)
    {
        for (var index = 0; index < lit.Length; index++)
        {
            var a = lit[index];
            var b = plain[index];
            if (a.g > b.g + 14 && a.b > b.b + 9 && a.g > a.r + 19)
                audit.jadePixels++;
            if (a.r > b.r + 19 && a.g > b.g + 9 && a.r > a.b + 26 && a.g > a.b + 12)
                audit.goldPixels++;
        }
    }
}
