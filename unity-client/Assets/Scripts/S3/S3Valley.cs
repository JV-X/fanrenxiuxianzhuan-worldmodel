using UnityEngine;

namespace S3
{
    public sealed partial class S3Game
    {
        bool valleyOpened;
        float valleyIntro;
        GUIStyle valleyTitle, valleyCaption;
        Transform valleyCompanion;

        void ReleaseValley()
        {
            valleyOpened = false;
            valleyIntro = 0;
            valleyCompanion = null;
        }

        void UpdateValley()
        {
            if (!Cultivation || qa != null || campaignQa != null || !m2.ArtEnabled) return;
            if (!valleyOpened)
            {
                // 首个就绪帧对准药庐与两侧山崖。读档、传送和玩家转镜均不重置视角。
                valleyOpened = true;
                var start = S3Wire.ToUnity(loop.Clock.Latest["player"]["pos"]);
                if (Mathf.Abs(start.x - 64) > 3 || Mathf.Abs(start.z + 64) > 3) return;
                cameraRig.FrameExam(10, 8, 5.5f, 4f);
                valleyIntro = 9;
            }
            else if (reposition) valleyIntro = 0;
            if (valleyIntro <= 0 || panel) return;
            valleyIntro -= Time.unscaledDeltaTime;
            // 只标记真实生成的同伴，无模型时不在固定坐标悬空画名字。
            if (!valleyCompanion)
                valleyCompanion = transform.Find("M2 生态角色/m2:story:core-li-feiyu");
        }

        void DrawValley()
        {
            if (senseRows.Count > 0 && Time.unscaledTime < senseUntil || valleyIntro <= 0 || Event.current.type != EventType.Repaint) return;
            valleyTitle ??= new GUIStyle(title)
            {
                fontSize = 23, alignment = TextAnchor.MiddleCenter, wordWrap = false,
                normal = { textColor = new Color32(245, 218, 157, 255) }
            };
            valleyCaption ??= new GUIStyle(body)
            {
                fontSize = 14, alignment = TextAnchor.MiddleCenter, wordWrap = false,
                normal = { textColor = new Color32(227, 237, 219, 255) }
            };
            var previous = GUI.color;
            var width = Screen.width / GUI.matrix.m00;
            var left = 20;
            var alpha = Mathf.Clamp01(valleyIntro);
            GUI.color = new Color(.04f, .1f, .12f, .86f * alpha);
            GUI.DrawTexture(new Rect(left, 158, 238, 60), Texture2D.whiteTexture);
            GUI.color = new Color(1, 1, 1, alpha);
            GUI.Label(new Rect(left, 160, 238, 31), "神 手 谷", valleyTitle);
            GUI.Label(new Rect(left, 190, 238, 22), "七玄门药庐  ·  向东出谷寻灵眼", valleyCaption);
            if (valleyCompanion && valleyCompanion.gameObject.activeInHierarchy)
            {
                var head = valleyCompanion.position + Vector3.up * 2;
                var point = sceneCamera.WorldToScreenPoint(head);
                var x = point.x / GUI.matrix.m00;
                var y = (Screen.height - point.y) / GUI.matrix.m11;
                if (point.z > 0 && point.z < 35 && y > 105 && (y > 184 || x > 378)
                    && x > 34 && x < width - 254 && !Physics.Linecast(sceneCamera.transform.position, head,
                        Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore))
                {
                    var rect = new Rect(x - 33, y - 23, 66, 23);
                    GUI.color = new Color(.04f, .1f, .12f, .76f * alpha);
                    GUI.DrawTexture(rect, Texture2D.whiteTexture);
                    GUI.color = new Color(1, 1, 1, alpha);
                    GUI.Label(rect, "厉飞雨", valleyCaption);
                }
            }
            GUI.color = previous;
        }
    }
}
