# 完整世界神经网络 F

## 同步受火、伤势与燃烧

第 5 版保留图网络的创世后状态推演、术法判断和剧情预测。它在同一份 Safetensors 权重中增加从轨迹拟合的局部响应。运行时先提交动作、天气、位置和火流的实际范围，然后用当步的接触更新受火量、伤势和松木热量。起火与熄火从持续燃烧状态发布。航点按动作指定的速度推进，自由飞行的加速和灵兽恢复速度从离线轨迹拟合。运行时复用几何与事件协议，训练参考模拟器单独生成监督。

局部响应训练使用 115 个开局。专门的穿火训练含离火鸦和火狐接触各 6 次。6 条回访分支包含 6 次起火、3 次熄火。另外从 3 个独立开局提取 936 条临界温度记录，拟合不同湿度下的起火边界。

旧清单双入口通过 169/170，新冻结清单双入口通过 168/170，关键错误均为零。新清单的参考入口通过 170/170，G 入口通过 168/170。两道失分分别来自 G 开局下额外发生的墨蛟相遇晚两步，以及 G 开局的标记灵狐在参考推演和模型推演中均越出指定巡逻区域。独立开发的 12 条回访分支全通过，剑气开发对照仍有 4 次把落空判为命中。270 项测试及本机试玩服务的开局、降雨、召唤和连续 240 步均通过。默认试玩使用规则 F。

[权重](results/neural-effects/world_f.safetensors) · [训练记录](results/neural-effects/effects-training.json) · [旧题复测](results/neural-effects/regression.json) · [新题验收](results/neural-effects/formal-assessment.json) · [独立开发回放](results/neural-effects/development.json) · [新题清单](../stage2/fixtures/effects_release_exam.json)

可用下列命令复现局部训练和新题验收。命令从仓库根目录运行，输出位置须尚未存在。

```sh
uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage4.neural_effects_train \
  stage4/results/neural-consistent-patrol/world_f.safetensors /tmp/worldmodel-neural-effects \
  --exam stage2/fixtures/effects_final_exam.json \
  --exam-sha256 1962abf195c3e77573bf7eb938183d518dbe2b7f97d0b91de26e01f60e114cc2

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy --with safetensors \
  python -B -m stage4.neural_world_eval \
  /tmp/worldmodel-neural-effects/world_f.safetensors /tmp/worldmodel-effects-exam.json \
  --formal stage3/results/v2/genesis_g.safetensors --portable --workers 8 --leakage-check-passed \
  --exam stage2/fixtures/effects_release_exam.json \
  --exam-sha256 ae0ccc04470424d26dd6cc768020be986f196719884658d91ca7e264620fcfd4
```

## 状态一致性与回访复验

本轮沿用同一个动作条件实体图网络。训练把模型已经走到的状态、当前动作和持续航点交给参考模拟器，离线补出下一步标签。松木湿度读本地天气，航点移动预测速度比例，普通死亡和相遇致死用同一个分类头。灵兽进入、退出喷火阶段时提交相应的火流事件。试玩依然每步加载上一帧预测，通过 `WorldSession` 提交状态和事件。

- 单步训练覆盖 301 个开局，共 163,643 个样本。训练 22 轮，保存第 16 轮，权重有 165,873 个参数。
- 连续反馈在 8、24、120 步窗口分别采得 3,704、10,080、35,472 条状态转移。用 58 个开发分支的前 10 秒比较分组代理误差。24 步候选入选，最差组误差从 101.14 降至 12.04，组均值从 32.25 降至 8.58，有关键事件错误的分支保持在 5 个。120 步候选因松木和召唤分组相对单步基线退化被淘汰。30、120、300 秒的完整回访另行复核。
- 巡逻试验在独立参考轨迹上拟合 4 只灵兽的受伤减速比例和切换阶段的阈值，得到 165,883 个参数的权重。在 6 条火流开发分支中，24 次喷火起点和 24 次结束都与参考对象和世界步一致。46 条有整分支评分的开发分支中，上轮候选通过 9 条，24 步反馈版通过 3 条，巡逻校准版通过 4 条。两个新版的 12 条完整回访分支全部未过，韩立位置检查点平均误差均为 9.41 米，上轮候选为 4.29 米。回访还出现参考中没有的起火、熄火和死亡。巡逻试验保留为对照，试玩默认使用规则 F。

冻结题沿用原评分版本和容差，使用新布局族和种子。逐一核对单步训练、调参、反馈训练和巡逻校准记录，布局族及主备种子均与新题无交集。170 题全部评分，G 首次生成的初态均静态合法。

| 神经网络权重 | 参考开局 | G 开局 | 双入口均通过 | 有关键错误的题 |
| --- | ---: | ---: | ---: | ---: |
| 上轮候选在同题复测 | 0/170 | 0/170 | 0/170 | 65 |
| 24 步反馈 | 40/170 | 40/170 | 40/170 | 30 |
| 加入巡逻校准 | 40/170 | 40/170 | 40/170 | 30 |

