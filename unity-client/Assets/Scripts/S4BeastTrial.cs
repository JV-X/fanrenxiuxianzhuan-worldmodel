using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class S4BeastTrial : MonoBehaviour
{
    public const int FloorLayer = 8;

    [Serializable]
    sealed class Report
    {
        public string status = "FAIL";
        public string error;
        public string unityVersion;
        public string graphicsDevice;
        public string inputsSha256;
        public bool standalone;
        public List<Row> beasts = new();
    }

    [Serializable]
    sealed class Row
    {
        public string id;
        public string title;
        public string modelSha256;
        public int deformBones;
        public int skinnedMeshes;
        public Motion[] motions;
        public float motionDistinction;
        public Slope slope;
        public Fall fall;
        public AuraResult aura;
        public bool pass;
    }

    [Serializable]
    sealed class AuraResult
    {
        public int emitters;
        public int samples;
        public int maximumLiveParticles;
        public float maximumAnchorErrorM;
        public float maximumAnchorMovementM;
        public int changedPixels;
        public string screenshot;
        public bool pass;
    }

    [Serializable]
    sealed class Motion
    {
        public string id;
        public string title;
        public float seconds;
        public int samples;
        public float maxMeshTravel;
        public float maxJointTravel;
        public float maxJointAngle;
        public float blenderEndpointError;
        public int magentaPixels;
        public string screenshot;
        public bool pass;
    }

    [Serializable]
    sealed class Slope
    {
        public string status;
        public float degrees;
        public int feet;
        public int raySamples;
        public int corrections;
        public float maximumToeShift;
        public float rawMeanPenetration;
        public float ikMeanPenetration;
        public string screenshot;
    }

    [Serializable]
    sealed class Fall
    {
        public float impactSpeed;
        public float approachVelocity;
        public int ragdollBodies;
        public int shapes;
        public int groundContacts;
        public int settleSteps;
        public int stableSteps;
        public float rootDrop;
        public float immediatePoseJump;
        public float mainTiltDegrees;
        public float finalSpeed;
        public float maxFinalBodySpeed;
        public float minimumSkinClearance;
        public float trunkHeightAboveGround;
        public float trunkColliderClearanceM;
        public float referencePositionAdjustmentM;
        public int trunkContactsDuringSettle;
        public int trunkSleepingContactSteps;
        public int magentaPixels;
        public string screenshot;
        public bool pass;
    }

    public S4BeastActor[] beasts;
    public Camera cameraView;
    public BoxCollider floor;
    public TextAsset inputsSha;
    public Material auraMaterial;
    Mesh scratch;
    const int FengXiMinTrunkContacts = 18;
    Dictionary<string, List<Vector3>> fengXiFallReference;
    Vector3? fengXiReleasePosition;

    IEnumerator Start()
    {
        scratch = new Mesh();
        QualitySettings.vSyncCount = 0;
        Application.targetFrameRate = 90;
        Time.fixedDeltaTime = .016f;
        var args = Environment.GetCommandLineArgs();
        var index = Array.IndexOf(args, "-s4BeastOutput");
        if (index < 0 || index + 1 >= args.Length)
        {
            beasts[0].gameObject.SetActive(true);
            SetFloor(0f);
            beasts[0].Play(0);
            Focus(BoundsOf(beasts[0]));
            yield break;
        }

        var output = args[index + 1];
        Directory.CreateDirectory(output);
        var report = new Report
        {
            inputsSha256 = inputsSha.text.Trim(), unityVersion = Application.unityVersion,
            graphicsDevice = SystemInfo.graphicsDeviceType.ToString(), standalone = !Application.isEditor
        };
        foreach (var beast in beasts)
        {
            var iterator = Measure(beast, output, report);
            while (string.IsNullOrEmpty(report.error))
            {
                object current;
                try
                {
                    if (!iterator.MoveNext())
                        break;
                    current = iterator.Current;
                }
                catch (Exception error)
                {
                    report.error = error.ToString();
                    break;
                }
                yield return current;
            }
            if (!string.IsNullOrEmpty(report.error))
                break;
        }
        if (report.standalone && report.graphicsDevice == "Metal" && beasts.Length >= 4 && report.beasts.Count == beasts.Length
            && report.beasts.All(row => row.pass))
            report.status = "PASS";
        File.WriteAllText(Path.Combine(output, "unity-report.json"), JsonUtility.ToJson(report, true));
        Application.Quit(report.status == "PASS" ? 0 : 1);
    }

    IEnumerator Measure(S4BeastActor beast, string output, Report report)
    {
        beast.gameObject.SetActive(true);
        beast.Initialize();
        S4BeastAura aura = null;
        if (beast.aura is { Length: > 0 })
        {
            aura = beast.gameObject.AddComponent<S4BeastAura>();
            aura.Bind(beast, beast.aura, auraMaterial);
        }
        var row = new Row
        {
            id = beast.id, title = beast.displayName, modelSha256 = beast.modelSha256,
            deformBones = beast.Bones.Length, skinnedMeshes = beast.Skins.Length, motions = new Motion[2]
        };
        report.beasts.Add(row);
        if (aura)
            row.aura = new AuraResult { emitters = aura.Emitters.Length };
        SetFloor(0f);
        var bounds = BoundsOf(beast);
        beast.transform.position += Vector3.up * ((beast.feet.Length > 0 ? .02f : .75f) - bounds.min.y);
        Focus(BoundsOf(beast));
        var initialAura = aura ? aura.Emitters.Select(item => item.transform.position).ToArray() : null;
        var firstMotionSamples = new Vector3[12][];
        for (var index = 0; index < row.motions.Length; index++)
        {
            beast.Play(index);
            var restMesh = beast.SampleSkin(scratch, 11);
            var restBones = beast.Bones.Select(bone => bone.position).ToArray();
            var restRotations = beast.Bones.Select(bone => bone.rotation).ToArray();
            var motion = new Motion
            {
                id = beast.motionIds[index], title = beast.motionLabels[index], seconds = beast.MotionLength,
                blenderEndpointError = beast.BlenderError(index), screenshot = $"{beast.id}-motion-{index + 1}.png"
            };
            row.motions[index] = motion;
            var previewTravel = -1f;
            for (var sample = 1; sample <= 12; sample++)
            {
                while (beast.MotionTime < beast.MotionLength * sample / 12f)
                    yield return new WaitForEndOfFrame();
                var moved = beast.SampleSkin(scratch, 11);
                var displacement = moved.Zip(restMesh, Vector3.Distance).Max();
                motion.maxMeshTravel = Mathf.Max(motion.maxMeshTravel, displacement);
                if (index == 0)
                    firstMotionSamples[sample - 1] = moved;
                else
                    row.motionDistinction = Mathf.Max(row.motionDistinction,
                        moved.Zip(firstMotionSamples[sample - 1], Vector3.Distance).Max());
                for (var i = 0; i < restBones.Length; i++)
                {
                    motion.maxJointTravel = Mathf.Max(motion.maxJointTravel, Vector3.Distance(restBones[i], beast.Bones[i].position));
                    motion.maxJointAngle = Mathf.Max(motion.maxJointAngle, Quaternion.Angle(restRotations[i], beast.Bones[i].rotation));
                }
                motion.samples++;
                if (aura)
                    MeasureAura(row.aura, aura, initialAura);
                // 两段 GLB 动作的中间帧回到静姿，选已采样的姿态变化峰值出图。
                if (sample is 3 or 6 or 9 && displacement > previewTravel)
                {
                    motion.magentaPixels = Save(output, motion.screenshot);
                    previewTravel = displacement;
                }
            }
            motion.pass = motion.samples == 12 && motion.maxMeshTravel > .05f && motion.maxJointAngle > 7f
                && motion.magentaPixels < 15 && (motion.blenderEndpointError < 0 || motion.blenderEndpointError <= .002f);
        }
        if (aura)
        {
            row.aura.screenshot = $"{beast.id}-aura.png";
            var visible = Frame(output, row.aura.screenshot);
            var renderers = aura.Emitters.Select(item => item.GetComponent<ParticleSystemRenderer>()).ToArray();
            foreach (var renderer in renderers)
                renderer.enabled = false;
            var hidden = Frame(null, null);
            foreach (var renderer in renderers)
                renderer.enabled = true;
            row.aura.changedPixels = visible.Where((color, index) => color.r > hidden[index].r + 8).Count();
            row.aura.pass = row.aura.emitters == 9 && row.aura.samples == 24 && row.aura.maximumLiveParticles >= 9
                && row.aura.maximumAnchorErrorM <= .001f && row.aura.maximumAnchorMovementM >= .035f
                && row.aura.changedPixels >= 400;
        }

        var slope = new Slope { status = "不适用", feet = beast.feet.Length };
        row.slope = slope;
        if (beast.feet.Length > 0)
        {
            slope.status = "FAIL";
            slope.degrees = 12f;
            SetFloor(slope.degrees);
            var lower = beast.feet.Select(S4BeastActor.Toe).Min(tip => tip.y);
            beast.transform.position += Vector3.up * (.04f - lower);
            Focus(BoundsOf(beast));
            beast.Play(0);
            while (beast.MotionTime < beast.MotionLength)
            {
                yield return new WaitForEndOfFrame();
                slope.rawMeanPenetration += ToePenetration(beast);
                slope.raySamples += beast.feet.Length;
            }
            slope.rawMeanPenetration /= Mathf.Max(1, slope.raySamples);
            beast.Play(0);
            beast.FootIkEnabled = true;
            var correctedSamples = 0;
            while (beast.MotionTime < beast.MotionLength)
            {
                yield return new WaitForEndOfFrame();
                slope.ikMeanPenetration += ToePenetration(beast);
                correctedSamples += beast.feet.Length;
            }
            slope.ikMeanPenetration /= Mathf.Max(1, correctedSamples);
            slope.corrections = beast.FootCorrections;
            slope.maximumToeShift = beast.MaxIkShift;
            slope.screenshot = $"{beast.id}-slope.png";
            Save(output, slope.screenshot);
            if (slope.corrections > 0 && slope.maximumToeShift > .018f
                && slope.ikMeanPenetration < slope.rawMeanPenetration * .8f + .001f)
                slope.status = "PASS";
        }

        beast.ResetForPlacement();
        SetFloor(9f);
        var fengXi = beast.id.StartsWith("feng-xi-", StringComparison.Ordinal);
        bounds = BoundsOf(beast);
        beast.transform.position += Vector3.up * (1.65f - bounds.min.y);
        beast.AutomaticMotionPlayback = !fengXi;
        beast.Play(1);
        bounds = BoundsOf(beast);
        Focus(bounds);
        var marker = new GameObject("Torso contact collider");
        marker.transform.position = beast.MainBone.position;
        var target = marker.AddComponent<SphereCollider>();
        target.radius = Mathf.Clamp(bounds.extents.y * .48f, .22f, .5f);
        var hitOffset = fengXi ? .62f * Vector3.up : Vector3.zero;
        marker.transform.position += hitOffset;
        var targetBody = marker.AddComponent<Rigidbody>();
        targetBody.isKinematic = true;
        var contacts = marker.AddComponent<S4BeastContact>();
        var projectile = GameObject.CreatePrimitive(PrimitiveType.Sphere);
        projectile.name = "Dynamic impact sphere";
        projectile.transform.position = marker.transform.position + Vector3.right * 3.2f;
        projectile.transform.localScale = Vector3.one * .36f;
        var projectileCollider = projectile.GetComponent<Collider>();
        contacts.projectile = projectileCollider;
        var projectileBody = projectile.AddComponent<Rigidbody>();
        projectileBody.useGravity = false;
        projectileBody.mass = 2f;
        projectileBody.collisionDetectionMode = CollisionDetectionMode.ContinuousDynamic;
        projectileBody.linearVelocity = Vector3.left * 13f;
        Physics.SyncTransforms();

        var result = new Fall { approachVelocity = projectileBody.linearVelocity.magnitude };
        row.fall = result;
        var deadline = Time.realtimeSinceStartup + 2.5f;
        var approachSteps = 0;
        while (contacts.ImpactSpeed <= 0 && Time.realtimeSinceStartup < deadline)
        {
            if (fengXi)
                beast.SampleEmbedded(approachSteps++ * Time.fixedDeltaTime);
            targetBody.MovePosition(beast.MainBone.position + hitOffset);
            yield return new WaitForFixedUpdate();
        }
        result.impactSpeed = contacts.ImpactSpeed;
        target.enabled = false;
        projectileCollider.enabled = false;
        Destroy(marker);
        Destroy(projectile);
        if (result.impactSpeed > 0)
        {
            var poseAtImpact = beast.MainBone.rotation;
            beast.Freeze();
            if (fengXi)
            {
                if (!fengXiReleasePosition.HasValue)
                {
                    fengXiReleasePosition = beast.MainBone.position;
                    // 三档共用近档的分段碰撞轮廓，渲染与皮面探地仍使用本档。
                    fengXiFallReference = S4BeastPhysics.MeasureSections(beast, scratch)
                        .ToDictionary(part => part.Key.name, part => part.Value, StringComparer.Ordinal);
                }
                else
                {
                    var correction = fengXiReleasePosition.Value - beast.MainBone.position;
                    result.referencePositionAdjustmentM = correction.magnitude;
                    beast.transform.position += correction;
                }
                Physics.SyncTransforms();
            }
            var ragdoll = S4BeastPhysics.Release(beast, scratch, fengXi ? fengXiFallReference : null);
            result.ragdollBodies = ragdoll.Bodies.Length;
            result.shapes = ragdoll.Shapes.Length;
            var initial = ragdoll.Main.position;
            var pose = ragdoll.Main.rotation;
            result.immediatePoseJump = Quaternion.Angle(poseAtImpact, pose);
            ragdoll.Main.AddForceAtPosition(Vector3.left * (result.impactSpeed * .22f),
                fengXi ? initial + hitOffset + Vector3.right * .45f : contacts.ImpactPoint, ForceMode.VelocityChange);
            var trunkContact = ragdoll.Main.GetComponent<S4BeastContact>();
            var trunkBoxes = fengXi ? ragdoll.Main.GetComponents<BoxCollider>() : Array.Empty<BoxCollider>();
            var floorNormal = floor.transform.up;
            var floorTop = floor.transform.position + floorNormal * .5f;
            var previousTrunkTouches = trunkContact.GroundTouches;
            var hasLanded = false;
            for (var step = 1; step <= 550; step++)
            {
                yield return new WaitForFixedUpdate();
                if (!hasLanded && ragdoll.Contacts.Any(contact => contact.GroundTouches > 0))
                {
                    ragdoll.DampAfterLanding();
                    hasLanded = true;
                }
                result.settleSteps = step;
                var speed = ragdoll.Bodies.Max(body => body.linearVelocity.magnitude);
                result.stableSteps = hasLanded && speed < .38f ? result.stableSteps + 1 : 0;
                var trunkTouched = trunkContact.GroundTouches > previousTrunkTouches;
                previousTrunkTouches = trunkContact.GroundTouches;
                // 休眠刚体不再发送持续接触回调，直接检查躯干盒是否仍在坡面接触距离内。
                var sleepingContact = !trunkTouched && fengXi && ragdoll.Main.IsSleeping() && trunkBoxes.Any(box =>
                    BoxClearance(box, floorTop, floorNormal) <= box.contactOffset + floor.contactOffset);
                if (result.stableSteps == 0 || !(trunkTouched || sleepingContact))
                {
                    result.trunkContactsDuringSettle = 0;
                    result.trunkSleepingContactSteps = 0;
                }
                else
                {
                    result.trunkContactsDuringSettle++;
                    if (sleepingContact)
                        result.trunkSleepingContactSteps++;
                }
                if (result.stableSteps >= 36 && step >= 175
                    && (!fengXi || result.trunkContactsDuringSettle >= FengXiMinTrunkContacts))
                    break;
            }
            result.rootDrop = initial.y - ragdoll.Main.position.y;
            result.mainTiltDegrees = Quaternion.Angle(pose, ragdoll.Main.rotation);
            result.groundContacts = ragdoll.Contacts.Sum(contact => contact.GroundTouches);
            result.finalSpeed = ragdoll.Main.linearVelocity.magnitude;
            result.maxFinalBodySpeed = ragdoll.Bodies.Max(body => body.linearVelocity.magnitude);
            result.minimumSkinClearance = SkinClearance(beast);
            result.trunkHeightAboveGround = Vector3.Dot(ragdoll.Main.position - floorTop, floorNormal);
            if (fengXi)
                result.trunkColliderClearanceM = trunkBoxes.Min(box => BoxClearance(box, floorTop, floorNormal));
            Focus(BoundsOf(beast));
            yield return new WaitForEndOfFrame();
            result.screenshot = $"{beast.id}-landed.png";
            result.magentaPixels = Save(output, result.screenshot);
            result.pass = result.ragdollBodies > 2 && result.groundContacts > 0 && result.rootDrop > .65f
                && result.immediatePoseJump < .05f
                && result.stableSteps >= 36 && result.minimumSkinClearance >= -.10f && result.magentaPixels < 15;
            if (fengXi)
                result.pass &= result.trunkContactsDuringSettle >= FengXiMinTrunkContacts
                    && result.trunkHeightAboveGround <= 1.25f;
        }
        else
            beast.Freeze();
        row.pass = row.motions.All(motion => motion.pass) && row.motionDistinction > .05f
            && row.slope.status != "FAIL" && row.fall.pass && (row.aura == null || row.aura.pass);
        Debug.Log($"S4 兽类 {beast.id} 动作 {row.motions.All(motion => motion.pass)}，斜坡 {row.slope.status}，落地 {row.fall.pass}");
        beast.gameObject.SetActive(false);
    }

    static float BoxClearance(BoxCollider box, Vector3 floorTop, Vector3 floorNormal)
    {
        var pose = box.transform;
        var half = box.size * .5f;
        var extent = Mathf.Abs(Vector3.Dot(pose.TransformVector(Vector3.right * half.x), floorNormal))
            + Mathf.Abs(Vector3.Dot(pose.TransformVector(Vector3.up * half.y), floorNormal))
            + Mathf.Abs(Vector3.Dot(pose.TransformVector(Vector3.forward * half.z), floorNormal));
        return Vector3.Dot(pose.TransformPoint(box.center) - floorTop, floorNormal) - extent;
    }

    static void MeasureAura(AuraResult result, S4BeastAura aura, Vector3[] initial)
    {
        result.samples++;
        for (var index = 0; index < aura.Emitters.Length; index++)
        {
            var position = aura.Emitters[index].transform.position;
            var expected = aura.Bones[index].TransformPoint(aura.LocalAnchors[index]);
            result.maximumAnchorErrorM = Mathf.Max(result.maximumAnchorErrorM, Vector3.Distance(position, expected));
            result.maximumAnchorMovementM = Mathf.Max(result.maximumAnchorMovementM, Vector3.Distance(initial[index], position));
        }
        result.maximumLiveParticles = Mathf.Max(result.maximumLiveParticles, aura.Emitters.Sum(item => item.particleCount));
    }

    void SetFloor(float degrees)
    {
        floor.transform.rotation = Quaternion.AngleAxis(degrees, Vector3.forward);
        floor.transform.position = floor.transform.rotation * (Vector3.down * .5f);
        Physics.SyncTransforms();
    }

    float ToePenetration(S4BeastActor actor)
    {
        return actor.feet.Sum(foot =>
        {
            var tip = S4BeastActor.Toe(foot);
            return Physics.Raycast(tip + Vector3.up * 1.5f, Vector3.down, out var hit, 3f, 1 << FloorLayer)
                ? Mathf.Max(0, hit.point.y - tip.y) : 0;
        });
    }

    float SkinClearance(S4BeastActor actor)
    {
        var top = floor.transform.position + floor.transform.up * .5f;
        return actor.SampleSkin(scratch, 5).Min(point => Vector3.Dot(point - top, floor.transform.up));
    }

    Bounds BoundsOf(S4BeastActor actor)
    {
        var points = actor.SampleSkin(scratch, 8);
        var bounds = new Bounds(points[0], Vector3.zero);
        foreach (var point in points)
            bounds.Encapsulate(point);
        return bounds;
    }

    void Focus(Bounds bounds)
    {
        var size = Mathf.Max(2.4f, bounds.size.x, bounds.size.y, bounds.size.z);
        cameraView.transform.position = bounds.center + new Vector3(.91f, .48f, .66f) * size * 1.28f;
        cameraView.transform.LookAt(bounds.center);
    }

    int Save(string output, string filename) => Frame(output, filename)
        .Count(pixel => pixel.r >= 245 && pixel.b >= 245 && pixel.g <= 9);

    Color32[] Frame(string output, string filename)
    {
        var texture = new RenderTexture(1280, 720, 24, RenderTextureFormat.ARGB32);
        var image = new Texture2D(1280, 720, TextureFormat.RGB24, false);
        var previous = RenderTexture.active;
        try
        {
            RenderPipeline.SubmitRenderRequest(cameraView, new RenderPipeline.StandardRequest { destination = texture });
            RenderTexture.active = texture;
            image.ReadPixels(new Rect(0, 0, 1280, 720), 0, 0);
            if (filename != null)
                File.WriteAllBytes(Path.Combine(output, filename), image.EncodeToPNG());
            return image.GetPixels32();
        }
        finally
        {
            RenderTexture.active = previous;
            texture.Release();
            Destroy(texture);
            Destroy(image);
        }
    }
}
