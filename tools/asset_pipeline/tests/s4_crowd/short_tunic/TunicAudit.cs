using System;
using System.Collections;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using Unity.Collections;
using UnityEngine;
using UnityEngine.Animations;
using UnityEngine.Playables;

public sealed class TunicAudit : MonoBehaviour
{
    [Serializable] public sealed class Level
    {
        public string asset, sourceSha256;
        public int triangles;
        public Transform actor;
    }

    [Serializable] public sealed class Motion
    {
        public string action, sourceSha256;
        public int samples;
        public AnimationClip clip;
    }

    [Serializable] public sealed class Inputs
    {
        public Level[] levels;
        public Motion[] motions;
        public string[] skinNames;
    }

    [Serializable] public sealed class Report
    {
        public string graphics, unity;
        public bool standalone;
        public Motion[] motions;
        public LevelReport[] levels;
    }

    [Serializable] public sealed class LevelReport
    {
        public string asset, sourceSha256;
        public int triangles;
        public Surface[] surfaces;
    }

    [Serializable] public sealed class Surface
    {
        public float slopeDegrees;
        public Gait[] gaits;
        public Fall fall;
    }

    [Serializable] public sealed class Gait
    {
        public string action;
        public int samples, penetrated, supportGap;
        public float minimumHeight, maximumHeight, shoeTravel;
        public string[] pictures;
    }

    [Serializable] public sealed class Fall
    {
        public int bodies, fittedShapes, boots, simulatedSteps, finalContacts;
        public float handoffSeconds, handoffShift, handoffAngle, inheritedSpeed, hipsDrop, restAngle;
        public float lowestDuring, lowestRest;
        public string picture;
    }

    public Inputs inputs;
    public TunicCapture capture;

    IEnumerator Start()
    {
        var args = Environment.GetCommandLineArgs();
        var flag = Array.IndexOf(args, "-tunicReport");
        if (flag < 0 || flag + 1 >= args.Length) yield break;
        yield return new WaitForEndOfFrame();
        try { Run(inputs, args[flag + 1], capture); Application.Quit(0); }
        catch (Exception error) { Debug.LogException(error); Application.Quit(1); }
    }

    public static void Run(Inputs input, string path, TunicCapture capture = null)
    {
        var prior = Physics.simulationMode;
        try
        {
            Physics.simulationMode = SimulationMode.Script;
            var report = new Report {
                graphics = SystemInfo.graphicsDeviceType.ToString(), unity = Application.unityVersion,
                standalone = !Application.isEditor, motions = input.motions.Select(motion => new Motion {
                    action = motion.action, sourceSha256 = motion.sourceSha256, samples = motion.samples
                }).ToArray(),
                levels = input.levels.Select(level => new LevelReport {
                    asset = level.asset, sourceSha256 = level.sourceSha256, triangles = level.triangles,
                    surfaces = new[] { 0f, 13f }.Select(slope =>
                        Measure(level, input.motions, input.skinNames?.Length == 1, slope, path, capture)).ToArray()
                }).ToArray()
            };
            File.WriteAllText(path, JsonUtility.ToJson(report, true) + "\n");
        }
        finally { Physics.simulationMode = prior; }
    }

    static Surface Measure(Level level, Motion[] motions, bool fullBody, float slope, string reportPath, TunicCapture capture)
    {
        var actor = Instantiate(level.actor);
        actor.gameObject.SetActive(true);
        var animator = actor.GetComponentInChildren<Animator>();
        var skin = actor.GetComponentsInChildren<SkinnedMeshRenderer>().Single(item => item.name == "S4_Base");
        var bind = CrowdMotionCheck.BindPose(animator);
        var scratch = new Mesh();
        var floor = GameObject.CreatePrimitive(PrimitiveType.Cube);
        floor.transform.localScale = new Vector3(16, .32f, 16);
        floor.transform.rotation = Quaternion.Euler(-slope, 0, 0);
        floor.transform.position = -floor.transform.up * .16f;
        var ground = floor.GetComponent<Collider>();
        Physics.SyncTransforms();
        try
        {
            var feet = new CrowdClothProbe.FootSamples(animator, skin, scratch);
            var output = Path.GetDirectoryName(reportPath);
            var prefix = $"{level.asset}-{slope:0}";
            return new Surface {
                slopeDegrees = slope,
                gaits = motions.Take(3).Select(motion => MeasureGait(actor, animator, ground, feet, bind, motion,
                    capture ? frame => capture.Shoot(actor, floor, output,
                        $"{prefix}-{motion.action}-{frame:D3}.png") : null)).ToArray(),
                fall = MeasureFall(actor, animator, skin, ground, feet, bind, scratch, motions[3].clip, fullBody,
                    capture ? () => capture.Shoot(actor, floor, output, $"{prefix}-hit-rest.png") : null)
            };
        }
        finally
        {
            DestroyImmediate(actor.gameObject);
            DestroyImmediate(floor);
            DestroyImmediate(scratch);
        }
    }

