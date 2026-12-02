# 松林对照回放实施计划

> 执行时使用 superpowers:executing-plans 和 superpowers:test-driven-development。复跑命令与预期结果列在每个交付项中。

**目标**　在 Mac 上生成、检查并重播同一座山域的干湿松木对照。两遍共用地图、飞行、火流和目标树。

**架构**　Python 模拟器导出带版本的初态、动作、逐步快照和事件。Godot 用这些记录绘制地形、角色、雨、火和焦痕，允许暂停、拖动及在同一时刻切换两组。

**技术栈**　Python 标准库、Godot 4、GDScript。

**依据**　[世界数据与本机运行](../../technical-design/技术方案.md#世界数据与本机运行) · [首份松林回放](../../technical-design/modules/声画表现与试玩流畅度.md#文件回放与实时接入)

## 共用约定

- 坐标以米为单位，+Y 向上，+X 向东，−Z 向北。固定 24 Hz。
- 两组共享 `schema_version`、`world_id`、种子、地形、实体编号、初始状态及路线。第 2 秒只在雨后组开始局部落雨，第 8 秒两组均收雨，第 12 秒以相同条件喷火。
- 重点验收雨停后的湿度差、两组的实际受火与着火结果，以及越岭折返时的同一实体和焦痕。当前轨迹是本地参考模拟器产生的数据。
- 本目录起始没有 Git 元数据。工程和测试集中放在 `pine-replay/`。

## 1. 生成和核对数据

- [x] 在 `pine-replay/tests/test_simulate_replay.py` 通过真实 CLI 运行 `simulate_replay.py --output <path>`。测试同种子文件一致、两组都只有松谷可落雨、相同火流扫过相同树、干组起火、雨后组仍湿、越岭后原树保留焦痕。预期先因生成器缺失失败。
- [x] 在 `pine-replay/simulate_replay.py` 实现 `build_replay(seed: int) -> dict` 与 CLI。火流由灵狐喷火动作在统一位置和时间发起。湿度按步更新，累积受热达到阈值后才起火。焦痕一旦生成持续保留。
- [x] 从 `pine-replay/` 运行 `python3 -B -m unittest discover -s tests -v`，预期全部通过。运行 `python3 -B simulate_replay.py` 生成 `godot/data/pine_replay.json`。

## 2. Godot 回放与使用说明

- [x] 在 `pine-replay/godot/tests/test_replay.gd` 用 Godot 实际加载主场景，在相同推演步切换两组。检查雨幕、湿度渲染、灵狐火流、焦痕、镜头位置及重放复位，并验证回放加载失败有提示。预期先因回放工程缺失失败。
- [x] 实现 `godot/project.godot`、`godot/main.tscn`、回放控制 `godot/replay.gd` 、界面 `godot/replay_hud.gd`、记录校验 `godot/replay_record.gd` 和三维表现 `godot/mountain_view.gd`。用数据文件的状态显示地形、雨区、灵狐、目标松树和火。切换仅改变分支，保持回放步。暂停与拖动直接显示对应快照。
- [x] 使用 Godot 的无窗口运行方式验证加载、切换和视图节点，另以有窗口的渲染路径查看雨和火的代表帧。写 `pine-replay/README.md` 记录如何打开、比较及重新生成数据。

## 验证记录

- 4 项 Python 测试通过。交付 JSON 与默认种子重新生成的文件逐字节一致。
- Godot 4.7.2 集成测试通过，覆盖播放、暂停、重播、同帧切组、枝叶材质、焦痕和异常记录。
- M1 Max 正常入口启动通过，实机核对岭上降雨、同一股火流扫过干湿松木和折返后的干松焦痕。