溪潭三方相遇和紫灵越岭两组各通过 20/20。三个新地图组、离火鸦雨后喷火组和狐火跨雨组各为 0/20。三个回访组各为 0/10，共 30 题记为关键错误。短组的发布线为每组至少 18/20，回访为每组至少 9/10，关键错误须为零。

独立干松对照中，在参考状态上预测第 45 步热量为 1.072，参考为 1.056。连续推演到同一步只达到 0.021。参考模拟器从模型第 44 步的状态出发，下一步可达 0.086。火流已经启动，仍存在热量积累不足，导致漏报干松起火。长回访中又出现反复起火和熄火。雨势与湿度的改善暂未传导到燃烧过程。

本机分别加载两份权重，通过 G 开局、降雨、召唤和连续 240 步的试玩协议检查。逐步发送 JSON 并等待回复，24 步反馈版总用时 0.457 秒，单步第 99 百分位为 2.37 毫秒。巡逻校准版总用时 0.431 秒，单步第 99 百分位为 2.29 毫秒。四套测试共 262 项通过。此次计时覆盖 Python 试玩服务，macOS 和 Windows 的完整操作验收仍待达标权重。

[单步训练记录](results/neural-consistent-single/training.json) · [反馈训练记录](results/neural-consistent/rollout-training.json) · [反馈权重](results/neural-consistent/world_f.safetensors) · [反馈开发评测](results/neural-consistent/development.json) · [反馈冻结评测](results/neural-consistent/formal-assessment.json)

[巡逻校准记录](results/neural-consistent-patrol/patrol-calibration.json) · [巡逻权重](results/neural-consistent-patrol/world_f.safetensors) · [开发长程复验](results/neural-consistent-patrol/development.json) · [巡逻冻结评测](results/neural-consistent-patrol/formal-assessment.json) · [新冻结清单](../stage2/fixtures/consistent_state_exam.json)

[上轮权重开发对照](results/neural-consistent-patrol/previous-development.json) · [上轮权重同题复测](results/neural-consistent-patrol/previous-formal-assessment.json)

在仓库根目录运行下列命令，可从已训练的单步权重重跑反馈训练、巡逻校准和冻结评测。评测报告的退出码为 1 时，查看逐题报告和验收结果。复跑反馈训练使用工作区中的最新关键事件评分。

```sh
exam=stage2/fixtures/consistent_state_exam.json
exam_sha=17b47f7537e8e9fc7ec481d7576fee768c4272aeeffc765b7965c063899898ca
uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage4.neural_world_rollout \
  stage4/results/neural-consistent-single/world_f.safetensors /tmp/worldmodel-consistent \
  --exam "$exam" --exam-sha256 "$exam_sha"

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage4.neural_patrol_calibrate \
  /tmp/worldmodel-consistent/world_f.safetensors /tmp/worldmodel-consistent-patrol \
  --exam "$exam" --exam-sha256 "$exam_sha"

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy --with safetensors \
  python -B -m stage4.neural_world_eval \
  /tmp/worldmodel-consistent/world_f.safetensors /tmp/worldmodel-consistent-exam.json \
  --formal stage3/results/v2/genesis_g.safetensors --portable --workers 8 \
  --exam "$exam" --exam-sha256 "$exam_sha" --leakage-check-passed
```

## 替换候选

新版的局部天气预测只读取区域状态和指令目标。涨落步幅来自训练权重，雨史由每步实际雨强累计。天气制样同时保留指令即时触发、途中触发和多次改目标的分支。移动按模型预测速度积分，航点决定运动方向，运行时校验路线和速度边界。连续训练使用 8、24、120 步的自回归样本。开发集以关键事件错误数、最差分组误差、各组平均误差的顺序选权重。

[补样单步训练记录](results/neural-scene-single/training.json) · [闭环训练记录](results/neural-scene/rollout-training.json) · [场景提示开发对照](results/neural-replacement/genesis-comparison.json) · [替换实施计划](../docs/superpowers/plans/2026-12-03-neural-world-replacement.md)

新冻结清单在新布局族和种子上逐题检查参考轨迹。该清单包含 170 个起点，其中 110 个向 G 提供显式场景名。训练和调参记录保存使用的布局族和种子。候选使用 NumPy 实现和同一份 Safetensors 权重。单独构建候选包可给 `scripts/build-unity.sh` 设置 `WORLDMODEL_NEURAL_WEIGHTS`，并设置独立的 `WORLDMODEL_BUILD_ROOT`。随包服务检查权重的 SHA-256 和张量形状，再运行相同的逐步推演接口。

