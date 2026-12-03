# 创世模型 G · 首轮本机训练

本阶段用布局的第 0 帧训练条件变分自编码器（CVAE）。结构化条件和随机种子进入 G，权重生成高程、溪流、区域锚点、实体配置和环境状态。区域与地表格网、邻接、地面高度由预测的几何确定。生成入口将候选交给第二阶段的静态检查器，只有通过检查的候选才作为可用初态输出。

明确给定的天气数值和雨史，以及点名实体的生死、阶段、伤势、面纱、松木湿度和焦痕等由解码器按条件赋值。实体的位置偏移和速度由模型预测。明示区域用于选择位置的参考点，检查器再从格网判断实体实际落在哪个区域。训练报告还记录去掉这些显式赋值后，仅按模型预测字段组成的候选，以及原始雨强的平均绝对误差。约束生成的通过数不能当作各字段都已被模型学会的成绩。

## 首轮实测

在本机 MLX GPU 上训练 80 轮，使用 1,803 份训练初态、363 份调参初态。既有数据读自第二阶段布局分片。额外生成 1,160 份第 0 帧样本，让山脊方位、溪流方向、天气、入场点及部分角色条件分开取样。训练和调参按布局族及种子隔离，检查过冻结清单的保留身份。正式留出题未用于本轮成绩。

| 数据来源 | 调参份数 | 首采通过 | 含两次补采 | 去掉显式状态赋值后的首采通过 |
| --- | ---: | ---: | ---: | ---: |
| 第二阶段 | 203 | 192 | 198 | 23 |
| 补采组合 | 160 | 117 | 129 | 0 |
| 合计 | 363 | 309 | 327 | 23 |

较难的条件包括紫灵在对岸、角色在岭后、三人开局相聚、指定初速和精确出生区域。固定场景“雨刚停，从松谷出发，溪水向东，岩脊在溪西”用 6 个种子生成，再只把岩脊改为溪东。12 个候选均通过静态检查，并各运行了 24 步参考推演。[逐题调参记录](results/evaluation.json) · [地图对照](results/comparison.png) · [12 份初态](results/comparison.json)

## 复现

下列命令在仓库根目录执行，训练输出目录须尚未创建。

```sh
uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage3.train /Users/mac/code/worldmodel-stage2-data /tmp/worldmodel-genesis-g --epochs 80

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage3.generate stage3/results/genesis_g.safetensors stage3/example_conditions.json \
  /tmp/worldmodel-genesis.json --seed 41 42 43

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy --with 'matplotlib==3.11.2' \
  python -B -m stage3.compare stage3/results/genesis_g.safetensors /tmp/worldmodel-comparison.json \
  --png /tmp/worldmodel-comparison.png

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m unittest discover -s stage3/tests -v
```

[权重文件](results/genesis_g.safetensors)可直接重载。生成入口接收结构化 JSON。交给语言前端的原句和结构化条件可对照[创世方案](../docs/technical-design/modules/文字创世与典型场景.md)。这一轮独立验收 G，后续训练的 F 从通过检查的初态开始推演。
