using UnityEngine;

namespace S3
{
    public sealed class S3FlightCamera
    {
        readonly Camera camera;
        readonly RaycastHit[] hits = new RaycastHit[32];
        float yaw = 215, pitch = 18, distance = 5.5f;

        public Vector3 Forward => Quaternion.Euler(0, yaw, 0) * Vector3.forward;

        public S3FlightCamera(Camera camera) => this.camera = camera;

        public void Rotate(Vector2 mouse, float scroll)
        {
            yaw += mouse.x * .16f;
            pitch = Mathf.Clamp(pitch - mouse.y * .12f, -12, 62);
            distance = Mathf.Clamp(distance - scroll * .005f, 2, 12);
        }

        public void Follow(Vector3 center, float dt, bool reset)
        {
            var pivot = center + Vector3.up * .43f;
            var view = Quaternion.Euler(pitch, yaw, 0) * Vector3.forward;
            var range = distance;
            var count = Physics.SphereCastNonAlloc(pivot, .23f, -view, hits, distance,
                Physics.DefaultRaycastLayers, QueryTriggerInteraction.Ignore);
            for (var index = 0; index < count; index++)
                if (hits[index].distance > 0) range = Mathf.Min(range, hits[index].distance - .12f);

            var previous = Vector3.Distance(pivot, camera.transform.position);
            // 进入狭窄区域时立即缩短，离开障碍后平滑拉远。
            var safe = Mathf.Max(.04f, range);
            var current = reset || safe < previous ? safe
                : Mathf.Lerp(previous, safe, 1 - Mathf.Exp(-9 * dt));
            camera.transform.SetPositionAndRotation(pivot - view * current, Quaternion.LookRotation(view));
        }
    }
}
