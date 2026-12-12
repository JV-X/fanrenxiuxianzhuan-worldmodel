using System;
using System.IO;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public readonly struct S5WorldLaunch
    {
        public const string BundledDirectory = "S5Runtime";
        public const string ReferenceMarker = "reference-only";
        public bool Enabled { get; }
        public bool ReferenceOnly { get; }
        public bool M1Layout { get; }
        public bool ArtEnabled { get; }
        public string Weights { get; }

        S5WorldLaunch(bool enabled, bool reference, bool m1Layout, bool art, string weights)
        {
            Enabled = enabled;
            ReferenceOnly = reference;
            M1Layout = m1Layout;
            ArtEnabled = art;
            Weights = weights;
        }

        public static string RuntimeRoot => Application.isEditor ? S3WorldLoop.RuntimeRoot
            : Path.Combine(Application.streamingAssetsPath, BundledDirectory);

        public static S5WorldLaunch Read(string[] args)
        {
            var bundled = !Application.isEditor && Directory.Exists(RuntimeRoot);
            var enabled = bundled || Array.IndexOf(args, "-s5M2") >= 0;
            var reference = bundled ? File.Exists(Path.Combine(RuntimeRoot, ReferenceMarker))
                : Array.IndexOf(args, "-s5Reference") >= 0;
            var m1Layout = enabled && Array.IndexOf(args, "-s3QaExam") >= 0;
            var art = bundled && !reference || Array.IndexOf(args, "-s5ArtPreview") >= 0;
            var index = Array.IndexOf(args, "-s5Weights");
            var weights = !bundled && index >= 0 && index + 1 < args.Length ? args[index + 1] : null;
            return new S5WorldLaunch(enabled, reference, m1Layout, art, weights);
        }

        public static JObject Start(long seed, bool campaign = false) => new()
        {
            ["op"] = "start", ["seed"] = seed, ["ruleset"] = "m2",
            ["s5_campaign"] = campaign,
            ["m2_world"] = new JObject
            {
                ["geography"] = true, ["magic"] = new JObject(),
                ["player_sense"] = new JObject(), ["sea_weather"] = new JObject(),
                ["society"] = new JObject(),
            },
        };
    }
}
