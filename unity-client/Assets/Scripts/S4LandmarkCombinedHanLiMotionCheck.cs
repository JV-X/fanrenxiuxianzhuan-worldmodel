using System;
using System.Collections.Generic;
using System.Linq;
using UnityEngine;

public sealed partial class S4LandmarkCombined
{
    [Serializable] sealed class HanLiMotionAudit
    {
        public bool pass, humanoid, rootMotionDisabled;
        public int mappedBones;
        public string leftToe, rightToe;
        public S4LandmarkHanLiDisplay.MotionSource[] clips;
        public List<HanLiMotionPhase> phases = new();
    }

    [Serializable] sealed class HanLiMotionPhase
    {
        public string name, settledState, screenshot;
        public bool pass;
        public int steps, stateSamples, supportedSamples, changedVertices, visiblePixels, plantedSamples;
        public float traveledMeters, meanSpeed, stateTime, leftToeTravel, rightToeTravel;
        public float kneeAngle, armAngle, meshTravel, lowestVertexAboveGround;
        public float maxPlantAnchorDrift;
    }

    IEnumerable<YieldInstruction> CheckHanLiMotion(Report report, string output, Tile market)
    {
        var animator = hanLiDisplay.motionAnimator;
        var row = new HanLiMotionAudit
        {
            humanoid = animator.isHuman && animator.avatar.isValid,
            rootMotionDisabled = !animator.applyRootMotion, clips = hanLiDisplay.motionSources,
        };
        report.hanLiMotion = row;
        if (!row.humanoid)
            yield break;
        for (var index = 0; index < (int)HumanBodyBones.LastBone; index++)
            if (animator.GetBoneTransform((HumanBodyBones)index))
                row.mappedBones++;

        var leftToe = animator.GetBoneTransform(HumanBodyBones.LeftToes);
        var rightToe = animator.GetBoneTransform(HumanBodyBones.RightToes);
        var knee = animator.GetBoneTransform(HumanBodyBones.RightLowerLeg);
        var arm = animator.GetBoneTransform(HumanBodyBones.LeftUpperArm);
        if (!leftToe || !rightToe || !knee || !arm)
            yield break;
        row.leftToe = leftToe.name;
        row.rightToe = rightToe.name;

        Place(market.junction + Vector3.right * 2f);
        look = Vector3.right;
        Follow(look);
        var skin = hanLiDisplay.skin;
        var actorSpace = hanLiDisplay.transform;
        var baked = new Mesh();
        const float dt = 1f / 24f;
        try
        {
            foreach (var phase in new[] { (name: "idle", state: "idle", speed: 0f),
                         (name: "walk", state: "walk", speed: S4LandmarkHanLiDisplay.WalkMetersPerSecond),
                         (name: "run", state: "run", speed: S4LandmarkHanLiDisplay.RunMetersPerSecond),
                         (name: "stopped", state: "idle", speed: 0f) })
            {
                var sample = new HanLiMotionPhase { name = phase.name, lowestVertexAboveGround = float.MaxValue };
                row.phases.Add(sample);
                var leftStart = Vector3.zero;
                var rightStart = Vector3.zero;
                var kneeStart = Quaternion.identity;
                var armStart = Quaternion.identity;
                Vector3[] rest = null;
                for (var step = 1; step <= 32; step++)
                {
                    var at = actor.transform.position;
                    MoveActor(look * phase.speed * dt + Vector3.down * .12f, dt);
                    sample.traveledMeters += Flat(actor.transform.position - at).magnitude;
                    sample.steps++;
                    if (hanLiDisplay.PlantedFeet > 0)
                    {
                        sample.plantedSamples++;
                        sample.maxPlantAnchorDrift = Mathf.Max(sample.maxPlantAnchorDrift, hanLiDisplay.PlantAnchorDrift);
                    }
                    if (Ground(actor.transform.position, out var ground))
                    {
                        sample.supportedSamples++;
                        if (step >= 6 && step % 2 == 0)
                        {
                            var left = actorSpace.InverseTransformPoint(leftToe.position);
                            var right = actorSpace.InverseTransformPoint(rightToe.position);
                            if (hanLiDisplay.CurrentMotion == phase.state)
                                sample.stateSamples++;
                            if (step % 2 == 0)
                            {
                                skin.BakeMesh(baked);
                                var vertices = baked.vertices;
                                var toActor = actorSpace.worldToLocalMatrix * skin.transform.localToWorldMatrix;
                                var inverse = Quaternion.Inverse(actorSpace.rotation);
                                if (rest == null)
                                {
                                    leftStart = left;
                                    rightStart = right;
                                    kneeStart = inverse * knee.rotation;
                                    armStart = inverse * arm.rotation;
                                    rest = vertices.Select(toActor.MultiplyPoint3x4).ToArray();
                                }
                                sample.leftToeTravel = Mathf.Max(sample.leftToeTravel, Vector3.Distance(leftStart, left));
                                sample.rightToeTravel = Mathf.Max(sample.rightToeTravel, Vector3.Distance(rightStart, right));
                                sample.kneeAngle = Mathf.Max(sample.kneeAngle, Quaternion.Angle(kneeStart, inverse * knee.rotation));
                                sample.armAngle = Mathf.Max(sample.armAngle, Quaternion.Angle(armStart, inverse * arm.rotation));
                                var changed = 0;
                                var floor = float.MaxValue;
                                for (var index = 0; index < vertices.Length; index++)
                                {
                                    var pos = toActor.MultiplyPoint3x4(vertices[index]);
                                    var travel = Vector3.Distance(rest[index], pos);
                                    sample.meshTravel = Mathf.Max(sample.meshTravel, travel);
                                    if (travel > .012f) changed++;
                                    floor = Mathf.Min(floor, actorSpace.position.y + pos.y - ground.point.y);
                                }
                                sample.lowestVertexAboveGround = Mathf.Min(sample.lowestVertexAboveGround, floor);
                                sample.changedVertices = Mathf.Max(sample.changedVertices, changed);
                            }
                        }
                    }
                }
                sample.meanSpeed = sample.traveledMeters / (sample.steps * dt);
                sample.settledState = hanLiDisplay.CurrentMotion;
                sample.stateTime = hanLiDisplay.MotionTime;
                var point = actor.transform.position + Vector3.up * .84f;
                Show(point + look * 1.75f + actorSpace.right * 2.5f + Vector3.up * .42f, point);
                yield return null;
                yield return new WaitForEndOfFrame();
                var stem = "han-li-motion-" + phase.name;
                var shown = ReadCryingSoulFrame(output, stem);
                sample.screenshot = stem + ".png";
                try
                {
                    skin.forceRenderingOff = true;
                    yield return null;
                    yield return new WaitForEndOfFrame();
                    var hidden = ReadCryingSoulFrame(output, null);
                    sample.visiblePixels = shown.Zip(hidden, (a, b) => Math.Abs(a.r - b.r) + Math.Abs(a.g - b.g)
                        + Math.Abs(a.b - b.b) > 30).Count(changed => changed);
                }
                finally { skin.forceRenderingOff = false; }

                sample.pass = sample.supportedSamples == sample.steps && sample.stateSamples >= 12 && sample.settledState == phase.state
                    && sample.stateTime > .09f && sample.visiblePixels > 5000 && Mathf.Abs(sample.meanSpeed - phase.speed) < .2f
                    && sample.lowestVertexAboveGround > -.025f;
                if (phase.speed > 0)
                    sample.pass &= sample.leftToeTravel > .12f && sample.rightToeTravel > .12f && sample.kneeAngle > 10f
                        && sample.armAngle > 6f && sample.meshTravel > .12f && sample.changedVertices > 5000
                        && sample.plantedSamples >= 8 && sample.maxPlantAnchorDrift < .06f;
            }
        }
        finally
        {
            Destroy(baked);
            hanLiDisplay.ResetMotion();
        }
        row.pass = row.rootMotionDisabled && row.mappedBones >= 21 && leftToe.name == "Left_Toes" && rightToe.name == "Right_Toes"
            && row.phases.Count == 4 && row.phases.All(phase => phase.pass);
    }
}
