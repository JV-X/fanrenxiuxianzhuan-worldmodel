"""将慕兰长袖和倒地袍面接进独立的关卡 B。"""

from pathlib import Path
import sys


def patch_collision(path):
    source = path.read_text()
    hook = """                if (!sections.TryGetValue(original.transform, out var samples)) continue;
                if (samples.Count < 8 && thighs.TryGetValue(original.transform, out var support))
                    samples.AddRange(support);
                fit.Replace(slot, samples);"""
    if source.count(hook) != 1:
        raise ValueError("无法在慕兰倒地采样中定位下半身碰撞替换位置")
    replacement = """                if (!sections.TryGetValue(original.transform, out var samples)) continue;
                samples = MulanSupportMotion.LowerBodySamples(original.transform, samples) ?? samples;
                if (samples.Count < 8 && thighs.TryGetValue(original.transform, out var support))
                    samples.AddRange(support);
                fit.Replace(slot, samples);"""
    path.write_text(source.replace(hook, replacement))


def patch(path):
    source = path.read_text()
    changes = (
        ("    RagdollClothContact floorCloth;", """    MulanSupportMotion mulanMotion;
    RenderTexture mulanCapture;
    bool mulanOffscreen;
    RagdollClothContact floorCloth;"""),
        ("        public float gaitSoleLiftM;", """        public float gaitSoleLiftM, mulanArmBefore, mulanArmAfter, mulanRobeMinimum;
        public float mulanRawBodyDepth, mulanFloorCorrection;
        public Vector3 mulanRawLowestRest;
        public float mulanRawLowestRobeMask;
        public int mulanRobeVertices;"""),
        ("        attackLegRotations = new Quaternion[attackLegs.Length];", """        mulanMotion = new MulanSupportMotion(animator, model, attackLegs,
            otherSkins.Single(part => part.name.EndsWith("_Body", StringComparison.Ordinal)));
        runThighLimitDegrees = 34f;
        runKneeLimitDegrees = 60f;
        attackLegRotations = new Quaternion[attackLegs.Length];"""),
        ('        frontView = args.Contains("-s4GameFrontView");', """        frontView = args.Contains("-s4GameFrontView");
        mulanOffscreen = args.Contains("-mulanOffscreen");"""),
        ("        for (var i = 0; i < 5; i++) yield return frameEnd;", """        if (mulanOffscreen)
        {
            cameraView.aspect = 1280f / 720f;
            mulanCapture = new RenderTexture(1280, 720, 24, RenderTextureFormat.ARGB32);
            cameraView.enabled = false;
        }
        for (var i = 0; i < 5; i++) yield return mulanOffscreen ? null : frameEnd;"""),
        ("            yield return frameEnd;", "            yield return mulanOffscreen ? null : frameEnd;"),
        ("screenshot = ScreenCapture.CaptureScreenshotAsTexture();",
         "screenshot = mulanOffscreen ? CaptureMulan() : ScreenCapture.CaptureScreenshotAsTexture();"),
        ("                    ApplyCostume();\n                    row.ragdollGroundM", """                    ApplyCostume();
                    row.mulanRobeMinimum = mulanMotion.DrapeMinimum;
                    row.mulanRobeVertices = mulanMotion.DrapeVertices;
                    row.mulanRawBodyDepth = mulanMotion.RawBodyDepth;
                    row.mulanFloorCorrection = mulanMotion.FloorCorrection;
                    row.mulanRawLowestRest = mulanMotion.LowestRawPattern;
                    row.mulanRawLowestRobeMask = mulanMotion.LowestRawMask;
                    row.ragdollGroundM"""),
        ("                    for (int substep = 0; substep < FallSubsteps; substep++)\n                        Physics.Simulate(Step / FallSubsteps);",
         """                    for (int substep = 0; substep < FallSubsteps; substep++)
                    {
                        Physics.Simulate(Step / FallSubsteps);
                        mulanMotion.SolveFloor(floor.bounds.max.y, ragdoll);
                    }"""),
        ("                    foreach (var leg in legs)\n                        leg.Limit(model.up, IsQuHun ? 30f : 39f, IsQuHun ? 48f : 68f, 1f);",
         """                    mulanMotion.CompactJump(model);
                    if (row != null)
                    {
                        row.mulanArmBefore = mulanMotion.RawUpperArmAngle;
                        row.mulanArmAfter = mulanMotion.MaximumUpperArmAngle;
                    }
                    foreach (var leg in legs) leg.Limit(model.up, 33f, 55f, 1f);"""),
        ("    void ApplyCostume()", """    Texture2D CaptureMulan()
    {
        var request = new UnityEngine.Rendering.RenderPipeline.StandardRequest { destination = mulanCapture };
        UnityEngine.Rendering.RenderPipeline.SubmitRenderRequest(cameraView, request);
        var previous = RenderTexture.active;
        var image = new Texture2D(mulanCapture.width, mulanCapture.height, TextureFormat.RGB24, false);
        try
        {
            RenderTexture.active = mulanCapture;
            image.ReadPixels(new Rect(0, 0, mulanCapture.width, mulanCapture.height), 0, 0);
            return image;
        }
        catch
        {
            Destroy(image);
            throw;
        }
        finally { RenderTexture.active = previous; }
    }

    void ApplyCostume()"""),
        ("        floorCloth?.ApplyFloor(groundHeight);", """        mulanMotion.ApplyFloor(groundHeight);
        floorCloth?.ApplyFloor(groundHeight);"""),
        ("                if (floorClothMesh) floorClothMesh.GetVertices(meshPoints);",
         """                if (mulanMotion.CopyVisible(part, meshPoints)) { }
                else if (floorClothMesh) floorClothMesh.GetVertices(meshPoints);"""),
        ("        floorCloth?.Restore();", "        floorCloth?.Restore();\n        mulanMotion?.Restore();"),
        ("        floorCloth?.Dispose();", """        floorCloth?.Dispose();
        mulanMotion?.Dispose();
        if (mulanCapture) Destroy(mulanCapture);"""),
    )
    for old, new in changes:
        if source.count(old) != 1:
            raise ValueError(f"关卡 B 共用步骤变化：{old}")
        source = source.replace(old, new)
    path.write_text(source)


