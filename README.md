# 凡人修仙传世界模型 · v0.2.0 互动版

在 Unity 6 的山海世界里扮演韩立，从神手谷一路修炼到元婴，御剑跨海，闯虚天殿。自研的 **2370 万参数世界模型**参与推演五行术法、物体运动和生灵行为。试试用火术点燃松木，再用水术灭火，观察火焰、白汽和木材状态的变化。

**[下载 Windows x64](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.2.0/FanrenWorld-v0.2.0-Windows-x64.zip)**　·　**[下载 macOS Apple 芯片版](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.2.0/FanrenWorld-v0.2.0-macOS-arm64.zip)**　·　[发布说明](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/tag/v0.2.0)　·　[键位一览](#键位一览)

![虚天殿内殿，虚天鼎悬于乾蓝冰焰上方](docs/images/xutian-cauldron.jpg)

*虚天殿内殿 · 乾蓝冰焰与虚天鼎*

## 下载试玩（v0.2.0 离线版）

前往 [GitHub Release v0.2.0](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/tag/v0.2.0) 下载对应系统的离线压缩包。试玩包已完整内置 **Python 3.12 运行环境、6 簇正式世界模型权重（47.4 MB）与全套 202 集 3D 资产**，无需配置环境，解压即可离线游玩（默认 `1920×1080` 窗口启动）。

| 平台 | 下载链接 | 打开方式 |
| :--- | :--- | :--- |
| **Windows x64** | [FanrenWorld-v0.2.0-Windows-x64.zip](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.2.0/FanrenWorld-v0.2.0-Windows-x64.zip) | 完整解压压缩包（保留同目录下的 `FanrenWorld_Data` 与所有 DLL），双击运行 `FanrenWorld.exe`。 |
| **macOS Apple 芯片** | [FanrenWorld-v0.2.0-macOS-arm64.zip](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.2.0/FanrenWorld-v0.2.0-macOS-arm64.zip) | 完整解压后双击打开 `凡人修仙世界.app`。应用采用临时签名，尚未做 Apple 公证。 |
| **校验清单** | [SHA256SUMS](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.2.0/SHA256SUMS) | 可用于核对压缩包下载完整性。 |

> **macOS 首次打开提示说明**：如果系统提示「无法验证开发者」，可在确认下载来源后，参考 [Apple 官方说明](https://support.apple.com/zh-cn/102445) 在「系统设置 → 隐私与安全性」中点击「仍要打开」。  
> **Windows 首次运行说明**：如果 Windows Defender SmartScreen 弹出未签名提示，点击「更多信息 → 仍要运行」即可。请勿直接在压缩包预览窗口中双击运行，务必先完整解压。

---

## 怎么玩与操作按键

> 以下操作适用于 v0.2.0 互动版。使用旧版的玩家请下载新版压缩包。

### 从神手谷到虚天殿

以下四张截图来自 v0.2.0 互动版的 macOS 独立包剧情回放。点击图片可放大查看。

**第一步，收好小绿瓶，去黄枫谷引气。** 从出生点向右走，来到小绿瓶两米内，按 `E` 收入储物袋。按 `Tab` 查看月华和绿液，再按一次关袋。按 `T` 转向黄枫谷灵眼，按住 `Shift+W` 奔跑。罗盘上的金色菱形指向目标，遇到山壁或围墙就绕行，再按 `T` 校正方向。到灵眼后站稳，按 `N` 引气。

#### 练功桩前试五行，落云宗突破元婴

| 瞄准练功桩施法 | 结婴时，幼态元婴升起 |
| :---: | :---: |
| ![韩立掌心聚光，白色术法轨迹延伸到练功桩，桩上出现金色火花](docs/images/s6-casting.jpg) | ![韩立盘坐聚灵，金光环绕，幼态元婴悬在头顶上方](docs/images/s6-nascent-soul.jpg) |

- **左键要瞄哪里？** 先找黄枫谷的练功桩。让韩立走到桩的 32 米内，按住右键转动镜头，直到准星旁出现目标名称和距离。按 `4` 选火术，点左键，留意手上的聚光、飞行轨迹和桩上的命中效果。对空施法也会消耗灵力。
- **试试让世界发生变化。** 找一段干松木，用火术引燃，再按 `3` 切到水术，点左键灭火。到百草园后，若小绿瓶已有绿液，靠近灵草按 `Q` 催熟，成熟后按 `E` 采收。
- **修炼和突破。** 按 `B` 打坐吐纳，看左上角的修为进度。修为圆满后按 `N` 尝试突破。跟随主线到落云宗结婴时，可以看到聚灵、元婴升起、合手和归体。

#### 收阵后御剑出海，闯三关取虚天鼎

| 收阵后脚下的青竹蜂云剑 | 阵眼已破，虚天鼎升起 |
| :---: | :---: |
| ![韩立踩在单柄青竹蜂云剑上悬停，底部提示可再次祭起飞剑](docs/images/s6-sword-flight.jpg) | ![破阵完成后，虚天鼎在白色光柱中升起，等待收取](docs/images/s6-cauldron.jpg) |

- **御剑和祭宝。** 靠近青竹蜂云剑按 `E` 收入储物袋，按 `F` 即可踩着单剑飞行。按 `Q` 祭宝，用 `R` 展开或收回剑阵。祭起风雷翅并腾空后，按 `G` 沿镜头方向冲刺。
- **传送和取鼎。** 在古传送阵按 `E` 启用。到外海后，先在阵台按 `F` 御剑，按住空格升过围墙，再飞往虚天殿。按 `J` 进入秘境，过三关、破阵、取鼎。按 `Tab` 查看已认主的虚天鼎，按 `F5` 保存、`F9` 读档后可再次核对归属。

> 拾取、传送、机关和采收优先用 `E`。附近同时出现多个选项时，用 `↑` `↓` 选择，再按 `K` 确认。

<details>
<summary>更多场景截图 · 天南与乱星海</summary>

| 燕家堡坊市 | 天星城港湾 |
| :---: | :---: |
| ![燕家堡坊市的灯笼与街巷](docs/images/yan-market-lanterns.jpg) | ![天星城水门与港湾](docs/images/sky-star-city-port.jpg) |
| **外海古传送阵** | **落云宗洞府** |
| ![外海古传送阵的阵台](docs/images/outer-sea-transport.jpg) | ![落云宗洞府内的韩立与元婴](docs/images/luoyun-nascent-soul.jpg) |

</details>

### 键位一览

| 操作 | 按键 |
| :--- | :--- |
| 行走 / 奔跑（疾飞） | `WASD` / `Shift` |
| 旋转镜头 / 缩放镜头 | 按住鼠标右键移动 / 鼠标滚轮 |
| 跳跃（上升） / 蹲伏（下降） | `Space` / `Ctrl` |
| 镜头对准当前主线或所选地标 | `T` |
| 御剑起停，游泳时可直接御剑出水 | `F` |
| 游泳上浮 / 下潜 | 按住 `Space` / `Ctrl` |
| 引气入道 / 境界突破 | `N` |
| 开关吐纳打坐 | `B` |
| 神识探查 | `V` |
| 切换金、木、水、火、土五行 / 施法 | `1`～`5` / 鼠标左键 |
| 收纳剧情物品、拾取或投掷手中物品、机关、传送、采收 | `E` |
| 储物袋开关、选择、取出、收回手中剧情物品 | `Tab`、`↑↓`、`Enter`、袋内 `E` |
| 使用或祭宝、展开剑阵或收回法宝 | `Q`、`R` |
| 祭起风雷翅并腾空后，沿镜头朝向冲刺 | `G` |
| 进入秘境（血色禁地 / 虚天殿） | `J` |
| 附近有多项操作时确认选择（用 `↑` `↓` 切换） | `K` |
| 快速保存 / 读取存档 | `F5` / `F9` |
| 切换下一个 / 上一个地标，恢复主线导航 | `M` / `Shift+M`，`Home`（Mac 可用 `Fn+←`） |
| 身亡后读档或按原种子重新开始 | `F9` 读档，或 `R` 后按 `Enter` 确认，`Esc` 取消 |
| 打开菜单 | `Esc` |

---

## 世界模型架构与核心特色

本版本彻底取代早期固定尺寸盆景式 Demo（旧版已归档至 `v0.0.1.1.bak/`），采用全新的五层解耦架构：

- **无限区块按需懒生成（`Chunk-G`）**：世界按 `128m × 128m` 切分，区块边缘由方向无关的共享边界契约确定。无论从哪个方向飞入、或是飞出 5 公里卸载后再折返，地形高程、河道、道路与地标入口都能无缝衔接、不重样也不错位。
- **因果分阶段双层结构化 MoE（`Causal-MoE-F`）**：每秒 24 步（24 Hz），每一步按严格先后顺序依次唤醒四个专科专家簇——**簇 A（气象风场与灵气/毒瘴/鬼雾场）→ 簇 B（受力碰撞与御剑/海流运动）→ 簇 C（材质相变、五行生克、法术与阵法）→ 簇 D（四维感知、妖兽生态与势力叙事）**，防止规则互相打架，同时让 Unity 6 在 60～120 FPS 下实时驱动衣摆飘动、烟雾随风改向与四态破坏表现。
- **离屏多尺度快进与唯一身份账本（`TimeSkip-T`）**：全局跨区流水账统一追踪生物迁移、唯一法宝归属、重要角色生死与不可逆大事件，杜绝“双妖兽”或法宝复制；离屏区块回访时按事件时间分段快进。
- **16 大类 198 条规则全覆盖**：继承 M1 的 66 条自然物理规则，新增 M2 的 132 条凡人修仙规则，严格以本地 **001～202 集 4K 动漫画面实证**为内容白名单（253 条总表、912 个原片时间码），覆盖 8 大群系、15 处原作地标、14 个核心角色造型、3 件次级成品（凌玉灵、乐上师、带可拆背亭的驮亭角兽）、120 套门派群演、4 类四态破坏件与 17 件法宝道具。

### `v0.2.0` 互动版验收

- 871 项自动化测试、1,198 项冻结考卷判据通过。六簇权重沿用 S5 正式版。
- Apple M1 Max、1920×1080 下，Unity 编辑器和 macOS 独立包均通过第八组 75 项检查及全剧情自动回放。十二段最低平均帧率分别为 75.47 和 71.56 FPS。
- Windows x64 为交叉构建，尚未在 Windows 真机验证。手动通行覆盖范围及法宝玩法进度见 [S6 验收记录](docs/plans/S6-实施与验证进度.md)。

### `v0.1.0` 历史验收数据

| 验收维度 | 指标与实测结果 | 详细回执 |
| :--- | :--- | :--- |
| **模型规模与稀疏激活** | 六簇共 **23,704,278 参数**（FP16 体积 **47.42 MB**），单步最高激活 **3,671,486 参数**（红线 `≤ 4.1M`） | [S5 模型验收与运行](docs/plans/S5-模型验收与运行.md) |
| **冻结考卷总分** | M1 原 7 组（28 题 / 156 判据）+ M2 核心卷（78 题 / 531 判据）+ 高阶卷（76 题 / 511 判据）合计 **1,198 项全通过，关键错误 = 0** | [manifest.lock.json](worldmodel/exams/fixtures/m2/manifest.lock.json) |
| **主循环与离屏回访性能** | 双种子 600 秒离场路线主循环墙钟 P99 **6.09～7.76 ms**（红线 `< 8 ms`）；普通回访 P99 **7.78 ms**，无检查点旧档加载加首访 **623.78 ms**（红线 `≤ 1 s`） | [S5 模型验收与运行](docs/plans/S5-模型验收与运行.md) |
| **离屏守恒与冷潭冰厚** | 10 分钟「原地 / 一次离开 / 分两次离开」三对照唯一身份与生死 **100% 一致**；600 秒冷潭冰厚最大绝对误差 **0.155 / 0.162 cm**（红线 `≤ 1 cm`） | [模型训练踩坑记录](模型训练踩坑记录.md) |
| **Unity 6 双端实机（1080p）** | M1 第 8 组双端 **75/75 全通过**；M2 全剧情 12 段（71,601 步、5 km 御剑、虚天殿取鼎与读档）双端零失焦通关，12 段最低平均帧率 **独立包 78.37 FPS / 编辑器 81.43 FPS** | [S5 结项与验收汇总](docs/plans/S5-结项与验收汇总.md) |

---

## 从源码运行与构建

环境要求：**Python 3.12**、[`uv`](https://docs.astral.sh/uv/)、**Unity `6000.6.11f1`**。

> 注：本仓库仅托管源码与文档；大型 3D 资产、4K 动漫参考帧、训练数据集与模型权重位于被 `.gitignore` 忽略的本地 `assets/` 目录中。没有本地素材的用户建议直接下载上方的 Release 离线包体验，也可以直接运行纯 Python 世界模型规则引擎与冻结考卷。

### 1. 复验冻结考卷与单元测试（无需本地素材）

```bash
uv sync --locked
uv run --locked python -m worldmodel.exams.grader        # M1 7 组离线冻结考卷
uv run --locked python -m worldmodel.exams.m2_grader     # M2 两套 132 条规则冻结考卷
uv run --locked python -m unittest discover -s worldmodel/tests
```

### 2. 在 Unity 编辑器中运行（参考模拟器模式）

```bash
uv sync --locked
unity run unity-client -- -executeMethod S3.S3SceneBuilder.Prepare
unity open unity-client --args '-s3EditorReplay -s5M2 -s5Reference'
```

### 3. 构建双平台离线包（需本地完整 `assets/` 与 S5-4 总验回执）

```bash
# macOS Apple Silicon 离线包
S5_UNITY_PROJECT="$PWD/assets/qa/s5/full-library-workspace/unity-client" \
  bash tools/s5/build_reference_macos.sh \
  assets/training/m2/s5/final assets/training/m2/s5/acceptance-final.json

# Windows x64 离线包（可在安装 Windows Build Support 的 macOS 上交叉构建）
bash tools/s5/build_windows.sh \
  assets/training/m2/s5/final assets/training/m2/s5/acceptance-final.json
```

---

## 文档导航

- **总纲与规则规格**
  - [新版世界模型总规划](新版世界模型总规划.md)
  - [M1 自然物理与无限世界规则规格书](M1自然物理与无限世界规则规格书.md)
  - [M2 凡人修仙世界规则规格书](M2凡人修仙世界规则规格书.md)
  - [模型训练踩坑记录](模型训练踩坑记录.md) · [角色资产制作成功路径](角色资产制作成功路径.md)
- **分阶段结项与验收汇总（`S0` ～ `S6`）**
  - [S0 资产管线与标杆结项](docs/plans/S0-结项与验收汇总.md) · [S1 无限区块与参考模拟器](docs/plans/S1-验收与运行.md)
  - [S2 M1 世界模型结项](docs/plans/S2-结项与验收汇总.md) · [S3 Unity 6 自然山海版结项](docs/plans/S3-结项与验收汇总.md)
  - [S4 202 集全量核片资产与地标验收](docs/plans/S4-验收与运行.md)
  - [S5 模型验收与运行](docs/plans/S5-模型验收与运行.md) · [S5 Unity 前置验收](docs/plans/S5-Unity前置验收.md) · [S5 结项与验收汇总](docs/plans/S5-结项与验收汇总.md)
  - [S6 交互设计与分阶段验收标准](docs/plans/S6-世界模型游戏化与资产交互.md) · [S6 实施与验证进度](docs/plans/S6-实施与验证进度.md)
