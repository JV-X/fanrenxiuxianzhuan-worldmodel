using System;
using System.Collections;
using System.IO;
using UnityEngine;
using UnityEngine.Rendering;

public sealed class QuHunCloseUpPreview : MonoBehaviour
{
    public Camera cameraView;
    public string sourceSha256;

    [Serializable]
    sealed class Receipt
    {
        public string sourceSha256, unity, graphics;
        public string[] views;
        public int width, height;
    }

    IEnumerator Start()
    {
        Application.runInBackground = true;
        var args = Environment.GetCommandLineArgs();
        var outputIndex = Array.IndexOf(args, "-quHunFrames");
        if (outputIndex < 0 || SystemInfo.graphicsDeviceType != GraphicsDeviceType.Metal)
        {
            Application.Quit(1);
            yield break;
        }
        var output = args[outputIndex + 1];
        Directory.CreateDirectory(output);
        for (var i = 0; i < 5; i++) yield return new WaitForEndOfFrame();
        yield return Capture("whole", new Vector3(0, .94f, 0), Vector3.forward, 1.02f);
        yield return Capture("hat-front", new Vector3(0, 1.59f, 0), Vector3.forward, .355f);
        yield return Capture("hat-oblique", new Vector3(0, 1.59f, 0), new Vector3(.48f, .018f, 1f), .355f);
        yield return Capture("hat-profile", new Vector3(0, 1.49f, 0), new Vector3(-1f, .012f, .08f), .445f);
        yield return Capture("waist-sleeves", new Vector3(0, 1.025f, 0), new Vector3(-.18f, 0, 1f), .40f);
        var receipt = new Receipt
        {
            sourceSha256 = sourceSha256, unity = Application.unityVersion,
            graphics = SystemInfo.graphicsDeviceType.ToString(), width = Screen.width, height = Screen.height,
            views = new[] { "whole", "hat-front", "hat-oblique", "hat-profile", "waist-sleeves" }
        };
        File.WriteAllText(Path.Combine(output, "metal-closeup.json"), JsonUtility.ToJson(receipt, true));
        Application.Quit(0);

        IEnumerator Capture(string name, Vector3 focus, Vector3 direction, float scale)
        {
            cameraView.orthographicSize = scale;
            cameraView.transform.position = focus + direction.normalized * 3f;
            cameraView.transform.LookAt(focus);
            for (var i = 0; i < 3; i++) yield return new WaitForEndOfFrame();
            var shot = ScreenCapture.CaptureScreenshotAsTexture();
            File.WriteAllBytes(Path.Combine(output, name + ".png"), shot.EncodeToPNG());
            Destroy(shot);
        }
    }
}