def summarize(folder, asset, expected, character):
    import json
    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here.parent / "s4_yuan_yin"))
    import summarize as gameplay

    source = asset.absolute()
    assets = next(parent for parent in source.parents if parent.name == "assets")
    relative = source.relative_to(assets / "production")
    gameplay.CHARACTERS = {character: {"folder": str(relative.parent), "source": relative.name, "sha256": expected}}
    gameplay.summary(folder, baseline=True)
    summary = json.loads((folder / "summary.json").read_text())
    frames = json.loads((folder / "gameplay.json").read_text())["samples"]
    jumping = [row for row in frames if row["action"] == "jump"]
    falling = [row for row in frames if row["ragdoll"]]
    result = {
        "source_sha256": expected,
        "minimum_robe_height_m": min(row["mulanRobeMinimum"] for row in falling),
        "maximum_robe_adjusted_vertices": max(row["mulanRobeVertices"] for row in falling),
        "maximum_jump_upper_arm_before_deg": max(row["mulanArmBefore"] for row in jumping),
        "maximum_jump_upper_arm_after_deg": max(row["mulanArmAfter"] for row in jumping),
        "minimum_before_body_clearance_m": min(row["mulanRawBodyDepth"] for row in falling),
        "maximum_body_clearance_correction_m": max(row["mulanFloorCorrection"] for row in falling),
    }
    (folder / "mulan-motion-summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    if result["maximum_robe_adjusted_vertices"] == 0 or result["minimum_robe_height_m"] < -.025:
        raise ValueError("慕兰倒地袍面未修正或超出接地范围")
    if result["maximum_jump_upper_arm_after_deg"] >= result["maximum_jump_upper_arm_before_deg"]:
        raise ValueError("慕兰轻跳举袖角度未收束")
    if not summary["attack_passed"] or not summary["ground_check_passed"] or summary["camera_occluded_frames"]:
        raise ValueError("慕兰独立复跑未通过原关卡 B 数值")


if __name__ == "__main__":
    operation, first, *parameters = sys.argv[1:]
    if operation == "patch":
        patch(Path(first))
        patch_collision(Path(parameters[0]))
    elif operation == "summarize":
        summarize(Path(first), Path(parameters[0]), *parameters[1:])
    else:
        raise ValueError(operation)
