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
        const float step = 1f / 24;
        const float headOffset = .27f;
        var previousSimulation = Physics.simulationMode;
        var axis = Quaternion.Euler(78, 0, 21);
        clip.SampleAnimation(model, 12 * step);
        var hand = palm.transform;
        var handleStart = PalmPoint(hand);
        var hammerStart = hand.rotation * axis;
        clip.SampleAnimation(model, 35 * step);
        var hitCenter = PalmPoint(hand) + hand.rotation * axis * (Vector3.up * headOffset);
        clip.SampleAnimation(model, 20 * step);
        var dropCenter = PalmPoint(hand) + hand.rotation * axis * (Vector3.up * headOffset) - Vector3.up * .24f;
        var result = new HammerTrialReport();
        var cases = new[] {
            (Name: "contact-hit-release", Handle: handleStart, Target: hitCenter, Request: true, Release: 48),
            (Name: "missed-grip", Handle: handleStart + Vector3.right * .9f, Target: hitCenter, Request: true, Release: 48),
            (Name: "contact-without-request", Handle: handleStart, Target: hitCenter, Request: false, Release: 48),
            (Name: "held-air-swing", Handle: handleStart, Target: hitCenter + Vector3.right * 1.3f, Request: true, Release: 48),
            (Name: "release-before-hit", Handle: handleStart, Target: hitCenter, Request: true, Release: 20),
            (Name: "unheld-head-contact", Handle: handleStart, Target: dropCenter, Request: true, Release: 20),
        };

        var mats = captures == null ? null : HammerMaterials(skin.sharedMaterials[0].shader);
        Physics.simulationMode = SimulationMode.Script;
        try
        {
            foreach (var trial in cases)
            {
                var row = RunHammerCase(model, skin, animator, clip, palm, cooked, trial.Name, trial.Handle,
                    hammerStart, trial.Target, headOffset, trial.Request, trial.Release, mats, directory,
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
        Vector3 targetStart, float headOffset, bool requestGrip, int releaseAt, Material[] mats,
        string directory, List<Capture> captures)
    {
        const float step = 1f / 24;
        var row = new HammerCase { name = name };
        clip.SampleAnimation(model, 0);
        var hammer = NewHammer(palm, handleStart, hammerStart, headOffset, mats);
        var target = NewHammerTarget(targetStart, mats);
        var deck = new GameObject("Trial floor");
        deck.transform.position = new Vector3(0, -.031f, .30f);
        deck.AddComponent<BoxCollider>().size = new Vector3(3f, .06f, 2.9f);
        if (mats != null)
            HammerPart(deck.transform, PrimitiveType.Cube, "Stone trial surface", Vector3.zero, new Vector3(3f, .06f, 2.9f), mats[3]);
        Physics.IgnoreCollision(hammer.Head, target.Collider);
        Physics.IgnoreCollision(hammer.Handle, target.Collider);
        foreach (var bodyPart in model.GetComponentsInChildren<Collider>())
        {
            Physics.IgnoreCollision(hammer.Head, bodyPart);
            Physics.IgnoreCollision(hammer.Handle, bodyPart);
        }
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

    static HammerInteraction NewHammer(SphereCollider palm, Vector3 position, Quaternion rotation, float headOffset, Material[] mats)
    {
        var root = new GameObject("Gold patterned hammer");
        root.transform.SetPositionAndRotation(position, rotation);
        var body = root.AddComponent<Rigidbody>();
        body.isKinematic = true;
        body.useGravity = false;
        body.mass = .18f;
        var handle = root.AddComponent<CapsuleCollider>();
        handle.radius = .016f;
        handle.height = .105f;
        var strike = new GameObject("Hammer head volume");
        strike.transform.SetParent(root.transform, false);
        strike.transform.localPosition = Vector3.up * headOffset;
        var head = strike.AddComponent<SphereCollider>();
        head.radius = .115f;
        if (mats != null)
        {
            HammerPart(root.transform, PrimitiveType.Cylinder, "Dark shaft", Vector3.up * .081f, new Vector3(.030f, .191f, .030f), mats[1]);
            for (var index = 0; index < 9; index++)
                HammerPart(root.transform, PrimitiveType.Cylinder, "Gold shaft wrap", Vector3.up * (-.08f + index * .034f), new Vector3(.033f, .003f, .033f), mats[0])
                    .transform.localRotation = Quaternion.Euler(0, 0, index % 2 == 0 ? 24 : -24);
            var centerpiece = HammerPart(strike.transform, PrimitiveType.Cylinder, "Gold hammer crown", Vector3.zero, new Vector3(.19f, .105f, .19f), mats[0]);
            centerpiece.transform.localRotation = Quaternion.Euler(0, 0, 90);
            for (var side = -1; side <= 1; side += 2)
            {
                HammerPart(strike.transform, PrimitiveType.Sphere, "Indigo inset", Vector3.right * (.105f * side), new Vector3(.020f, .13f, .13f), mats[1]);
                HammerPart(strike.transform, PrimitiveType.Sphere, "Gold rim center", Vector3.right * (.114f * side), new Vector3(.013f, .06f, .06f), mats[0]);
            }
        }
        return new HammerInteraction(palm, head, handle, body);
    }

    static HammerReceiver NewHammerTarget(Vector3 position, Material[] mats)
    {
        var node = new GameObject("Hammer target volume");
        node.transform.position = position;
        var body = node.AddComponent<Rigidbody>();
        body.useGravity = false;
        body.mass = .45f;
        body.linearDamping = 1.6f;
        var radius = node.AddComponent<SphereCollider>();
        radius.radius = .10f;
        var face = mats == null ? null : HammerPart(node.transform, PrimitiveType.Sphere, "Target stone body",
            Vector3.zero, Vector3.one * .20f, mats[2]).GetComponent<MeshRenderer>();
        return new HammerReceiver(body, radius, face, mats?[4]);
    }

    static GameObject HammerPart(Transform parent, PrimitiveType shape, string name, Vector3 position, Vector3 scale, Material mat)
    {
        var mesh = GameObject.CreatePrimitive(shape);
        mesh.name = name;
        mesh.transform.SetParent(parent, false);
        mesh.transform.localPosition = position;
        mesh.transform.localScale = scale;
        mesh.GetComponent<MeshRenderer>().sharedMaterial = mat;
        Object.DestroyImmediate(mesh.GetComponent<Collider>());
        return mesh;
    }

    static Material[] HammerMaterials(Shader includedShader)
    {
        var colors = new[] { new Color(.79f, .48f, .10f), new Color(.11f, .095f, .20f),
            new Color(.33f, .41f, .54f), new Color(.20f, .24f, .30f), new Color(.94f, .24f, .09f) };
        return colors.Select(color =>
        {
            // 沿用模型已经收入 Player 的 glTF 着色器和默认纹理。
            var material = new Material(includedShader) { color = color };
            material.SetFloat("metallicFactor", .15f);
            material.SetFloat("roughnessFactor", .65f);
            return material;
        }).ToArray();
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
