# 凡人修仙传世界模型（v0.1.0）

<p align="center">
  <img src="docs/images/xutian-cauldron.jpg" alt="虚天殿乾蓝冰焰起鼎" width="920" />
</p>

一个将**自研结构化世界模型（2370 万参数双层 MoE）**与 **Unity 6 实时 3D 渲染**结合在一起的《凡人修仙传》无限大世界可玩实验。

你可以以第三人称操纵韩立，从神手谷凡人起步，步行寻灵眼引气入道，吐纳修炼、施展五行术法、落云宗闭关结婴、御剑在无限延展的山海间自由飞行，跨越天南与乱星海、祭起 72 柄青竹蜂云剑阵、经外海古传送阵跃迁，直至闯过虚天殿三关、破阵取鼎。世界在你离开后依然持续运转——再次飞回或读档时，曾经烧毁的松木、击碎的山石、流淌的积水、池面结冰厚度以及唯一法宝与妖兽的生死归属都会完整保留。

---

## 实机截图

| 虚天殿内殿 · 乾蓝冰焰起鼎 | 外海古传送阵 · 跨海跃迁 |
| :---: | :---: |
| ![虚天殿起鼎](docs/images/xutian-cauldron.jpg) | ![外海古传送阵](docs/images/outer-sea-transport.jpg) |
| **落云宗洞府 · 闭关结婴** | **乱星海 · 天星城水门与港湾** |
| ![落云宗结婴](docs/images/luoyun-nascent-soul.jpg) | ![天星城港湾](docs/images/sky-star-city-port.jpg) |
| **天南燕家堡 · 坊市灯火** | **无限世界 · 御剑悬停与四态燃木物理** |
| ![燕家堡灯市](docs/images/yan-market-lanterns.jpg) | ![无限世界御剑与燃木](docs/images/infinite-world-sword-fire.jpg) |

---

## 下载试玩（v0.1.0 离线版）

前往 [GitHub Release v0.1.0](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/tag/v0.1.0) 下载对应系统的离线压缩包。试玩包已完整内置 **Python 3.12 运行环境、6 簇正式世界模型权重（47.4 MB）与全套 202 集 3D 资产**，无需配置环境，解压即可离线游玩（默认 `1920×1080` 窗口启动）。

| 平台 | 下载链接 | 打开方式 |
| :--- | :--- | :--- |
| **Windows x64** | [FanrenWorld-v0.1.0-Windows-x64.zip](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.1.0/FanrenWorld-v0.1.0-Windows-x64.zip) | 完整解压压缩包（保留同目录下的 `FanrenWorld_Data` 与所有 DLL），双击运行 `FanrenWorld.exe`。 |
| **macOS Apple 芯片** | [FanrenWorld-v0.1.0-macOS-arm64.zip](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.1.0/FanrenWorld-v0.1.0-macOS-arm64.zip) | 完整解压后双击打开 `凡人修仙世界.app`。应用采用临时签名，尚未做 Apple 公证。 |
| **校验清单** | [SHA256SUMS](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.1.0/SHA256SUMS) | 可用于核对压缩包下载完整性。 |

> **macOS 首次打开提示说明**：如果系统提示「无法验证开发者」，可在确认下载来源后，参考 [Apple 官方说明](https://support.apple.com/zh-cn/102445) 在「系统设置 → 隐私与安全性」中点击「仍要打开」。  
> **Windows 首次运行说明**：如果 Windows Defender SmartScreen 弹出未签名提示，点击「更多信息 → 仍要运行」即可。请勿直接在压缩包预览窗口中双击运行，务必先完整解压。

---

## 怎么玩与操作按键

> 以下操作适用于带完整素材的 S6 源码试玩版。上方 v0.1.0 发布包尚未包含这些改动。

### 推荐体验路线
1. **凡人启程**：从神手谷出生点向右靠近小绿瓶，按 `E` 收入储物袋，按 `Tab` 查看月华和绿液。再按 `T` 对准黄枫谷灵眼，按住 `Shift+W` 奔跑。右上角罗盘固定上北，青色箭头代表镜头朝向，金色菱形代表目标方向。屏幕边缘的箭头表示目标在视野外。金标指向直线方位，遇到障碍请绕行，再按 `T` 重新对准。抵达后站稳，按 `N` 引气入道。
2. **修炼与斗法**：按 `B` 打坐吐纳，观察左上角修为和灵力。按 `V` 查看周边灵气与目标，用 `1`～`5` 切换五行属性并点击鼠标左键施法（如火术引燃松木、水术灭火冒白汽），瞄准时看准星旁的名称与距离，目标应在人物 32 米内。对空释放也消耗灵力。携带小绿瓶到百草园，靠近灵草按 `Q` 催熟，成熟后按 `E` 采收。修为圆满后按 `N` 逐级突破直至结婴。
3. **御剑无限探索**：按 `F` 御剑升空，自由向任意方向飞越数公里探索 8 大生态群系与 15 处原作地标（天星城圣山、魁星岛、燕家堡、落云宗、黄龙山防线等）。
4. **法宝、传送与虚天殿**：靠近法宝或凭证，出现拾取提示时按 `E`（距离不超过 2 米）、收下青竹蜂云剑后按 `F` 御剑，按 `Q` 祭宝、`R` 收展剑阵，靠近古传送阵按 `E` 启用。传到外海后，在阵台按 `F` 并按住空格升过围墙，再向虚天殿飞。按 `J` 进入虚天殿并通过三道关卡破阵取鼎；随时按 `F5` / `F9` 存读档检验世界记忆一致性。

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

### `v0.1.0` 实测验收数据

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
- **分阶段结项与验收汇总（`S0` ～ `S5`）**
  - [S0 资产管线与标杆结项](docs/plans/S0-结项与验收汇总.md) · [S1 无限区块与参考模拟器](docs/plans/S1-验收与运行.md)
  - [S2 M1 世界模型结项](docs/plans/S2-结项与验收汇总.md) · [S3 Unity 6 自然山海版结项](docs/plans/S3-结项与验收汇总.md)
  - [S4 202 集全量核片资产与地标验收](docs/plans/S4-验收与运行.md)
  - [S5 模型验收与运行](docs/plans/S5-模型验收与运行.md) · [S5 Unity 前置验收](docs/plans/S5-Unity前置验收.md) · [S5 结项与验收汇总](docs/plans/S5-结项与验收汇总.md)
