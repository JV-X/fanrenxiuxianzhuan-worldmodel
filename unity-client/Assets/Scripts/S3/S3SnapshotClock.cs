using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public static class S3Wire
    {
        public static Vector3 ToUnity(JToken vector) =>
            new(vector[0].Value<float>(), vector[1].Value<float>(), -vector[2].Value<float>());

        public static JArray ToWorld(Vector3 vector) => new(vector.x, vector.y, -vector.z);
    }

    public sealed class S3SnapshotClock
    {
        public JObject Latest { get; private set; }
        public long Tick => Latest?.Value<long>("tick") ?? -1;

        Vector3 fromPosition, toPosition;
        Vector3 fromWind, toWind;
        double receivedAt;
        double tickSeconds = 1.0 / 24;

        public void Accept(JToken snapshot, double now, bool reset)
        {
            var consecutive = !reset && snapshot.Value<long>("tick") == Tick + 1;
            fromPosition = consecutive ? SamplePosition(now) : S3Wire.ToUnity(snapshot["player"]["pos"]);
            fromWind = consecutive ? SampleWind(now) : S3Wire.ToUnity(snapshot["render"]["player"]["wind"]);
            toPosition = S3Wire.ToUnity(snapshot["player"]["pos"]);
            toWind = S3Wire.ToUnity(snapshot["render"]["player"]["wind"]);
            tickSeconds = 1.0 / snapshot.Value<int>("tick_rate");
            receivedAt = now;
            Latest = (JObject)snapshot;
        }

        public void RefreshMetadata(JObject snapshot)
        {
            if (Latest != null) Latest = snapshot;
        }

        float Phase(double now) => Mathf.Clamp01((float)((now - receivedAt) / tickSeconds));
        public Vector3 SamplePosition(double now) => Vector3.LerpUnclamped(fromPosition, toPosition, Phase(now));
        public Vector3 SampleWind(double now) => Vector3.LerpUnclamped(fromWind, toWind, Phase(now));
    }
}
