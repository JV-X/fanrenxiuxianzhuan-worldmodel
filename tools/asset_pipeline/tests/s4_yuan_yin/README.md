# 元瑶与银月关卡 B 复跑

三种造型共用独立 Unity Metal 场景。角色目录、导入文件和 SHA-256 见 `characters.json`。运行记录写入各自素材目录的 `gameplay-check`。

在仓库根目录执行以下命令。第二轮复跑请使用新的回执目录名。

```bash
export S4_CHARACTER=yuan-yao
tools/asset_pipeline/tests/s4_yuan_yin/run.sh build
tools/asset_pipeline/tests/s4_yuan_yin/run.sh play gate-b-front -s4GameFrontView
tools/asset_pipeline/tests/s4_yuan_yin/run.sh play gate-b-rear
```

狐耳银月使用 `S4_CHARACTER=yin-yue`，黑发器灵使用 `S4_CHARACTER=yin-yue-spirit`。默认使用主工作树的 `.venv`，也可以经变量 `PYTHON_BIN` 指定已有 Pillow 的解释器。需要 Unity CLI、macOS Metal、jq 与 FFmpeg。保留 Player 可见窗口直至拍摄结束。

每轮生成逐帧截图、`gameplay.mp4`、`summary.json` 和 `关键帧对照.jpg`。检查待机、2.8 m/s 行走、5.5 m/s 跑步、低收膝轻跳、挡板阻挡、右掌近靶命中一次与远靶保持 100、120 Hz 布娃娃倒地。脚底来自可见蒙皮上的足骨和鞋尖顶点，所有可见部件一起检查下穿。回执将自动检查数值，普通机位里的衣摆、袖口、腿部和头颈外观需结合画面核验。

右掌动作取基准 `sword-swing.fbx` 的挥击轨迹。长裙形态用站姿保持下身稳定，头部相对颈部的转动限制为 48°。撤离挡板后在空地受击。两套长裙以髋部和足部高度控制布娃娃落定时的衣摆高度。银月器灵的长袍按小腿、抬起的脚背与脚趾扩张，袍脚保留贴地限制。

## 实机回执

目录相对于各造型的 `gameplay-check`。六段录像均为 1280×720、360 帧，三种造型均有 18 帧挡板阻挡，近靶扣至 76，远靶为 100，可见网格下穿超过 2.5 cm 的帧数均为 0。

| 造型 | 前斜 | 后斜 | 命中帧 | 全动作／倒地最深下穿 |
| --- | --- | --- | ---: | ---: |
| 元瑶 | `gate-b-final-front` | `gate-b-final-rear` | 206 | 1.90／0.57 cm |
| 银月狐耳人形 | `gate-b-front` | `gate-b-rear` | 207 | 1.20／1.20 cm |
| 银月黑发器灵 | `gate-b-foot-front` | `gate-b-foot-rear` | 206 | 1.11／1.11 cm |

后斜机位在撤离挡板的第 164、165 帧有短暂遮挡，前斜及两个机位的掌击和倒地均可见。黑发器灵后斜第 84 帧保留了修正前的 `gate-b-final-rear` 和加入抬脚避让后的 `gate-b-foot-rear` 供直接对照。衣摆和袍面的动态调整随独立关卡运行，合体场导入时需要一同挂接对应运行逻辑。
