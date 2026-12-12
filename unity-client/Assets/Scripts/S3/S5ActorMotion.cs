using UnityEngine;

namespace S3
{
    sealed class S5ActorMotion
    {
        readonly Animator animator;
        float previousHealth = float.NaN;
        long hitUntil;

        public string Pose { get; private set; }

        public S5ActorMotion(Animator animator) => this.animator = animator;

        public void Apply(float speed, string stance, float health, long tick, string intent = null, bool frozen = false)
        {
            if (health < previousHealth || health <= 0f && float.IsNaN(previousHealth)) hitUntil = tick + 16;
            previousHealth = health;
            var hit = tick < hitUntil || health <= 0;
            var attack = intent is "strike" or "cast";
            var next = animator.isHuman
                ? hit ? "hit-reaction" : attack ? "sword-swing" : stance == "airborne" ? "jump"
                    : speed >= 3.2f ? "run" : speed >= .22f ? "walk" : "idle"
                : hit ? "hit" : intent == "turn" ? "turn" : "run";
            if (Pose != next && animator.HasState(0, Animator.StringToHash("Base Layer." + next)))
            {
                animator.CrossFadeInFixedTime(next, .08f);
                Pose = next;
            }
            var restingBeast = !animator.isHuman && !hit && !attack && intent != "turn" && speed < .22f;
            animator.speed = frozen || restingBeast || health <= 0f && tick >= hitUntil ? 0f : 1f;
        }
    }
}
