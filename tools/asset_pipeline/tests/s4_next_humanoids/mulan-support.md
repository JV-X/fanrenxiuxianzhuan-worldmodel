# 毕神师与窟耀 V4 动作复跑

两件各用 `characters.json` 固定的 V4 GLB。现有倒地碰撞只认每个顶点带动最多的骨骼，两件穿长袍的角色没有这类大腿样本，首轮的前、后斜均在第 290 帧中断。`mulan-support.patch` 在这两件独立工程中，仅为样本不足的大腿补取影响权重至少为 15% 的布面顶点。两件 GLB 均沿用原指纹。

在仓库根目录执行。将 `S4_CHARACTER` 改为 `ku-yao` 即可复跑窟耀。当前缀已经用过时，替换为新的回执目录名。

```bash
export S4_CHARACTER=bi-shen-shi
tests=tools/asset_pipeline/tests/s4_next_humanoids
"$tests/run.sh" build
"$tests/run.sh" play review-front -s4GameFrontView
"$tests/run.sh" play review-rear
```

macOS 锁屏时，已构建的独立包可用系统启动器后台取证。以下命令用同一个角色变量，每次另建前、后斜回执。严格检查失败时，`summary.json` 仍会留存动作数值。

```bash
tests="$PWD/tools/asset_pipeline/tests/s4_next_humanoids"
role=$(jq -er --arg id "$S4_CHARACTER" '.[$id].folder' "$tests/characters.json")
gameplay=$(jq -er --arg id "$S4_CHARACTER" '.[$id].gameplay' "$tests/characters.json")
game="$PWD/assets/production/$role/$gameplay"
python_bin="${PYTHON_BIN:-$PWD/.venv/bin/python}"
run_id=$(date +%Y%m%d-%H%M%S)

for angle in front rear; do
    out="$game/$run_id-$angle"
    mkdir "$out" && mkdir "$out/frames" || exit 1
    set --
    if [ "$angle" = front ]; then
        set -- -s4GameFrontView
    fi
    /usr/bin/open -g -j -n -W -a "$game/S4NextHumanoidGame.app" --args \
        -force-metal -job-worker-count 2 -screen-fullscreen 0 -screen-width 1280 -screen-height 720 \
        -logFile "$out/player.log" -s4GameOutput "$out" "$@" || exit 1
    ffmpeg -nostdin -hide_banner -loglevel error -threads 1 -framerate 30 -i "$out/frames/%04d.jpg" \
        -c:v libx264 -threads 1 -crf 18 -pix_fmt yuv420p -movflags +faststart "$out/gameplay.mp4"
    "$python_bin" "$tests/summarize.py" "$out"
done
```

两件各自的 `gameplay-check-local-v4-support-fit/visual-review.json` 记录动作结论。`summary.json` 的通过项覆盖速度、落地、挡板、命中和倒地接触。第 109、111 帧的袖面硬折以及第 345、359 帧的倒地袍面卷折仍需视觉签收，当前两件完整动作关卡 B 拒收。
