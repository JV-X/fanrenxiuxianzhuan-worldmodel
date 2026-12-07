using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;

public sealed class S4OuterSeaTransportPlayCheck : MonoBehaviour
{
    [Serializable]
    class Report
    {
        public string status;
        public string inputSha256;
        public string graphics;
        public float approachMeters;
        public float approachRiseMeters;
        public float approachMaxVerticalStep;
        public float groundHeightErrorMeters;
        public float landingDriftMeters;
        public float exitMeters;
        public float exitDistanceToMarkerMeters;
        public Vector3 landingPoint;
        public bool groundedAfterArrival;
        public bool nearMainDais;
        public bool earlyActivationRejected;
        public bool unsafeArrivalRejected;
        public bool naturalEffectReset;
        public bool beamColumnPresent;
        public float minRingRotationDegrees;
        public int energizedLods;
        public int transportCount;
        public int recoveries;
        public string[] failures;
    }

    const float Dt = 1f / 60f;
    string output;
    S4OuterSeaTransportRoute route;
    readonly List<string> errors = new();

    void Awake()
    {
        var args = Environment.GetCommandLineArgs();
        int index = Array.IndexOf(args, "-s4TransportEvidence");
        if (index < 0)
            return;
        output = args[index + 1];
        route = GetComponent<S4OuterSeaTransportRoute>();
        route.ExternalControls = true;
    }