- 从 301 个训练开局提取 163,643 条单步样本，再采集 8、24、120 步的自回归窗口。最终选择 8 步窗口权重，共 165,569 个参数。29 个开发分支中关键事件错误从 8 个分支减至 1 个，平均分组误差从 12.18 升至 19.36。选权重时按预定顺序优先比较关键事件正确性。120 步候选在这批开发场景中退化。
- 三个区域分别在开局和途中施雨，均得到首步约 0.01876、施雨一秒约 0.45018、约 1.33 秒到 0.60 的雨势。独立开发评测中天气通过 6/8、召唤通过 3/8。已有评分器覆盖的 46 个分支总体通过 9 个。
- NumPy 发行后端完成全部 170 题，双入口整题通过数为 0，66 题发生关键错误，0 次模型推演异常。G 首采静态合法 170 题，由其开局运行的离线参考均可执行。F 的首个错误主要是事件对象、类型、时间及死因，共 119 题。松木湿度和角色位置仍有偏差。
- macOS 和 Windows 候选包已构建。macOS 进程通过按键飞行检查，召唤对象落在镜头外，试玩检查退出码为 1。Windows 已产出文件，Parallels 服务连接失败，Windows 运行验证待完成。候选发布条件尚未达到。

[候选权重](results/neural-scene/world_f.safetensors) · [新冻结清单](../stage2/fixtures/replacement_scene_exam.json) · [独立开发报告](results/neural-scene/development.json) · [170 题逐题报告](results/neural-scene/formal-assessment.json)

F 使用动作条件实体图网络，在 24 Hz 的世界时钟下预测下一步。19 个节点表示 10 个实体、3 个天气区域、4 条潜在火流和 2 棵松木各自的烟团。两层图注意力汇总其他节点的信息，然后预测状态增量、状态标记、阶段、剑气及雷击结果、召唤和相遇。烟雾按源聚合，模型预测平均位置、密度和粒子数。

程序解析动作声明，提供目标、地形、射线和时间特征，并将预测提交为快照和事件。连续推演的下一步使用上一份预测快照。现有按键、条件文字指令和播片消费者复用相同的世界协议。

## 训练产物

MLX 在本机 GPU 上用 135,676 个训练样本和 28,907 个调参样本训练 32 轮，以调参损失选出第 29 轮。权重共有 165,558 个参数。训练样本来自 269 个初态和 737 条参考分支，包含御剑、灵兽、干湿松、天气和雷雨、攻击、召唤、摘纱、相遇和 30、120、300 秒的离屏回访。训练与调参按布局族隔离，制样扫描排除了一条落入冻结组合的参考轨迹。

[可重载权重](results/neural-full/world_f.safetensors) · [训练曲线和样本记录](results/neural-full/training.json)

训练按单步状态与事件监督。在速度、受火和天气等连续字段加入轻微扰动，目标仍是参考下一帧。连续反馈用于评测。

## 验收成绩

独立评测覆盖 62 条分支。已有逐分支评分器打分的 46 条分支中，通过 4 条，屏蔽操作的短分支通过 3 条。16 条剑气分支单独报告事件，其中 8 次参考命中都在正确时刻命中正确实体，另有 1 次误命中。召唤组的 10 次参考到场均正确发布。30、120、300 秒回访组各有 4 条分支，整体的韩立位置检查点平均误差约 16.88 米。干湿松对照漏报 2 次起火，墨蛟相遇对照漏报 2 次相遇。

170 道冻结题全部完成双入口评测，通过 0 道，70 道记录关键事件错误，模型推演无运行时异常。此权重用于本机训练和推演实验。Unity 发行入口使用规则版权重，神经网络候选可通过本机 Python 试玩进程指定权重加载。

[独立开发评测](results/neural-full/development.json) · [冻结逐题验收](results/neural-full/formal-assessment.json)

## 本机复现

以下命令从仓库根目录运行，训练输出目录此前须不存在。

```sh
uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage4.neural_world_train /tmp/worldmodel-neural-train \
  --count 20 --combat 64 --dev 4 --epochs 32 --workers 8 --long-count 3

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage4.neural_world_eval /tmp/worldmodel-neural-train/world_f.safetensors \
  /tmp/worldmodel-neural-dev.json --count 2 --long

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage4.neural_world_eval /tmp/worldmodel-neural-train/world_f.safetensors \
  /tmp/worldmodel-neural-exam.json --formal stage3/results/v2/genesis_g.safetensors \
  --leakage-check-passed --workers 8
```

使用本机的 Python 试玩进程验证 G 和 F 接续。返回行依次包含初态、第一步天气和第二步召唤的结果。

```sh
printf '%s\n' \
  '{"id":1,"op":"start","seed":37,"conditions":{"spawn_region":"pine_valley"}}' \
  '{"id":2,"op":"step","actions":[{"kind":"set_weather","scope":"global","goal":"rain"}]}' \
  '{"id":3,"op":"step","actions":[{"kind":"summon","target":"nangong-wan"}]}' |
  uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy --with safetensors \
    python -B -m runtime.unity_service --neural-weights stage4/results/neural-full/world_f.safetensors
```
