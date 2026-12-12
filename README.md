# 凡人修仙传世界模型

这是一个可以动手玩的世界模型实验。你以第三人称操纵韩立，在同一个持续运行的世界里探索、御剑、修炼。离开区块再回来时，已发生的燃烧、破碎和物品归属可随世界读回。

## M2 修仙参考试玩

从神手谷凡人开局，走到黄枫谷灵眼引气。之后可以吐纳、突破、施展五行术法、使用外海传送阵和进入虚天殿。M2 的两套考卷已锁定，覆盖全部 132 条新增规则。六簇终版权重和双端实机正在分阶段验收。 [S5 进度与验收回执](docs/plans/S5-实施与验证进度.md)

Apple 芯片的本地参考包由 `tools/s5/build_reference_macos.sh` 生成，在 `assets/builds/s5-reference/` 下提供 `.app` 和 ZIP，内置 Python 和参考模拟器。完整素材的装配、运行和取证命令见 Unity 前置验收。 [S5 Unity 前置验收](docs/plans/S5-Unity前置验收.md)

| 操作 | M2 按键 |
| --- | --- |
| 行走、奔跑、转镜 | `WASD`、`Shift`、按住右键移动鼠标 |
| 御剑、上升、下降 | `F`、空格、`Ctrl` |
| 引气或突破、吐纳、探查灵气 | `N`、`B`、`V` |
| 切换五行、施法 | `1`～`5`、左键 |
| 拾取或投掷、入境、使用附近机关 | `E`、`J`、`K` |
| 保存、读档 | `F5`、`F9` |

## 新版参考模拟器

新版 S1 提供无限区块生成、自然规则参考推演、离屏回访、冻结考题与训练样本导出。运行和验收入口见 [S1 验收与运行](docs/plans/S1-验收与运行.md)。

## 早期试玩下载

从 [GitHub Release v0.0.1.2](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/tag/v0.0.1.2) 下载对应的 ZIP，完整解压后打开游戏。试玩包内置 Python、运行依赖和权重，可离线运行。

| 系统 | 下载 | 打开方式 |
| --- | --- | --- |
| Windows x64 | [Windows 试玩包](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.0.1.2/WorldModel-v0.0.1.2-Windows-x64.zip) | 在解压目录运行 `WorldModel.exe`，同目录保留数据文件。 |
| macOS Apple 芯片 | [macOS 试玩包](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.0.1.2/WorldModel-v0.0.1.2-macOS-arm64.zip) | 双击 `WorldModel.app`。应用采用临时签名，尚未做 Apple 公证。 |

如果 macOS 首次打开时提示无法验证开发者，可在确认下载来源后，按 Apple 的说明从「系统设置」的「隐私与安全性」打开应用。[Apple 支持](https://support.apple.com/zh-cn/102445)

进入游戏后选一个开局和种子，再点「进入实时试玩」。建议用「松谷开局」试飞，或用「剑气试炼」练习瞄准。「墨蛟相遇」在三人靠近触发剧情后会自动播放内置过场。

`v0.0.1.2` 默认以 `1920×1080` 横屏启动，并自动纠正旧版保存的竖屏或低分辨率设置。

`v0.0.1.1` 修复试玩界面状态和快捷键提示的文字裁切，加入绕看韩立和滚轮缩放，以及韩立、飞剑、南宫婉、墨蛟和山域的新版三维素材。「银月观赏」开局可近距离查看银月。

## 早期试玩操作

| 操作 | 默认按键 |
| --- | --- |
| 观察和瞄准 | 移动鼠标 |
| 绕看韩立 | 按住鼠标右键移动鼠标，松开恢复瞄准 |
| 拉近或拉远镜头 | 滚动鼠标滚轮 |
| 御剑移动、上升、下降、加速 | `WASD`、空格、`Ctrl`、`Shift` |
| 停止或恢复御剑 | `E` |
| 发射剑气、引雷 | `Q`、`F` |
| 当前区域下雨、收雨 | `R`、`T` |
| 召唤南宫婉、墨蛟 | `3`、`4` |
| 输入中文指令、打开菜单 | `Enter`、`Esc` |

「快捷键设置」里可以改绑。输入框支持常用指令和组合，例如「让这里下雨，再朝准星使重剑气」和「朝准星出剑，命中后收雨」。

## 早期模型权重

- **G 负责开局。** 它按场景和种子生成地形、区域、角色位置和初始状态。[G 权重](stage3/results/v2/genesis_g.safetensors) · [创世训练与验收](stage3/README.md)
- **F 负责开局后的变化。** 试玩包使用规则 F 推进飞行、天气、火势、伤势和相遇。仓库提供神经 F 第 5 版及训练、验收记录。新题的参考开局通过 170/170，G 生成开局通过 168/170。[规则 F 权重](stage4/results/world/world_f.json) · [神经 F 第 5 版权重](stage4/results/neural-effects/world_f.safetensors) · [训练与验收](stage4/NEURAL.md) · [模型训练踩坑记录](模型训练踩坑记录.md)

## 从源码运行

从源码运行需要 `uv` 和 Python 3.12。`unity-client` 使用 Unity `6000.6.11f1`。当前无限世界使用 `Assets/Scenes/M1InfiniteWorld.unity`，先运行下方的装配命令，再在 Unity 播放。启用 M2 和 S4 造型所需的启动参数与资源清单见 S5 Unity 前置验收。旧版试玩使用 `Assets/Scenes/WorldModel.unity`。 [S3 运行说明](docs/plans/S3-验收与运行.md) · [S5 Unity 前置验收](docs/plans/S5-Unity前置验收.md)

```sh
uv sync --locked
unity run unity-client -- -executeMethod S3.S3SceneBuilder.Prepare
```

[Unity 构建与运行说明](unity-client/README.md) · [参考模拟器与评测](stage2/README.md) · [早期 Godot 回放](pine-replay/README.md)
