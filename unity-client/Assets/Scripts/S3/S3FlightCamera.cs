using UnityEngine;

namespace S3
{
    public sealed class S3FlightCamera
    {
        readonly Camera camera;
        readonly RaycastHit[] hits = new RaycastHit[32];
        readonly int normalMask;
        readonly float restingFarPlane;
        float autoPitch;
        float? manualElevation;
        bool scripted;
        float yaw = 67, pitch = 14, distance = 5.5f;
        const float MinimumDistance = 1.35f;
        const float Radius = .23f;
        static readonly float[] SideAngles = { -35, 35, -70, 70, -110, 110, 180 };

        public Vector3 Forward => Quaternion.Euler(0, yaw, 0) * Vector3.forward;

        public S3FlightCamera(Camera camera)
        {
            this.camera = camera;
            normalMask = camera.cullingMask;
            restingFarPlane = camera.farClipPlane;
        }

        public void FaceDestination(Vector2 delta)
        {
            if (delta.sqrMagnitude > .01f)
                yaw = Mathf.Atan2(delta.x, -delta.y) * Mathf.Rad2Deg;
        }

        public void Rotate(Vector2 mouse, float scroll)
        {
            yaw += mouse.x * .16f;
            if (mouse.y != 0)
            {
                if (autoPitch > 1f || manualElevation.HasValue)
                    manualElevation = Mathf.Clamp((manualElevation ?? Mathf.Min(84f, pitch + autoPitch)) - mouse.y * .12f, -12, 84);
                else pitch = Mathf.Clamp(pitch - mouse.y * .12f, -12, 62);
            }
            distance = Mathf.Clamp(distance - scroll * .005f, 2, 12);
        }

        public void FrameExam(float targetYaw, float targetPitch, float targetDistance, float dt)
        {
            scripted = true;
            var blend = 1 - Mathf.Exp(-5 * dt);
            yaw = Mathf.LerpAngle(yaw, targetYaw, blend);
            pitch = Mathf.Lerp(pitch, targetPitch, blend);
            distance = Mathf.Lerp(distance, targetDistance, blend);
        }

        float ClearRange(Vector3 pivot, Vector3 direction)
        {
            var range = distance;
            var count = Physics.SphereCastNonAlloc(pivot, Radius, -direction, hits, distance,
                Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore);
            for (var index = 0; index < count; index++)
                range = Mathf.Min(range, Mathf.Max(0, hits[index].distance - .12f));
            if (Physics.CheckSphere(pivot - direction * range, Radius, Physics.DefaultRaycastLayers,
                QueryTriggerInteraction.Ignore)) return 0;
            return range;
        }

        public void Follow(Vector3 center, float dt, bool reset, float clearance = 0)
        {
            // 高空只抬高默认俯视角，继续保留玩家的转镜输入，验收镜头按指定角度执行。
            var angle = Mathf.Atan2(clearance, 156f) * Mathf.Rad2Deg;
            if (reset || scripted || clearance < 12f) manualElevation = null;
            var targetPitch = scripted ? 0 : manualElevation.HasValue
                ? manualElevation.Value - pitch : Mathf.Clamp(angle - 10f, 0, 70f);
            autoPitch = reset || scripted ? targetPitch : Mathf.Lerp(autoPitch, targetPitch, 1 - Mathf.Exp(-3f * dt));
            scripted = false;
            var elevation = Mathf.Min(84f, pitch + autoPitch);
            var far = Mathf.Max(restingFarPlane, clearance + 320f);
            if (Mathf.Abs(camera.farClipPlane - far) > 1f) camera.farClipPlane = far;
            var pivot = center + Vector3.up * .43f;
            var view = Quaternion.Euler(elevation, yaw, 0) * Vector3.forward;
            var range = ClearRange(pivot, view);
            if (range < MinimumDistance)
            {
                foreach (var offset in SideAngles)
                {
                    var candidate = Quaternion.Euler(elevation, yaw + offset, 0) * Vector3.forward;
                    var available = ClearRange(pivot, candidate);
                    if (available <= range) continue;
                    range = available;
                    view = candidate;
                    if (range >= MinimumDistance) break;
                }
            }

            // 封闭角落内无第三人称观察空间时隐藏本地角色，保留头部视角。
            bool headView = range < MinimumDistance;
            camera.cullingMask = headView ? normalMask & ~(1 << 2) : normalMask;
            if (headView)
            {
                camera.transform.SetPositionAndRotation(pivot - view * range, Quaternion.LookRotation(view));
                return;
            }

            var previous = Vector3.Distance(pivot, camera.transform.position);
            // 进入狭窄区域时立即缩短，离开障碍后平滑拉远。
            var safe = range;
            var current = reset || safe < previous ? safe
                : Mathf.Lerp(previous, safe, 1 - Mathf.Exp(-9 * dt));
            current = Mathf.Clamp(current, MinimumDistance, safe);
            camera.transform.SetPositionAndRotation(pivot - view * current, Quaternion.LookRotation(view));
        }
    }
}
