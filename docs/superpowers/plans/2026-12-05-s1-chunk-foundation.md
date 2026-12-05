# S1 区块底座首轮实施计划

> 执行使用 `superpowers:executing-plans` 和 `superpowers:test-driven-development`，由同一轮交付完成实现、复核和推送。

**目标**　用横跨原点的四块自然试验地形，验证相反方向进入、河道与道路拼接、四角一致、卸载重进与存档重载。

**设计**　水平地块边长 128 米，4 米网格。共享边由世界种子、生成器版本和规范边坐标决定，交会点由世界格点坐标决定。首版在一行设置可复现的河道，在相邻一行设置可复现的道路。存档记录世界身份和玩家位置，地形和初始物体按需重建。

**工具**　Python 3.12、NumPy、uv、unittest。

**依据**　[S1 子规划](../../plans/S1-M1无限区块与参考模拟器子规划.md)与 [M1 规则规格书](../../../M1自然物理与无限世界规则规格书.md)中的 `R01-01`。

## 约束

- 高程以 `33 × 33` 顶点表示 `32 × 32` 个地表格，水深以 `32 × 32` 格心表示。数组以行表示 `z`，列表示 `x`。
- 边上的河道与道路以同一坐标方向表示。位置恰在分界线上时，归入东侧或北侧，负坐标向下取整。
- 本轮试验场景归入开发集合。种子地址采用训练、开发、冻结三组分配，正式题布局族留待命题。
- 存档格式有独立版本。未知版本应明确报错。保存采用同目录临时文件替换，避免写到一半破坏旧档。
- 地图继续扩展和压力验收在后续阶段展开。所有素材留在忽略目录，旧版归档仅供查阅。

## 文件职责

- `worldmodel/schema/units.py` 定义米制网格与坐标映射，`worldmodel/schema/world_state.py` 定义世界标识、地形和初始物体。
- `worldmodel/chunks/boundary.py` 生成共享边及交点，`worldmodel/chunks/generator_ref.py` 生成内部地形、河道、道路和初始物体。
- `worldmodel/chunks/manager.py` 提供按需加载、卸载与存读档。
- `worldmodel/exams/seeds.py` 分配三组互斥种子。
- `worldmodel/tests/` 放置首轮开发用例。

## 首轮交付

- [x] 先编写相反方向进入、四块相拼、负坐标临界取整、同种子跨进程复现、种子隔离和存档往返测试。新工程缺少对应实现时先观察失败。
- [x] 实现 `chunk_at(x, z)`、`WorldKey(seed, generator_version)` 和 `generate_chunk(world, coord)`。对比相邻高程数组并检查河道和道路两侧端点。四块的同一角点精确一致。
- [x] 实现 `ChunkManager(world)`、`visit(position)`、`unload(coord)`、`current_chunk`、`save(path)` 和 `ChunkManager.load(path)`。验证卸载后地形、初始实体重新建立，读档恢复玩家位置，未知版本与不完整数据被拒绝。
- [x] 运行 `uv run --locked --python 3.12 python -m unittest discover -s worldmodel/tests -v`，核查测试结果和 Git 差异，通过后提交与推送。

## 首轮结果

- 四块试验地形取 `(-1, -1)`、`(0, -1)`、`(-1, 0)`、`(0, 0)`。南排连河道，北排连道路。当前水域只提供初始水深，河流物理与大范围水系留到后续实现。
- 存档记录格式版本、生成器版本、世界种子和玩家位置。地形、河道、道路和初始物体由加载流程按需重建，永久改动账本待后续接入。
- 新版开发测试运行方式为 `uv run --locked --python 3.12 python -m unittest discover -s worldmodel/tests -v`。本轮通过 8 项，覆盖坐标原点、相反路线、跨块接缝、跨进程复现、坏档拒绝和种子分配。
- 后续需要完成活跃窗口与碰撞体预加载，并执行 `55 m/s` 跨 10 块后掉头急降验收。正式冻结考题还需要按布局族与种子独立划分。
