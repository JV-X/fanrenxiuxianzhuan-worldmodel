using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;
using Object = UnityEngine.Object;

public sealed partial class CryingSoulCheck
{
    [Serializable] sealed class HammerTrialReport
    {
        public bool pass;
        public string gripBone = "Hand.R";
        public List<HammerCase> cases = new();
    }

    [Serializable] sealed class HammerCase
    {
        public string name, hitObject;
        public int steps, gripContactFrame, grabFrame, releaseFrame, hitFrame, hitCount, heldSamples;
        public int handleContactFrames, headContactFrames, freeContactFrames, healthBefore = 100, healthAfter;
        public bool pass, heldAtEnd, dynamicAtEnd, parentCleared;
        public float initialOverlapM, gripDepthM, gripCenterGapM, followDriftM, followAngleDriftDeg;
        public float heldTravelM, maxPostReleaseGapM, freeDropM, receiverTravelM, receiverSpeedMS;
        public Vector3 hitPoint;
    }

    static HammerTrialReport PlayHammerTrial(GameObject model, SkinnedMeshRenderer skin, Animator animator,
        AnimationClip clip, SphereCollider palm, Mesh cooked, string directory, List<Capture> captures)
    {
        var previousSimulation = Physics.simulationMode;
        var (handleStart, hammerStart, hitCenter, dropCenter) =
            S4LandmarkCryingSoulHammer.Calibrate(model, clip, palm.transform, ExpectedPalmOffset);
        var result = new HammerTrialReport();
        var cases = new[] {
            (Name: "contact-hit-release", Handle: handleStart, Target: hitCenter, Request: true, Release: 48),
            (Name: "missed-grip", Handle: handleStart + Vector3.right * .9f, Target: hitCenter, Request: true, Release: 48),
            (Name: "contact-without-request", Handle: handleStart, Target: hitCenter, Request: false, Release: 48),
            (Name: "held-air-swing", Handle: handleStart, Target: hitCenter + Vector3.right * 1.3f, Request: true, Release: 48),
            (Name: "release-before-hit", Handle: handleStart, Target: hitCenter, Request: true, Release: 20),
            (Name: "unheld-head-contact", Handle: handleStart, Target: dropCenter, Request: true, Release: 20),
        };

        var mats = captures == null ? null : S4LandmarkCryingSoulHammer.CreateMaterials(skin.sharedMaterials[0].shader);
        Physics.simulationMode = SimulationMode.Script;
        try
        {
            foreach (var trial in cases)
            {
                var row = RunHammerCase(model, skin, animator, clip, palm, cooked, trial.Name, trial.Handle,
                    hammerStart, trial.Target, trial.Request, trial.Release, mats, directory,
                    trial.Name == "contact-hit-release" || trial.Name == "release-before-hit" ? captures : null);
                result.cases.Add(row);
                var held = row.grabFrame is >= 1 and <= 16 && row.grabFrame == row.gripContactFrame
                    && row.gripDepthM > 0 && row.initialOverlapM == 0
                    && row.heldSamples >= 4 && row.gripCenterGapM < .052f && row.followDriftM < .001f
                    && row.followAngleDriftDeg < .15f && row.heldTravelM > .09f;
                var released = row.releaseFrame == trial.Release && !row.heldAtEnd && row.dynamicAtEnd
                    && row.parentCleared && row.maxPostReleaseGapM > .055f;
                var dropped = released && row.freeDropM > .10f;
                var noDamage = row.hitCount == 0 && row.healthAfter == row.healthBefore;
                row.pass = row.steps == 60 && (trial.Name switch
                {
                    "contact-hit-release" => held && released && row.hitCount == 1 && row.hitFrame > row.grabFrame
                        && row.hitFrame < row.releaseFrame && row.healthAfter == 76 && row.headContactFrames > 0
                        && row.receiverTravelM > .03f && row.receiverSpeedMS > .2f && row.hitObject == "Hammer target volume",
                    "missed-grip" => noDamage && row.initialOverlapM == 0 && row.grabFrame == 0 && row.handleContactFrames == 0,
                    "contact-without-request" => noDamage && row.handleContactFrames > 0 && row.grabFrame == 0,
                    "held-air-swing" => held && released && noDamage && row.headContactFrames == 0,
                    "release-before-hit" => held && dropped && noDamage,
                    _ => held && dropped && noDamage && row.freeContactFrames > 0,
                });
            }
        }
        finally
        {
            Physics.simulationMode = previousSimulation;
            if (mats != null)
                foreach (var mat in mats)
                    Object.DestroyImmediate(mat);
        }
        result.pass = result.cases.All(row => row.pass);
        if (!result.pass)
            Debug.LogWarning(string.Join("\n", result.cases.Where(row => !row.pass).Select(row => JsonUtility.ToJson(row))));
        return result;
    }