    static Gait MeasureGait(Transform actor, Animator animator, Collider floor,
        CrowdClothProbe.FootSamples feet, Action bind, Motion motion, Func<int, string> capture)
    {
        bind();
        animator.Rebind();
        var graph = PlayableGraph.Create(motion.action);
        graph.SetTimeUpdateMode(DirectorUpdateMode.Manual);
        var clip = AnimationClipPlayable.Create(graph, motion.clip);
        AnimationPlayableOutput.Create(graph, motion.action, animator).SetSourcePlayable(clip);
        graph.Play();
        var support = new CrowdSlopeGrounding(actor, animator, floor, feet);
        var travel = motion.action == "walk" ? .84f : motion.action == "run" ? 1.7f : 0;
        var row = new Gait { action = motion.action, samples = Mathf.CeilToInt(motion.clip.length * 60) + 1,
            minimumHeight = float.PositiveInfinity, maximumHeight = float.NegativeInfinity };
        var firstShoe = Vector3.zero;
        var pictures = new List<string>();
        try
        {
            for (int frame = 0; frame < row.samples; frame++)
            {
                float ratio = frame / (row.samples - 1f);
                clip.SetTime(frame == row.samples - 1 ? motion.clip.length - .00001f : motion.clip.length * ratio);
                graph.Evaluate(0);
                var point = Vector3.forward * travel * (ratio - .5f);
                point.y = CrowdMotionCheck.GroundHeight(floor, point);
                actor.position = point;
                support.Apply(false);
                var (left, right, shoe) = feet.Measure(floor);
                float height = Mathf.Min(left, right);
                row.minimumHeight = Mathf.Min(row.minimumHeight, height);
                row.maximumHeight = Mathf.Max(row.maximumHeight, height);
                if (frame == 0) firstShoe = shoe;
                row.shoeTravel = Mathf.Max(row.shoeTravel, Vector3.Distance(shoe, firstShoe));
                if (height < -.03f) row.penetrated++;
                if (height > .04f) row.supportGap++;
                if (capture != null && (frame == row.samples / 4 || frame == row.samples / 2 ||
                                        frame == row.samples * 3 / 4))
                    pictures.Add(capture(frame));
            }
            row.pictures = pictures.ToArray();
            return row;
        }
        finally { graph.Destroy(); bind(); }
    }

    static Fall MeasureFall(Transform actor, Animator animator, SkinnedMeshRenderer skin, Collider floor,
        CrowdClothProbe.FootSamples feet, Action bind, Mesh scratch, AnimationClip clip, bool fullBody, Func<string> capture)
    {
        bind();
        animator.Rebind();
        actor.position = new Vector3(0, .12f, 0);
        Physics.SyncTransforms();
        using var transition = S0HitTransition.Create(actor, animator, clip);
        if (transition == null) throw new InvalidOperationException("短衣受击动画未能初始化。");
        using var ragdoll = transition.Transfer(out var handoff);
        if (ragdoll == null) throw new InvalidOperationException("短衣受击未产生刚体。");
        using var fit = fullBody ? S4CrowdTunicCollision.FitFullBody(ragdoll, skin) :
            S4CrowdTunicCollision.Fit(ragdoll, skin);
        var boots = feet.AddFallContacts(ragdoll);
        var shapes = ragdoll.shapes.Concat(boots).ToHashSet();
        foreach (var shape in shapes) shape.providesContacts = true;
        var active = new HashSet<Collider>();
        var row = new Fall {
            bodies = ragdoll.bodies.Length, fittedShapes = fit.Count, boots = boots.Length, simulatedSteps = 360,
            handoffSeconds = transition.HandoffSeconds, handoffShift = handoff.positionJumpMetres,
            handoffAngle = handoff.rotationJumpDegrees, inheritedSpeed = handoff.maximumInheritedSpeed,
            lowestDuring = float.PositiveInfinity
        };
        var head = ragdoll.bodies.Single(body => body.name == "Head");
        var initialHips = ragdoll.mainBody.position.y;
        Physics.ContactEvent += OnContact;
        try
        {
            Physics.SyncTransforms();
            for (int step = 0; step < row.simulatedSteps; step++)
            {
                Physics.Simulate(.01f);
                if (step % 12 == 11) row.lowestDuring = Mathf.Min(row.lowestDuring, Lowest(skin));
            }
            row.finalContacts = active.Select(shape => shape.attachedRigidbody).Distinct().Count();
            row.hipsDrop = initialHips - ragdoll.mainBody.position.y;
            row.restAngle = Mathf.Abs(90 - Vector3.Angle(head.position - ragdoll.mainBody.position, floor.transform.up));
            row.lowestRest = actor.GetComponentsInChildren<SkinnedMeshRenderer>().Min(Lowest);
            row.picture = capture?.Invoke();
            return row;
        }
        finally
        {
            Physics.ContactEvent -= OnContact;
            foreach (var boot in boots) DestroyImmediate(boot);
        }

        float Lowest(SkinnedMeshRenderer renderer) => CrowdClothProbe.BakeWorld(renderer, scratch)
            .Min(point => point.y - CrowdMotionCheck.GroundHeight(floor, point));

        void OnContact(PhysicsScene scene, NativeArray<ContactPairHeader>.ReadOnly headers)
        {
            foreach (var header in headers)
            for (int i = 0; i < header.pairCount; i++)
            {
                var pair = header.GetContactPair(i);
                var shape = pair.collider == floor ? pair.otherCollider : pair.otherCollider == floor ? pair.collider : null;
                if (!shape || !shapes.Contains(shape)) continue;
                if (pair.isCollisionExit) active.Remove(shape);
                else if (pair.contactCount > 0) active.Add(shape);
            }
        }
    }
}
