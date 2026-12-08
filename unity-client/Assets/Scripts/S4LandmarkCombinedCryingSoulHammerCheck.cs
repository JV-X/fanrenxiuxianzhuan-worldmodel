using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable] sealed class CryingSoulHammerAudit
    {
        public bool pass;
        public string encounterGround;
        public Vector3 actorPosition;
        public CryingSoulHammerCase hit, earlyRelease;
    }

    [Serializable] sealed class CryingSoulHammerCase
    {
        public bool pass, started, releaseRequested, heldAtEnd, hammerDynamic;
        public int steps, hitCount, contacts, healthBefore, healthAfter;
        public float restContact, gripTime, gripDepth, hitTime, releaseTime, followError;
        public float heldTravel, postReleaseGap, targetTravel, targetSpeed, landingClearance;
        public float minTargetActorDistance, minHammerHeadActorDistance;
        public string landingGround;
        public Vector3 targetStart;
        public List<string> screenshots = new();
    }

    IEnumerable<YieldInstruction> CheckCryingSoulHammer(CryingSoulAudit soul, string output)
    {
        var result = new CryingSoulHammerAudit { actorPosition = actor.transform.position, encounterGround = soul.encounterGround };
        soul.hammer = result;
        result.hit = new CryingSoulHammerCase();
        result.earlyRelease = new CryingSoulHammerCase();
        var prior = Physics.simulationMode;
        Physics.simulationMode = SimulationMode.Script;
        try
        {
            foreach (var sample in CheckCryingSoulHammerCase(result.hit, output, false))
                yield return sample;
            foreach (var sample in CheckCryingSoulHammerCase(result.earlyRelease, output, true))
                yield return sample;
            result.pass = result.hit.pass && result.earlyRelease.pass && soul.reachedAfterTransport
                && Vector3.Distance(result.hit.targetStart, result.earlyRelease.targetStart) < .001f
                && Vector3.Distance(actor.transform.position, result.actorPosition) < .001f;
        }
        finally { Physics.simulationMode = prior; }
    }

    IEnumerable<YieldInstruction> CheckCryingSoulHammerCase(CryingSoulHammerCase row, string output, bool earlyRelease)
    {
        row.started = TryCryingSoul();
        var hammer = cryingSoul.hammer;
        if (!row.started || hammer == null)
            yield break;
        var target = cryingSoul.hammerTarget;
        var level = cryingSoul.levels[0];
        var baked = new Mesh();
        var oldFieldOfView = cameraView.fieldOfView;
        try
        {
            row.healthBefore = target.Health;
            row.restContact = hammer.ContactDepth;
            row.targetStart = target.Body.position;
            row.minTargetActorDistance = Flat(row.targetStart - actor.transform.position).magnitude;
            row.minHammerHeadActorDistance = float.MaxValue;
            var focus = (cryingSoul.transform.position + row.targetStart) / 2f + Vector3.up * .34f;
            cameraView.fieldOfView = 49f;
            Show(focus + new Vector3(.94f, 1.05f, 1.46f), focus);

            const float step = 1f / 24f;
            Vector3? initialGrip = null;
            var localGrip = Vector3.zero;
            for (var frame = 1; frame <= 60; frame++)
            {
                cryingSoul.Advance(step);
                if (earlyRelease && frame == 20)
                    row.releaseRequested = cryingSoul.ReleaseHammer();
                Physics.Simulate(step);
                if (hammer.Held)
                {
                    if (!initialGrip.HasValue)
                    {
                        initialGrip = hammer.GripPoint;
                        localGrip = level.hand.InverseTransformPoint(hammer.GripPoint);
                    }
                    row.followError = Mathf.Max(row.followError, Vector3.Distance(hammer.GripPoint, level.hand.TransformPoint(localGrip)));
                    row.heldTravel = Mathf.Max(row.heldTravel, Vector3.Distance(initialGrip.Value, hammer.GripPoint));
                }
                if (cryingSoul.ReleasedAt > 0)
                    row.postReleaseGap = Mathf.Max(row.postReleaseGap, Vector3.Distance(hammer.GripPoint, level.hand.TransformPoint(localGrip)));
                row.targetTravel = Mathf.Max(row.targetTravel, Vector3.Distance(row.targetStart, target.Body.position));
                row.targetSpeed = Mathf.Max(row.targetSpeed, target.Body.linearVelocity.magnitude);
                row.minTargetActorDistance = Mathf.Min(row.minTargetActorDistance,
                    Flat(target.Body.position - actor.transform.position).magnitude);
                row.minHammerHeadActorDistance = Mathf.Min(row.minHammerHeadActorDistance,
                    Flat(hammer.HeadPoint - actor.transform.position).magnitude);
                row.steps++;
                if ((!earlyRelease && frame is (12 or 37)) || (earlyRelease && frame == 35))
                {
                    yield return null;
                    yield return new WaitForEndOfFrame();
                    var label = earlyRelease ? "early-release" : frame == 12 ? "grip" : "struck";
                    var file = "crying-soul-combined-hammer-" + label;
                    SaveScreenshot(output, file);
                    row.screenshots.Add(file + ".png");
                }
            }
            level.skin.BakeMesh(baked);
            if (Ground(level.hips.position, out var ground))
            {
                row.landingGround = ground.collider.name;
                row.landingClearance = baked.vertices.Min(point => level.skin.transform.TransformPoint(point).y) - ground.point.y;
            }
            row.hitCount = cryingSoul.HitCount;
            row.gripTime = cryingSoul.GripTime;
            row.gripDepth = cryingSoul.GripDepth;
            row.hitTime = cryingSoul.HitTime;
            row.releaseTime = cryingSoul.ReleasedAt;
            row.contacts = cryingSoul.HeadContactSamples;
            row.healthAfter = target.Health;
            row.heldAtEnd = hammer.Held;
            row.hammerDynamic = !hammer.Body.isKinematic && hammer.Body.useGravity && !hammer.Body.transform.parent;
            var completed = row.steps == 60 && !cryingSoul.Playing && row.restContact == 0
                && row.gripTime is > .30f and < .67f && row.gripDepth > 0 && row.followError < .002f
                && !row.heldAtEnd && row.hammerDynamic && row.postReleaseGap > .07f
                && row.landingGround == "Solid_ArrivalLookout" && Mathf.Abs(row.landingClearance) < .006f;
            if (hanLiDisplay)
                completed &= row.minTargetActorDistance > .66f && row.minHammerHeadActorDistance > .65f;
            row.pass = completed && (earlyRelease
                ? row.releaseRequested && row.releaseTime is > .76f and < .91f && row.hitCount == 0
                    && row.healthAfter == row.healthBefore && row.targetTravel < .001f && row.heldTravel > .10f
                : row.releaseTime is > 1.95f and < 2.05f && row.hitCount == 1 && row.hitTime < row.releaseTime
                    && row.healthBefore - row.healthAfter == S4LandmarkCryingSoulHammer.Damage && row.contacts > 0
                    && row.heldTravel > .70f && row.targetTravel > .15f && row.targetSpeed > .25f);
        }
        finally
        {
            cryingSoul.ResetPose();
            cameraView.fieldOfView = oldFieldOfView;
            Destroy(baked);
        }
    }
}