    static HammerCase RunHammerCase(GameObject model, SkinnedMeshRenderer skin, Animator animator,
        AnimationClip clip, SphereCollider palm, Mesh cooked, string name, Vector3 handleStart, Quaternion hammerStart,
        Vector3 targetStart, bool requestGrip, int releaseAt, Material[] mats,
        string directory, List<Capture> captures)
    {
        const float step = 1f / 24;
        var row = new HammerCase { name = name };
        clip.SampleAnimation(model, 0);
        var hammer = S4LandmarkCryingSoulHammer.Create(palm, handleStart, hammerStart, mats);
        var target = S4LandmarkCryingSoulHammer.CreateTarget(targetStart, mats);
        var deck = new GameObject("Trial floor");
        deck.transform.position = new Vector3(0, -.031f, .30f);
        deck.AddComponent<BoxCollider>().size = new Vector3(3f, .06f, 2.9f);
        if (mats != null)
            S4LandmarkCryingSoulHammer.Part(deck.transform, PrimitiveType.Cube, "Stone trial surface", Vector3.zero, new Vector3(3f, .06f, 2.9f), mats[3]);
        hammer.IgnorePhysicalContacts(target.Collider);
        foreach (var bodyPart in model.GetComponentsInChildren<Collider>())
            hammer.IgnorePhysicalContacts(bodyPart);
        var graph = PlayableGraph.Create(name);
        var hand = palm.transform;
        try
        {
            graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
            var port = AnimationPlayableOutput.Create(graph, "Hammer action", animator);
            port.SetSourcePlayable(AnimationClipPlayable.Create(graph, clip));
            graph.Play();
            graph.Evaluate(0);
            Physics.SyncTransforms();
            row.initialOverlapM = hammer.ContactDepth;
            var gripLocal = Vector3.zero;
            var gripRotation = Quaternion.identity;
            var grabbed = Vector3.zero;
            var released = Vector3.zero;
            var previousHead = hammer.HeadPoint;
            var targetPosition = target.Body.position;
            if (captures != null && name == "contact-hit-release")
                CaptureHammer(captures, skin, cooked, directory, "approach", targetPosition);
            for (var frame = 1; frame <= 60; frame++)
            {
                graph.Evaluate(frame == 60 ? step - .0001f : step);
                Physics.SyncTransforms();
                var depth = hammer.ContactDepth;
                if (depth > 0)
                {
                    row.handleContactFrames++;
                    if (row.gripContactFrame == 0) row.gripContactFrame = frame;
                }
                if (row.grabFrame == 0 && hammer.TryGrip(requestGrip && frame <= 16))
                {
                    row.grabFrame = frame;
                    row.gripDepthM = depth;
                    grabbed = hammer.GripPoint;
                    gripLocal = hand.InverseTransformPoint(grabbed);
                    gripRotation = Quaternion.Inverse(hand.rotation) * hammer.Body.rotation;
                    row.gripCenterGapM = Vector3.Distance(grabbed, PalmPoint(hand));
                    if (captures != null && name == "contact-hit-release")
                        CaptureHammer(captures, skin, cooked, directory, "grip", targetPosition);
                }
                if (hammer.Held && frame == releaseAt)
                {
                    row.releaseFrame = frame;
                    hammer.Release();
                    row.parentCleared = hammer.Body.transform.parent == null;
                    released = hammer.GripPoint;
                }
                if (hammer.Held)
                {
                    row.heldSamples++;
                    row.heldTravelM = Mathf.Max(row.heldTravelM, Vector3.Distance(hammer.GripPoint, grabbed));
                    row.followDriftM = Mathf.Max(row.followDriftM, Vector3.Distance(hammer.GripPoint, hand.TransformPoint(gripLocal)));
                    row.followAngleDriftDeg = Mathf.Max(row.followAngleDriftDeg,
                        Quaternion.Angle(hammer.Body.transform.rotation, hand.rotation * gripRotation));
                }
                Physics.Simulate(step);
                if (hammer.TryHit(target, previousHead, frame is >= 25 and <= 52, step, out var contact))
                {
                    row.hitCount++;
                    row.hitFrame = frame;
                    row.hitPoint = target.ImpulsePoint;
                    row.hitObject = target.Collider.name;
                    if (captures != null)
                        CaptureHammer(captures, skin, cooked, directory, "hit", targetPosition);
                }
                if (contact)
                {
                    row.headContactFrames++;
                    if (!hammer.Held && row.releaseFrame > 0) row.freeContactFrames++;
                }
                if (row.releaseFrame > 0)
                {
                    row.maxPostReleaseGapM = Mathf.Max(row.maxPostReleaseGapM,
                        Vector3.Distance(hammer.GripPoint, hand.TransformPoint(gripLocal)));
                    row.freeDropM = Mathf.Max(row.freeDropM, released.y - hammer.GripPoint.y);
                }
                row.receiverTravelM = Mathf.Max(row.receiverTravelM, Vector3.Distance(targetPosition, target.Body.position));
                row.receiverSpeedMS = Mathf.Max(row.receiverSpeedMS, target.Body.linearVelocity.magnitude);
                previousHead = hammer.HeadPoint;
                row.steps++;
                if (captures != null && frame == (name == "release-before-hit" ? 34 : 45))
                    CaptureHammer(captures, skin, cooked, directory, name == "release-before-hit" ? "released" : "response", targetPosition);
            }
            row.healthAfter = target.Health;
            row.heldAtEnd = hammer.Held;
            row.dynamicAtEnd = !hammer.Body.isKinematic && hammer.Body.useGravity;
            return row;
        }
        finally
        {
            graph.Destroy();
            Object.DestroyImmediate(hammer.Body.gameObject);
            Object.DestroyImmediate(target.Body.gameObject);
            Object.DestroyImmediate(deck);
        }
    }

    static Vector3 PalmPoint(Transform hand) => hand.TransformPoint(ExpectedPalmOffset);

    static void CaptureHammer(List<Capture> captures, SkinnedMeshRenderer skin, Mesh cooked, string directory,
        string phase, Vector3 target)
    {
        var focus = new Vector3(target.x * .4f, .44f, target.z * .47f);
        skin.BakeMesh(cooked);
        captures.Add(Photograph(skin, cooked, directory, $"hammer-{phase}-metal.png", focus + new Vector3(-1.67f, .59f, 1.8f),
            false, out _, lookTarget: focus, zoom: .78f, requirePalette: false));
    }
}
