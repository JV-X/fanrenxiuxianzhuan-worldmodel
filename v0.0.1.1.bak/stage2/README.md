# 第二阶段 · 本地参考模拟器与数据

本阶段生成创世模型 G 和动态模型 F 的监督数据，并给正式考题生成离线参考答案。所有命令在仓库根目录执行。数据生成依赖 NumPy；参考模拟、考题和中文用例使用 Python 标准库。示例采用 Python 3.12。

## 运行正式考题

```sh
python3 -B -m stage2.audit --output /tmp/worldmodel-reference-audit.json
python3 -B -m stage2.replay fire_across_rain-01 /tmp/worldmodel-fire-replay.json
python3 -B -m stage2.replay offscreen_300s-01 /tmp/worldmodel-visit-replay.json
```

[冻结清单](fixtures/formal_exam.json)固定 170 题的布局族、首测和后备种子、分支、检查点和容差。[参考验收报告](results/reference-audit.json)记录 60 道换新地图题、80 道新组合题和 30 道长程回访题，共 340 条参考分支。人工预期也进入审核，例如同一股火是否跨过雨区并触到两棵松，普通死亡是否错误触发专属事件。长程 JSON 默认保留检查点、逐秒快照和逐步可见性，`--full` 保留每步完整快照。

同题分支共用初态、种子和 24 Hz 世界时钟。长程脚本从松谷飞上山脊，在山脊转开镜头，保持标记对象离屏后返谷。参考视野根据位置、朝向、视角和距离计算。脚本航点、镜头和灵兽瞄准作为显式输入随回放保存。两条相遇使用水平 4 米、垂直 2 米的阈值；墨蛟专属事件和死亡状态同一步发布，播放启动记录按世界、实体和死亡步去重。

未来提交 G、F 成绩时，`stage2.exam` 读取按题号索引的参评记录。每题提供 G 的原始首测初态 `g_candidate`、可选的后备候选 `g_retries`，以及 `entries.simulator.branches.<分支>.actual` 和 `entries.g.branches.<分支>.actual`。评分器从冻结清单和候选初态重算合法性、动作与参考轨迹，再核对 F 自主推演的初态指纹、动作、快照和事件。正式组合还核对起点能否执行所需场景，例如跨雨区题需要两棵松分别处于有雨和无雨的区域，并且同一股狐火能扫到两棵松。

## 生成与读取训练数据

```sh
uv run --no-project --python 3.12 --with numpy python -B -m stage2.dataset /tmp/worldmodel-stage2-smoke --layouts 20 --workers 4
uv run --no-project --python 3.12 --with numpy python -B -m stage2.dataset /tmp/worldmodel-stage2-full --workers 6
uv run --no-project --python 3.12 --with numpy python -B -m stage2.dataset /tmp/worldmodel-stage2-full --replay layout-00000-light --replay-output /tmp/worldmodel-train-replay.json
```

生成器要求输出目录此前不存在。标准预算为 1,000 个短布局，每组 4 条分支、每条 720 步，另有三种离屏时长各 2 个布局，每个布局各有雨、干两条分支。同族布局和同起点全部分支归入同一集合。轨迹生成后扫描完整世界步和事件，排除形成四类正式留出组合的样本；训练集统计连续字段的均值、标准差和有效计数。

`manifest.json` 列出版本、布局索引、分片、样本和事件数、排除统计与数值字段的单位。每个布局单独保存一份地形和 G 条件。同一分片保存完整轨迹的 NumPy 数组、有效位、原始操作和事件。用 `read_layout` 读取创世条件与初态，用 `iter_trajectories` 或 `read_trajectory` 取 F 训练轨迹。调用 `track.step(i, history=4)` 分别取得模型输入和下一步监督。持续航点和瞄火命令从已执行的动作中恢复。动作遮蔽对照使用 `hide_actions=True`，历史、当前动作和持续命令都清空。

全量实测生成 1,006 个布局、4,012 条轨迹和 2,925,504 个世界步，逐片读回 252 个分片。机器上的数据在 `/Users/mac/code/fanrenxiuxianzhuan-worldmodel/assets/archive/stage2/data`，约 378 MB。[训练数据验收记录](results/dataset-audit.json)保存各集合计数、长程实测、文件摘要和留出检查。记录中的 `data_path` 保留验收当时的路径。归档目录仅存于本机，未纳入 Git。

## 中文真值与回归

[中文用例](language_cases.json)中有 22 条创世和 26 条游玩手写真值。绑定器记录提交时区域或准星和打开输入时的历史准星。快捷键取触发时的上下文。条件天气请求在实际命中锁定目标后的下一步执行。

模板另生成 24 条可复现输入。本机 Gemma 4 E4B IT 实测改写 48 条人工用例，48 条格式合格，其中 35 条通过逐条语义复核。未通过的 13 条涵盖时态、指代、范围、遗漏、条件和力度偏差。模型文件和服务版本见[文字评测复现说明](../docs/technical-design/benchmarks/复现说明.md)。[原始请求与回答](fixtures/language_rewrite_gemma.jsonl)和[逐条复核](fixtures/language_review_gemma.jsonl)随仓库保存。

```sh
python3 -B -m stage2.language_batch export --output /tmp/worldmodel-language-input.jsonl
python3 -B -m stage2.language_batch rewrite --input /tmp/worldmodel-language-input.jsonl \
  --limit 48 --model gemma-4-E4B_q4_0-it.gguf --output /tmp/worldmodel-language-rewrite.jsonl
python3 -B -m stage2.language_batch review --input stage2/fixtures/language_rewrite_gemma.jsonl \
  --decisions stage2/fixtures/language_review_gemma.jsonl --output /tmp/worldmodel-language-review.json
uv run --no-project --python 3.12 --with numpy python -B -m unittest discover -s stage2/tests -v
```

第二阶段参考回放通过 JSON 导出。现有 Godot 窗口播放松林原型的预录文件。通用场景的 Godot 播放与实时自由操控、正式 G/F 权重训练、全屏视频素材接入由后续阶段接续。
