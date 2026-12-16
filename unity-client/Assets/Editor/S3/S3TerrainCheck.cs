using System.IO;
using Newtonsoft.Json.Linq;
using UnityEngine;

namespace S3
{
    public static class S3TerrainCheck
    {
        public static void Run()
        {
            var root = Path.GetFullPath(Path.Combine(Application.dataPath, "../.."));
            using var bridge = S3WorldProcess.Open(root);
            var snapshot = Request(bridge, new JObject
            {
                ["op"] = "start", ["seed"] = 4611686020453509204L, ["active_radius"] = 1,
            })["snapshot"];
            var host = new GameObject("Terrain check");
            var material = new Material(Shader.Find("Hidden/InternalErrorShader"));
            try
            {
                using var stream = new S3ChunkStream(host.transform, material, material);
                stream.Sync(snapshot);
                S3BridgeCheck.Require(stream.Next() == Vector2Int.zero, "应优先装配脚下区块");
                var center = Add(bridge, stream, new Vector2Int(0, 0));
                var east = Add(bridge, stream, new Vector2Int(1, 0));
                Physics.SyncTransforms();
                var a = center.GetComponent<MeshCollider>();
                var b = east.GetComponent<MeshCollider>();
                for (var index = 0; index <= 32; index++)
                {
                    var row = index * 4;
                    var rayA = new Ray(new Vector3(127.999f, 1000, -row), Vector3.down);
                    var rayB = new Ray(new Vector3(128.001f, 1000, -row), Vector3.down);
                    if (index == 0 || index == 32)
                    {
                        rayA.origin += Vector3.back * (index == 0 ? .001f : -.001f);
                        rayB.origin += Vector3.back * (index == 0 ? .001f : -.001f);
                    }
                    var hitA = a.Raycast(rayA, out var first, 2000);
                    var hitB = b.Raycast(rayB, out var second, 2000);
                    S3BridgeCheck.Require(hitA && hitB && Mathf.Abs(first.point.y - second.point.y) < .01f,
                        "相邻区块碰撞边界存在缺口或高程跳变");
                }
                var dentRay = new Ray(new Vector3(32, 1000, -32), Vector3.down);
                S3BridgeCheck.Require(a.Raycast(dentRay, out var originalGround, 2000), "凹坑取样位置缺少地面");
                var dentHeight = originalGround.point.y - .36f;
                var dent = (JObject)snapshot.DeepClone();
                dent["terrain_edits"] = new JArray
                {
                    new JArray(new JArray(0, 0), new JArray { new JArray(8, 8, dentHeight) }),
                };
                stream.Sync(dent);
                Physics.SyncTransforms();
                S3BridgeCheck.Require(a.Raycast(dentRay, out var modifiedGround, 2000) &&
                    Mathf.Abs(modifiedGround.point.y - dentHeight) < .008f, "冲击后未刷新 Unity 地面碰撞");

                var moved = Request(bridge, new JObject { ["op"] = "teleport", ["position"] = new JArray(-576, 100, 64) })["snapshot"];
                stream.Sync(moved);
                S3BridgeCheck.Require(!center.activeSelf && !east.activeSelf, "卸载后仍有旧区块碰撞");
                var recycled = Add(bridge, stream, stream.Next().Value);
                S3BridgeCheck.Require(recycled == center || recycled == east, "地形对象未从池中复用");
                VerifyCamera(host.transform);
                VerifyShelterRoof(host.transform, snapshot);
                Debug.Log("S3_TERRAIN_PASS");
            }
            finally
            {
                Object.DestroyImmediate(host);
                Object.DestroyImmediate(material);
            }
        }

        static void VerifyShelterRoof(Transform parent, JToken snapshot)
        {
            var surface = new Material(Shader.Find("S3/Terrain"));
            try
            {
                using var views = new S3WorldViews(parent, Shader.Find("Universal Render Pipeline/Lit"), surface);
                views.Sync((JObject)snapshot);
                var ceiling = parent.Find("World views/0:0:shelter_roof:trial:12:17/Natural rock shelter/Continuous rock ceiling");
                S3BridgeCheck.Require(ceiling, "场景缺少连续岩顶");
                var mesh = ceiling.GetComponent<MeshFilter>().sharedMesh;
                var probe = ceiling.gameObject.AddComponent<MeshCollider>();
                probe.sharedMesh = mesh;
                var shelter = ceiling.parent.parent.GetComponent<BoxCollider>();
                Physics.SyncTransforms();
                var half = shelter.size * .5f;
                for (int z = -4; z <= 4; z++)
                for (int x = -4; x <= 4; x++)
                {
                    var point = ceiling.position + new Vector3(x * half.x * .245f, 2, z * half.z * .245f);
                    S3BridgeCheck.Require(probe.Raycast(new Ray(point, Vector3.down), out _, 4), "岩面未覆盖遮雨范围");
                }
                var corner = mesh.bounds.max;
                var outsideCorner = ceiling.position + new Vector3(corner.x - .1f, 2, corner.z - .1f);
                S3BridgeCheck.Require(!probe.Raycast(new Ray(outsideCorner, Vector3.down), out _, 4), "岩顶外沿仍为直角矩形");
            }
            finally { Object.DestroyImmediate(surface); }
        }