    IEnumerator Start()
    {
        if (output == null)
            yield break;
        Time.captureFramerate = 60;
        Directory.CreateDirectory(output);
        var receipt = new Report
        {
            inputSha256 = route.inputsFingerprint.text.Trim(),
            graphics = SystemInfo.graphicsDeviceType.ToString(),
        };
        var actor = route.actor;
        var start = actor.transform.position;
        var rings = route.daisEffects.SelectMany(effect => effect.GetComponentsInChildren<Transform>()
            .Where(part => part.name.EndsWith("RingPivot", StringComparison.Ordinal))).ToArray();
        var rest = rings.Select(ring => ring.localRotation).ToArray();
        route.Advance(Vector2.zero, 0f, true, Dt);
        receipt.earlyActivationRejected = !route.InTransit && !route.HasArrived;
        Check(receipt.earlyActivationRejected, "入口处应拒绝启动阵台");

        for (int k = 0; k < 27; k++)
        {
            route.Advance(Vector2.up, 0f, false, Dt);
            yield return null;
        }
        yield return Capture("01-hall-walk");
        for (int k = 0; k < 260 && !route.CanActivate; k++)
        {
            float above = actor.transform.position.y;
            route.Advance(Vector2.up, 0f, false, Dt);
            receipt.approachMaxVerticalStep = Mathf.Max(receipt.approachMaxVerticalStep,
                Mathf.Abs(actor.transform.position.y - above));
            yield return null;
        }
        yield return Capture("02-dais-standby");
        var staged = actor.transform.position;
        receipt.approachMeters = Vector3.ProjectOnPlane(staged - start, Vector3.up).magnitude;
        receipt.approachRiseMeters = staged.y - start.y;
        receipt.nearMainDais = route.CanActivate && actor.isGrounded;
        Check(receipt.nearMainDais && receipt.approachMeters > 9.5f && receipt.approachRiseMeters > 1.43f,
            "角色须从门口步行跨过两段台阶抵达主阵台");
        Check(receipt.approachMaxVerticalStep < .32f, "沿途有超出台阶容许高度的竖直跳变");

        var blocker = new GameObject("Test obstacle at arrival point");
        blocker.layer = 8;
        blocker.transform.position = route.arrivalLanding.position + Vector3.up * .50f;
        blocker.AddComponent<BoxCollider>().size = new Vector3(.83f, .68f, .90f);
        Physics.SyncTransforms();
        route.Advance(Vector2.zero, 0f, true, Dt);
        receipt.unsafeArrivalRejected = !route.InTransit && !route.HasArrived;
        Check(receipt.unsafeArrivalRejected, "落点有实体障碍时应留在出发阵台");
        Destroy(blocker);
        yield return null;
        Physics.SyncTransforms();
        route.Advance(Vector2.zero, 0f, true, Dt);
        Check(route.InTransit, "角色站稳后应能启动传送");
        for (int k = 0; k < 155 && route.InTransit; k++)
        {
            route.Advance(Vector2.zero, 0f, true, Dt);
            if (k == 29)
            {
                receipt.energizedLods = route.daisEffects.Count(effect => effect.IsActive);
                receipt.minRingRotationDegrees = rings.Select((ring, index) => Quaternion.Angle(rest[index], ring.localRotation)).Min();
                Check(receipt.energizedLods == 3 && receipt.minRingRotationDegrees > 10f,
                    "三档悬环应同步启阵并旋转");
                receipt.beamColumnPresent = route.lightColumn.enabled;
                Check(receipt.beamColumnPresent && !route.HasArrived, "角色应在蓝光亮起以后迁移");
                yield return Capture("03-dais-energized");
            }
            yield return null;
        }
        for (int k = 0; k < 18; k++)
        {
            route.Advance(Vector2.zero, 0f, true, Dt);
            yield return null;
        }
        receipt.groundedAfterArrival = actor.isGrounded;
        receipt.landingPoint = actor.transform.position;
        receipt.landingDriftMeters = Vector3.ProjectOnPlane(actor.transform.position - route.LastLanding, Vector3.up).magnitude;
        receipt.groundHeightErrorMeters = Physics.Raycast(actor.transform.position + Vector3.up * .35f,
            Vector3.down, out var hit, 1f, route.solidLayers, QueryTriggerInteraction.Ignore)
            ? Mathf.Abs(hit.point.y - actor.transform.position.y) : -1f;
        receipt.naturalEffectReset = !route.lightColumn.enabled && route.daisEffects.All(effect => !effect.IsActive)
            && rings.Select((ring, index) => Quaternion.Angle(rest[index], ring.localRotation)).Max() < .05f;
        Check(route.HasArrived && route.TransferCount == 1 && receipt.groundedAfterArrival
            && receipt.landingDriftMeters < .01f && receipt.groundHeightErrorMeters >= 0f && receipt.groundHeightErrorMeters < .10f,
            "闪光切换后角色应只迁移一次，且站稳于指定石台");
        Check(receipt.naturalEffectReset, "传送结束应恢复三档悬环和光效");
        yield return Capture("04-arrival-landing");

        for (int k = 0; k < 190 && Vector3.Distance(actor.transform.position, route.arrivalExit.position) > .32f; k++)
        {
            route.Advance(Vector2.up, 0f, true, Dt);
            yield return null;
        }
        receipt.exitMeters = Vector3.ProjectOnPlane(actor.transform.position - receipt.landingPoint, Vector3.up).magnitude;
        receipt.exitDistanceToMarkerMeters = Vector3.Distance(actor.transform.position, route.arrivalExit.position);
        receipt.transportCount = route.TransferCount;
        receipt.recoveries = route.Recoveries;
        Check(receipt.exitMeters > 7f && receipt.exitDistanceToMarkerMeters < .5f && actor.isGrounded,
            "落脚后应能继续沿走道走到观景处");
        Check(receipt.transportCount == 1 && receipt.recoveries == 0, "按住交互时不应重复传送或触发跌落重置");
        yield return Capture("05-arrival-exit");
        receipt.failures = errors.ToArray();
        receipt.status = errors.Count == 0 ? "PASS" : "FAIL";
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(receipt, true) + "\n");
        Application.Quit(errors.Count == 0 ? 0 : 1);
    }

    void Check(bool passed, string problem)
    {
        if (!passed)
            errors.Add(problem);
    }

    IEnumerator Capture(string label)
    {
        yield return new WaitForEndOfFrame();
        var image = ScreenCapture.CaptureScreenshotAsTexture();
        File.WriteAllBytes(Path.Combine(output, label + ".png"), image.EncodeToPNG());
        Destroy(image);
    }
}
