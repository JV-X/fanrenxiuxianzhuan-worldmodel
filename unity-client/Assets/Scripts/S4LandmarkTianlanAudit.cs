using System;
using System.Collections.Generic;
using UnityEngine;

public sealed partial class S4LandmarkTianlan
{
    [Serializable] public sealed class Audit
    {
        public string site = "huanglong-defense", scope, standaloneSha256;
        public bool originalEpisodeEvidence;
        public bool farRejected, elevatedRejected, repeatedRejected, physicalGround, wardIsolated,
            reset, ended, missDidNotDamage, pass;
        public float approachMeters;
        public List<LevelAudit> levels = new();
    }

    [Serializable] public sealed class LevelAudit
    {
        public int lod, triangles, bones, hitCount, targetHealth, hitBeforeWindow;
        public int beastPixels, firePixels, mistPixels, fireParticles, mistParticles, erroneousPixels;
        public string sha256;
        public float hitMeters;
        public bool mirage, lightningSuppressed, lightningRestored, pass;
    }

    public IEnumerable<YieldInstruction> Measure(Audit row, S4LandmarkHuanglong ward, Camera camera,
        CharacterController walker, string output)
    {
        row.scope = scope;
        row.standaloneSha256 = standaloneSha256;
        ResetEncounter();
        row.farRejected = !TryBegin(ward.map.TransformPoint(new Vector3(0, .49f, 14)));
        row.elevatedRejected = !TryBegin(transform.position + Vector3.up * 2f);
        var start = transform.position + Vector3.right * 2.75f;
        walker.enabled = false;
        walker.transform.position = start + Vector3.up * .06f;
        walker.enabled = true;
        Physics.SyncTransforms();
        for (var i = 0; i < 45 && !InReach(walker.transform.position); i++)
            walker.Move(Vector3.left * .065f + Vector3.down * .09f);
        var travel = walker.transform.position - start;
        row.approachMeters = new Vector2(travel.x, travel.z).magnitude;
        row.physicalGround = walker.isGrounded
            && Physics.Raycast(walker.transform.position + Vector3.up * .4f, Vector3.down, out var ground, .75f, solidMask)
            && ground.collider.transform.IsChildOf(ward.map) && ground.collider.name == "Solid_HuanglongCourt";
        if (!InReach(walker.transform.position) || !row.physicalGround)
            yield break;

        var home = target.transform.position;
        var shieldBefore = ward.shield.enabled;
        var fov = camera.fieldOfView;
        var originalEye = camera.transform.position;
        var originalRotation = camera.transform.rotation;
        var dingBefore = ward.huangling ? ward.huangling.ding.transform.position : Vector3.zero;
        try
        {
            target.transform.position += Vector3.left * 3f;
            Physics.SyncTransforms();
            if (!TryBegin(walker.transform.position))
                yield break;
            GoTo(1, 23);
            row.missDidNotDamage = HitCount == 0 && TargetHealth == 100;
            ResetEncounter();
            target.transform.position = home;
            Physics.SyncTransforms();

            var eye = transform.parent.TransformPoint(shotEye);
            var look = transform.parent.TransformPoint(shotTarget);
            camera.transform.SetPositionAndRotation(eye, Quaternion.LookRotation(look - eye));
            camera.fieldOfView = 56;
            row.repeatedRejected = true;
            for (var lod = 0; lod < levels.Length; lod++)
            {
                var level = new LevelAudit { lod = lod, sha256 = levels[lod].sha256, triangles = levels[lod].triangles };
                row.levels.Add(level);
                var prefix = $"tianlan-map-lod{lod}-";
                yield return new WaitForEndOfFrame();
                Frame(camera);
                var idle = Frame(camera, output, prefix + "idle.png");
                if (!Select(lod, walker.transform.position) || !TryBegin(walker.transform.position))
                    yield break;
                row.repeatedRejected &= !TryBegin(walker.transform.position) && !Select((lod + 1) % 3, walker.transform.position);

                GoTo(1, 13);
                level.hitBeforeWindow = HitCount;
                GoTo(1, 17);
                level.fireParticles = effects.HoldParticlePose(TianlanPlayerEffects.Fire, .14f);
                yield return new WaitForEndOfFrame();
                Frame(camera);
                var fire = Frame(camera, output, prefix + "fire.png");
                level.beastPixels = S4LandmarkTour.PixelDifference(idle, fire);
                effects.SetRenderProbe(TianlanPlayerEffects.Fire, true);
                level.firePixels = S4LandmarkTour.PixelDifference(fire, Frame(camera));
                effects.SetRenderProbe(TianlanPlayerEffects.Fire, false);
                level.erroneousPixels = Magenta(fire);
                level.hitCount = HitCount;
                level.targetHealth = TargetHealth;
                level.hitMeters = HitMeters;
                level.bones = displayBones[lod].Length;

                GoTo(2, 18);
                level.mistParticles = effects.HoldParticlePose(TianlanPlayerEffects.Mist, .22f);
                yield return new WaitForEndOfFrame();
                Frame(camera);
                var mist = Frame(camera, output, prefix + "mist.png");
                effects.SetRenderProbe(TianlanPlayerEffects.Mist, true);
                level.mistPixels = S4LandmarkTour.PixelDifference(mist, Frame(camera));
                effects.SetRenderProbe(TianlanPlayerEffects.Mist, false);
                level.erroneousPixels += Magenta(mist);
                level.mirage = effects.DecoyVisible;
                GoTo(2, 40);
                level.lightningSuppressed = !effects.TargetArcsVisible && !effects.DecoyVisible;
                GoTo(2, 45);
                level.lightningRestored = effects.TargetArcsVisible;

                Advance(1);
                row.ended = (!Playing && !visuals[lod].activeSelf && effects.TargetArcsVisible) && (lod == 0 || row.ended);
                level.pass = level.bones == 25 && level.beastPixels > 300 && level.firePixels > 30
                    && level.mistPixels > 30 && level.fireParticles > 0 && level.mistParticles > 0
                    && level.erroneousPixels < 15 && level.mirage && level.lightningSuppressed
                    && level.lightningRestored && level.hitCount == 1 && HitCount == 1 && level.hitBeforeWindow == 0
                    && level.targetHealth == 74 && level.hitMeters is > 0 and < 6;
                ResetEncounter();
            }
            row.reset = !Playing && HitCount == 0 && TargetHealth == 100 && effects.TargetArcsVisible
                && !effects.DecoyVisible && Array.TrueForAll(visuals, visual => !visual.activeSelf);
            row.wardIsolated = ward.WardInSync && ward.shield.enabled == shieldBefore
                && (!ward.huangling || ward.huangling.ding.transform.position == dingBefore);
            row.pass = row.farRejected && row.elevatedRejected && row.repeatedRejected && row.physicalGround
                && row.approachMeters > .35f && row.missDidNotDamage && row.reset && row.ended && row.wardIsolated
                && row.levels.Count == 3 && row.levels.TrueForAll(level => level.pass);
        }
        finally
        {
            target.transform.position = home;
            ResetEncounter();
            camera.fieldOfView = fov;
            camera.transform.SetPositionAndRotation(originalEye, originalRotation);
            Physics.SyncTransforms();
        }
    }

    void GoTo(int phase, int frame)
    {
        while (step < phase)
            Advance(moves[Order[step]].endSeconds - SourceTime);
        var targetTime = frame / (float)Fps;
        while (SourceTime + 1f / 60f < targetTime)
            Advance(1f / 60f);
        Advance(targetTime - SourceTime);
    }

    static Color32[] Frame(Camera camera, string output = null, string file = null) =>
        S4LandmarkTour.CaptureFrame(camera, output, file, Screen.width, Screen.height);

    static int Magenta(Color32[] image) =>
        Array.FindAll(image, pixel => pixel.r >= 245 && pixel.g <= 9 && pixel.b >= 245).Length;
}