        static void VerifyCamera(Transform parent)
        {
            var camera = new GameObject("Camera probe").AddComponent<Camera>();
            camera.transform.SetParent(parent, false);
            var pivot = new Vector3(0, 310, 0);
            var rig = new S3FlightCamera(camera);
            rig.Follow(pivot, 1, true);
            var wall = new GameObject("Solid camera blocker");
            wall.transform.SetParent(parent, false);
            wall.transform.position = Vector3.Lerp(pivot + Vector3.up * .43f, camera.transform.position, .5f);
            wall.AddComponent<BoxCollider>().size = Vector3.one;
            var original = camera.transform.position;
            Physics.SyncTransforms();
            rig.Follow(pivot, 1, false);
            S3BridgeCheck.Require((camera.transform.position - pivot).sqrMagnitude < 9, "镜头未在实体墙前缩近");
            wall.SetActive(false);
            Physics.SyncTransforms();
            rig.Follow(pivot, 1, false);
            S3BridgeCheck.Require(Vector3.Distance(original, camera.transform.position) < .02f, "镜头避障后未恢复距离");
            var nearWall = new GameObject("Close camera blocker");
            nearWall.transform.SetParent(parent, false);
            nearWall.transform.SetPositionAndRotation(pivot + Vector3.up * .43f - camera.transform.forward * .9f,
                camera.transform.rotation);
            nearWall.AddComponent<BoxCollider>().size = new Vector3(1.5f, 1.4f, .2f);
            Physics.SyncTransforms();
            rig.Follow(pivot, 1, false);
            S3BridgeCheck.Require(Vector3.Distance(camera.transform.position, pivot) >= 1.2f,
                "镜头进入人物身体范围");
            S3BridgeCheck.Require(!Physics.CheckSphere(camera.transform.position, .2f, Physics.DefaultRaycastLayers,
                QueryTriggerInteraction.Ignore), "镜头落入墙内");
            nearWall.SetActive(false);
            Physics.SyncTransforms();
            rig.Follow(pivot, 1, true);
            var beforeZoom = Vector3.Distance(camera.transform.position, pivot + Vector3.up * .43f);
            rig.Rotate(Vector2.zero, 120);
            rig.Follow(pivot, 1, true);
            S3BridgeCheck.Require(Vector3.Distance(camera.transform.position, pivot + Vector3.up * .43f) < beforeZoom - .1f,
                "滚轮独立缩放没有生效");
            var far = camera.farClipPlane;
            var groundDirection = camera.transform.forward;
            foreach (var height in new[] { 35f, 115f, 500f, 2000f })
            {
                rig.Follow(pivot + Vector3.up * height, 1, true, height);
                var ray = camera.ViewportPointToRay(new Vector3(.5f, .5f, 0));
                var surface = new Plane(Vector3.up, pivot);
                S3BridgeCheck.Require(surface.Raycast(ray, out var along) && along < camera.farClipPlane &&
                    Vector3.Distance(ray.GetPoint(along), pivot) < 245f, "御剑默认镜头看不到已加载的脚下地形");
            }
            rig.Rotate(new Vector2(0, 800), 0);
            rig.Follow(pivot + Vector3.up * 2000f, 1, false, 2000f);
            S3BridgeCheck.Require(camera.transform.forward.y > 0, "高空俯视妨碍手动仰望");
            rig.Follow(pivot, 1, true);
            S3BridgeCheck.Require(Mathf.Approximately(camera.farClipPlane, far) &&
                Vector3.Angle(camera.transform.forward, groundDirection) < .1f, "落地后镜头未恢复");
        }

        static GameObject Add(S3WorldProcess bridge, S3ChunkStream stream, Vector2Int coord) =>
            stream.Add(Request(bridge, new JObject { ["op"] = "chunk_data", ["coord"] = new JArray(coord.x, coord.y) })["chunk"]);

        static JObject Request(S3WorldProcess bridge, JObject command)
        {
            var result = bridge.Send(command).GetAwaiter().GetResult();
            S3BridgeCheck.Require(result.Value<bool>("ok"), result.Value<string>("error"));
            return result;
        }
    }
}
