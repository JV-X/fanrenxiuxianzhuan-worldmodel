using System;
using System.Collections.Generic;
using System.IO;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;
using UnityEngine.InputSystem;

namespace WorldModel
{
    internal sealed class ShortcutBindings
    {
        internal sealed class Binding
        {
            public Key Key { get; set; }
            public string Text { get; set; }
            public JArray Template { get; set; }
        }

        internal const int Version = 1;
        private static readonly HashSet<Key> Reserved = new()
        {
            Key.None, Key.Escape, Key.Enter, Key.NumpadEnter, Key.Tab, Key.Backspace, Key.Space,
            Key.W, Key.A, Key.S, Key.D, Key.LeftShift, Key.RightShift, Key.LeftCtrl, Key.RightCtrl,
            Key.LeftAlt, Key.RightAlt, Key.LeftMeta, Key.RightMeta, Key.CapsLock, Key.UpArrow,
            Key.DownArrow, Key.LeftArrow, Key.RightArrow
        };

        private readonly string path;
        public List<Binding> Items { get; private set; }
        public string LoadError { get; private set; }

        public ShortcutBindings(string path)
        {
            this.path = path;
            Items = Defaults();
            if (!File.Exists(path))
                return;
            try
            {
                JObject data = JObject.Parse(File.ReadAllText(path));
                if ((int?)data["version"] != Version)
                    throw new InvalidDataException("快捷键版本已变化，请重新绑定自定义指令");
                var found = data["bindings"]?.ToObject<List<Binding>>();
                if (found == null)
                    throw new InvalidDataException("快捷键文件缺少绑定");
                var keys = new HashSet<Key>();
                foreach (Binding binding in found)
                {
                    if (binding == null || !CanBind(binding.Key) || !keys.Add(binding.Key) || !Valid(binding.Template))
                        throw new InvalidDataException("快捷键文件包含无效模板或重复键位");
                }
                Items = found;
            }
            catch (Exception error) when (error is IOException or JsonException or ArgumentException)
            {
                LoadError = "已加载默认快捷键。 " + error.Message;
            }
        }

        public static bool CanBind(Key key) =>
            Enum.IsDefined(typeof(Key), key) && !Reserved.Contains(key) && ((int)key <= (int)Key.F12 || key.ToString().StartsWith("F", StringComparison.Ordinal));

        public static bool Valid(JArray template)
        {
            if (template == null || template.Count == 0 || template.Count > 8)
                return false;
            for (int index = 0; index < template.Count; index++)
            {
                if (template[index] is not JObject item)
                    return false;
                switch (item["kind"].Text())
                {
                    case "toggle_flight":
                        if (template.Count != 1) return false;
                        break;
                    case "cast":
                        if (!IsSpell(item["spell"].Text()) || item["target"].Text() != "aim"
                            || item["effort"].Number(-1) is <= 0 or > 1) return false;
                        break;
                    case "wait_for_hit":
                        int previous = (int)item["cast_index"].Number(-1);
                        if (previous < 0 || previous >= index || index == template.Count - 1
                            || template[previous]["kind"].Text() != "cast"
                            || template[previous]["spell"].Text() != item["spell"].Text()
                            || item["target"].Text() != "aim") return false;
                        break;
                    case "set_weather":
                        if (item["goal"].Text() is not ("rain" or "clear")
                            || item["scope"].Text() is not ("current" or "global")) return false;
                        break;
                    case "summon":
                        if (item["target"].Text() is not ("nangong-wan" or "mo-jiao")) return false;
                        break;
                    default:
                        return false;
                }
            }
            return true;
        }

        private static bool IsSpell(string spell) => spell is "sword_qi" or "lightning";

        public bool Taken(Key key, int editing) =>
            Items.Exists(binding => binding.Key == key && Items.IndexOf(binding) != editing);

        public void Apply(int index, Key key, string text, JArray template)
        {
            if (!CanBind(key) || Taken(key, index) || !Valid(template))
                throw new ArgumentException("请选择可用键位和有效指令");
            var next = new List<Binding>(Items);
            var entry = new Binding { Key = key, Text = text, Template = template };
            if (index < 0)
                next.Add(entry);
            else
                next[index] = entry;
            Save(next);
        }

        public void Remove(int index)
        {
            var next = new List<Binding>(Items);
            next.RemoveAt(index);
            Save(next);
        }

        public void Reset() => Save(Defaults());

        private void Save(List<Binding> items)
        {
            Directory.CreateDirectory(Path.GetDirectoryName(path));
            string temp = path + ".tmp";
            File.WriteAllText(temp, new JObject { ["version"] = Version, ["bindings"] = JArray.FromObject(items) }.ToString());
            if (File.Exists(path))
                File.Replace(temp, path, null);
            else
                File.Move(temp, path);
            Items = items;
        }

        private static List<Binding> Defaults() => new()
        {
            Entry(Key.Q, "发射剑气", "{'kind':'cast','spell':'sword_qi','target':'aim','effort':0.95}"),
            Entry(Key.E, "御剑飞行", "{'kind':'toggle_flight'}"),
            Entry(Key.R, "让这里下雨", "{'kind':'set_weather','scope':'current','goal':'rain'}"),
            Entry(Key.T, "收雨", "{'kind':'set_weather','scope':'current','goal':'clear'}"),
            Entry(Key.F, "引雷", "{'kind':'cast','spell':'lightning','target':'aim','effort':0.95}"),
            Entry(Key.Digit3, "召唤南宫婉", "{'kind':'summon','target':'nangong-wan'}"),
            Entry(Key.Digit4, "召唤墨蛟", "{'kind':'summon','target':'mo-jiao'}")
        };

        private static Binding Entry(Key key, string text, string template) =>
            new() { Key = key, Text = text, Template = new JArray(JObject.Parse(template)) };

        public static string KeyName(Key key) => (int)key >= (int)Key.Digit1 && (int)key <= (int)Key.Digit0
            ? key.ToString().Replace("Digit", "") : key == Key.None ? "未设置" : key.ToString();
    }
}
