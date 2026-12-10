using System;
using System.Collections;
using System.IO;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class XuanGuPreview : MonoBehaviour
{
    public Camera cameraView;
    public string sourceSha256;

    IEnumerator Start()
    {
        Application.runInBackground = true;
        var args = Environment.GetCommandLineArgs();
        int outputIndex = Array.IndexOf(args, "-xuanGuFrame");
        if (outputIndex < 0 || outputIndex + 1 >= args.Length || SystemInfo.graphicsDeviceType != GraphicsDeviceType.Metal)
        {
            Application.Quit(1);
            yield break;
        }

        var output = args[outputIndex + 1];
        Directory.CreateDirectory(output);
        yield return Capture(output, "unity-full", new Vector3(0, .90f, 0), Vector3.forward, 1.02f);
        yield return Capture(output, "unity-face", new Vector3(0, 1.61f, .07f), Vector3.forward, .24f);
        yield return Capture(output, "unity-quarter", new Vector3(0, 1.61f, .07f), new Vector3(1.2f, .13f, 2.7f), .28f);
        File.WriteAllText(Path.Combine(output, "source.sha256"), sourceSha256 + Environment.NewLine);
        Application.Quit(0);
    }

    IEnumerator Capture(string output, string name, Vector3 focus, Vector3 direction, float scale)
    {
        cameraView.orthographicSize = scale;
        cameraView.transform.position = focus + direction.normalized * 3f;
        cameraView.transform.LookAt(focus);
        yield return new WaitForEndOfFrame();
        var shot = ScreenCapture.CaptureScreenshotAsTexture();
        File.WriteAllBytes(Path.Combine(output, name + ".png"), shot.EncodeToPNG());
        Destroy(shot);
    }
}
