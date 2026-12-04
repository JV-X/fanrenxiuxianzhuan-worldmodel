using System;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace WorldModel
{
    internal static class WorldData
    {
        public const float SpellOriginHeight = 0.42f;

        public static Vector3 Point(this JToken value, Vector3 fallback = default)
        {
            if (value is not JArray { Count: 3 } coordinates)
                return fallback;
            return new Vector3((float)coordinates[0], (float)coordinates[1], -(float)coordinates[2]);
        }

        public static JArray ProtocolPoint(Vector3 value) => new(value.x, value.y, -value.z);

        public static float Number(this JToken value, float fallback = 0) =>
            value?.Type is JTokenType.Integer or JTokenType.Float ? (float)value : fallback;

        public static bool Flag(this JToken value, bool fallback = false) =>
            value?.Type == JTokenType.Boolean ? (bool)value : fallback;

        public static string Text(this JToken value, string fallback = "") =>
            value?.Type == JTokenType.String ? (string)value : fallback;

        public static string Region(string id) => id switch
        {
            "pine_valley" => "松谷",
            "wetland" => "溪潭",
            "ridge" => "石脊",
            _ => id
        };

        public static string Entity(string id) => id switch
        {
            "han-li" => "韩立",
            "fox-1" => "赤焰灵狐",
            "crow-1" => "离火鸦",
            "pine-1" => "松木",
            "pine-2" => "松木",
            "zi-ling" => "紫灵",
            "nangong-wan" => "南宫婉",
            "mo-jiao" => "墨蛟",
            _ => id
        };
    }
}
