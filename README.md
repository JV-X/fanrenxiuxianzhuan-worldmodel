# 凡人修仙传世界模型

这是一个可以动手玩的世界模型实验。你以第三人称操纵韩立御剑飞行，在松谷、溪潭和石脊之间探索。你可以唤雨、引雷、出剑、召唤角色，也可以绕过火流，飞走后再回来查看松木和灵兽的变化。

## 新版参考模拟器

新版 S1 提供无限区块生成、自然规则参考推演、离屏回访、冻结考题与训练样本导出。运行和验收入口见 [S1 验收与运行](docs/plans/S1-验收与运行.md)。

## 下载试玩

从 [GitHub Release v0.0.1.2](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/tag/v0.0.1.2) 下载对应的 ZIP，完整解压后打开游戏。试玩包内置 Python、运行依赖和权重，可离线运行。

| 系统 | 下载 | 打开方式 |
| --- | --- | --- |
| Windows x64 | [Windows 试玩包](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.0.1.2/WorldModel-v0.0.1.2-Windows-x64.zip) | 在解压目录运行 `WorldModel.exe`，同目录保留数据文件。 |
| macOS Apple 芯片 | [macOS 试玩包](https://github.com/JV-X/fanrenxiuxianzhuan-worldmodel/releases/download/v0.0.1.2/WorldModel-v0.0.1.2-macOS-arm64.zip) | 双击 `WorldModel.app`。应用采用临时签名，尚未做 Apple 公证。 |

如果 macOS 首次打开时提示无法验证开发者，可在确认下载来源后，按 Apple 的说明从「系统设置」的「隐私与安全性」打开应用。[Apple 支持](https://support.apple.com/zh-cn/102445)

进入游戏后选一个开局和种子，再点「进入实时试玩」。建议用「松谷开局」试飞，或用「剑气试炼」练习瞄准。「墨蛟相遇」在三人靠近触发剧情后会自动播放内置过场。

`v0.0.1.2` 默认以 `1920×1080` 横屏启动，并自动纠正旧版保存的竖屏或低分辨率设置。

`v0.0.1.1` 修复试玩界面状态和快捷键提示的文字裁切，加入绕看韩立和滚轮缩放，以及韩立、飞剑、南宫婉、墨蛟和山域的新版三维素材。「银月观赏」开局可近距离查看银月。

## 怎么操作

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

## 模型权重

- **G 负责开局。** 它按场景和种子生成地形、区域、角色位置和初始状态。[G 权重](stage3/results/v2/genesis_g.safetensors) · [创世训练与验收](stage3/README.md)
- **F 负责开局后的变化。** 试玩包使用规则 F 推进飞行、天气、火势、伤势和相遇。仓库提供神经 F 第 5 版及训练、验收记录。新题的参考开局通过 170/170，G 生成开局通过 168/170。[规则 F 权重](stage4/results/world/world_f.json) · [神经 F 第 5 版权重](stage4/results/neural-effects/world_f.safetensors) · [训练与验收](stage4/NEURAL.md) · [模型训练踩坑记录](模型训练踩坑记录.md)

## 从源码运行

用 Unity Hub 打开 `unity-client`，编辑器版本为 Unity `6000.6.11f1`。打开 `Assets/Scenes/WorldModel.unity` 后点击播放。编辑器试玩需要 `uv` 和 Python 3.12。

[Unity 构建与运行说明](unity-client/README.md) · [参考模拟器与评测](stage2/README.md) · [早期 Godot 回放](pine-replay/README.md)
