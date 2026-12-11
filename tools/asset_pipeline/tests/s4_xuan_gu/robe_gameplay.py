"""把连续袍面和独立采样接入玄骨隔离关卡 B。"""

from pathlib import Path
import sys


def patch(path):
    source = path.read_text()
    replacements = (
        ("    RagdollClothContact floorCloth;",
         "    bool offscreen, compactJump, shadowDiagnostic;\n    RenderTexture captureTarget;\n"
         "    RagdollClothContact floorCloth;"),
        ('        frontView = args.Contains("-s4GameFrontView");',
         '        frontView = args.Contains("-s4GameFrontView");\n'
         '        offscreen = args.Contains("-xuanGuOffscreen");\n'
         '        compactJump = args.Contains("-xuanGuCompactJump");\n'
         '        shadowDiagnostic = offscreen && args.Contains("-xuanGuShadowDiagnostic");'),
        ("for (var i = 0; i < 5; i++) yield return frameEnd;",
         "if (offscreen)\n"
         "        {\n"
         "            cameraView.aspect = 1280f / 720f;\n"
         "            captureTarget = new RenderTexture(1280, 720, 24, RenderTextureFormat.ARGB32);\n"
         "            cameraView.enabled = false;\n"
         "        }\n"
         "        for (var i = 0; i < 5; i++) yield return offscreen ? null : frameEnd;"),
        ("            yield return frameEnd;", "            yield return offscreen ? null : frameEnd;"),
        ("screenshot = ScreenCapture.CaptureScreenshotAsTexture();",
         "screenshot = offscreen ? CaptureXuanGu() : ScreenCapture.CaptureScreenshotAsTexture();"),
        ("                receipt.samples.Add(row);",
         "                if (shadowDiagnostic && index is 109 or 319 or 345 or 359)\n"
         "                    WriteShadowDiagnostic(path, index);\n"
         "                receipt.samples.Add(row);"),
        ("leg.Limit(model.up, IsQuHun ? 30f : 39f, IsQuHun ? 48f : 68f, 1f);",
         "leg.Limit(model.up, compactJump ? 30f : 39f, compactJump ? 48f : 68f, 1f);"),
        ("    void ApplyCostume()",
         """    void WriteShadowDiagnostic(string path, int frame)
    {
        var daylight = RenderSettings.sun;
        if (!daylight) daylight = FindObjectsByType<Light>(FindObjectsSortMode.None).Single(light => light.type == LightType.Directional);
        LightShadows original = daylight.shadows;
        daylight.shadows = LightShadows.None;
        try
        {
            var screenshot = CaptureXuanGu();
            try { File.WriteAllBytes(Path.Combine(path, $"unshadowed-{frame:0000}.jpg"), screenshot.EncodeToJPG(94)); }
            finally { Destroy(screenshot); }
        }
        finally { daylight.shadows = original; }
    }

    Texture2D CaptureXuanGu()
    {
        var request = new RenderPipeline.StandardRequest { destination = captureTarget };
        RenderPipeline.SubmitRenderRequest(cameraView, request);
        var previous = RenderTexture.active;
        var image = new Texture2D(captureTarget.width, captureTarget.height, TextureFormat.RGB24, false);
        try
        {
            RenderTexture.active = captureTarget;
            image.ReadPixels(new Rect(0, 0, captureTarget.width, captureTarget.height), 0, 0);
            return image;
        }
        catch
        {
            Destroy(image);
            throw;
        }
        finally
        {
            RenderTexture.active = previous;
        }
    }

    void ApplyCostume()"""),
        ("    RagdollClothContact floorCloth;", "    RagdollClothContact floorCloth;\n    XuanGuContinuousRobe xuanGuRobe;"),
        ("        attackLegRotations = new Quaternion[attackLegs.Length];",
         "        xuanGuRobe = new XuanGuContinuousRobe(model, attackLegs, otherSkins);\n"
         "        floorCloth = new RagdollClothContact(otherSkins.Where(part => part.name is\n"
         "            \"XuanGu_13\" or \"XuanGu_14\" or \"XuanGu_15\" or \"XuanGu_16\").ToArray());\n"
         "        attackLegRotations = new Quaternion[attackLegs.Length];"),
        ("        var groundHeight = floor.bounds.max.y;", "        var groundHeight = floor.bounds.max.y;\n"
         "        xuanGuRobe.Apply(groundHeight, ragdoll != null, compactJump && oneShot == 3 ? actionTime : 0f);"),
        ("fitted = S4CrowdTunicCollision.FitFullBody(ragdoll, otherSkins);",
         "fitted = S4CrowdTunicCollision.FitFullBody(ragdoll, otherSkins.Where(part =>\n"
         "                        part.name != \"XuanGu_ContinuousRobe\").ToArray());"),
        ("        floorCloth?.Restore();", "        floorCloth?.Restore();\n        xuanGuRobe?.Restore();"),
        ("        floorCloth?.Dispose();", "        floorCloth?.Dispose();\n        xuanGuRobe?.Dispose();"),
        ("        row.gaitSoleLiftM = gaitSoleLift;", "        row.gaitSoleLiftM = gaitSoleLift;\n"
         "        ReadXuanGuRobe(row);"),
        ("                    ApplyCostume();\n                    row.ragdollGroundM",
         "                    ApplyCostume();\n                    ReadXuanGuRobe(row);\n                    row.ragdollGroundM"),
        ("    void ApplyCostume()", "    void ReadXuanGuRobe(Frame row)\n"
         "    {\n"
         "        row.robeMinimumHeightM = xuanGuRobe.MinimumDrapedHeightM;\n"
         "        row.robeMaximumDisplacementM = xuanGuRobe.MaximumDisplacementM;\n"
         "        row.robeCorrectedVertices = xuanGuRobe.CorrectedVertices;\n"
         "    }\n\n"
         "    void ApplyCostume()"),
        ("        public float gaitSoleLiftM;", "        public float gaitSoleLiftM;\n"
         "        public float robeMinimumHeightM, robeMaximumDisplacementM;\n"
         "        public int robeCorrectedVertices;"),
    )
    for before, after in replacements:
        if source.count(before) != 1:
            raise ValueError(f"共用关卡 B 脚本的玄骨接入位置已变：{before}")
        source = source.replace(before, after)
    path.write_text(source)


