using System;
using System.Reflection;
using UnityEditor;
using UnityEditor.SceneManagement;
using UnityEngine;

namespace S3
{
    [InitializeOnLoad]
    public static class S3EditorReplay
    {
        const BindingFlags Members = BindingFlags.Public | BindingFlags.NonPublic | BindingFlags.Instance | BindingFlags.Static;

        static S3EditorReplay()
        {
            var args = Environment.GetCommandLineArgs();
            if (!EditorApplication.isPlayingOrWillChangePlaymode && Array.IndexOf(args, "-s3EditorReplay") >= 0)
                EditorApplication.delayCall += StartOnce;
        }

        static void StartOnce()
        {
            if (SessionState.GetBool("S3EditorReplayStarted", false)) return;
            SessionState.SetBool("S3EditorReplayStarted", true);
            Configure();
            EditorSceneManager.OpenScene("Assets/Scenes/M1InfiniteWorld.unity");
            EditorApplication.isPlaying = true;
        }

        [MenuItem("山海试玩/设置验收分辨率")]
        public static void Configure()
        {
            var assembly = typeof(Editor).Assembly;
            var viewType = assembly.GetType("UnityEditor.GameView", true);
            var sizesType = assembly.GetType("UnityEditor.GameViewSizes", true);
            var sizeType = assembly.GetType("UnityEditor.GameViewSize", true);
            var kindType = assembly.GetType("UnityEditor.GameViewSizeType", true);
            var groupType = assembly.GetType("UnityEditor.GameViewSizeGroupType", true);
            var singleton = typeof(ScriptableSingleton<>).MakeGenericType(sizesType)
                .GetProperty("instance", Members).GetValue(null);
            var group = sizesType.GetMethod("GetGroup", Members)
                .Invoke(singleton, new[] { Enum.Parse(groupType, "Standalone") });
            var groupClass = group.GetType();
            int builtin = (int)groupClass.GetMethod("GetBuiltinCount", Members).Invoke(group, null);
            int custom = (int)groupClass.GetMethod("GetCustomCount", Members).Invoke(group, null);
            var getSize = groupClass.GetMethod("GetGameViewSize", Members);
            var width = sizeType.GetProperty("width", Members);
            var height = sizeType.GetProperty("height", Members);
            int selected = -1;
            for (int i = 0; i < builtin + custom; i++)
            {
                var size = getSize.Invoke(group, new object[] { i });
                if ((int)width.GetValue(size) == 1920 && (int)height.GetValue(size) == 1080)
                {
                    selected = i;
                    break;
                }
            }
            if (selected < 0)
            {
                var size = Activator.CreateInstance(sizeType, new object[] {
                    Enum.Parse(kindType, "FixedResolution"), 1920, 1080, "S3 1920x1080" });
                groupClass.GetMethod("AddCustomSize", Members).Invoke(group, new[] { size });
                selected = builtin + custom;
            }
            var window = EditorWindow.GetWindow(viewType);
            viewType.GetProperty("selectedSizeIndex", Members).SetValue(window, selected);
            window.Show();
            window.Focus();
            Debug.Log("S3_EDITOR_RESOLUTION_READY 1920x1080");
        }
    }
}