def summarize(folder, asset, expected):
    import json

    here = Path(__file__).resolve().parent
    sys.path.insert(0, str(here.parent / "s4_yuan_yin"))
    import summarize as gameplay

    source = asset.resolve()
    # 素材同时供多个工作树使用，GLB 通过逻辑入口相对路径解出当前工作树的素材。
    logical = asset.absolute()
    assets = next(parent for parent in logical.parents if parent.name == "assets")
    relative = logical.relative_to(assets / "production")
    gameplay.CHARACTERS = {"xuan-gu": {"folder": str(relative.parent), "source": relative.name, "sha256": expected}}
    if gameplay.sha(source) != expected:
        raise ValueError("验收输入的玄骨指纹变化")
    gameplay.summary(folder, baseline=True)
    standard = json.loads((folder / "summary.json").read_text())
    player = json.loads((folder / "gameplay.json").read_text())
    rows = player["samples"]
    ragdoll = [row for row in rows if row["ragdoll"]]
    result = {
        "source_sha256": expected,
        "max_robe_displacement_m": max(row["robeMaximumDisplacementM"] for row in rows),
        "max_robe_corrected_vertices": max(row["robeCorrectedVertices"] for row in rows),
        "minimum_ragdoll_robe_m": min(row["robeMinimumHeightM"] for row in ragdoll),
    }
    if result["max_robe_corrected_vertices"] <= 0 or result["minimum_ragdoll_robe_m"] < -.025:
        raise ValueError(f"连续下摆未参与动作修正或倒地下穿超限：{result}")
    (folder / "robe-summary.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    if not standard["ground_check_passed"] or not standard["attack_passed"]:
        raise ValueError("玄骨关卡 B 数值未通过，详见 summary.json")


if __name__ == "__main__":
    action, path, *remaining = sys.argv[1:]
    if action == "patch":
        patch(Path(path))
    elif action == "summarize":
        summarize(Path(path), Path(remaining[0]), remaining[1])
    else:
        raise ValueError(f"未知操作：{action}")
