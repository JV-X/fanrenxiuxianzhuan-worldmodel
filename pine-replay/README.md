# 松林对照回放

在 Finder 里双击`PineReplay.app`，直接打开 Godot 窗口。请把它和同目录的 `打开回放.command`、`godot/` 放在一起。也可以用 Godot 4.7 导入 `godot/project.godot`，按 F5 运行。本机验证使用 Godot 4.7.2，启动时优先使用已校验的本机副本。

## 怎样比较

- 点「播放」或按空格。雨后组与干燥组共用 40 秒的飞行路线。切换分组时保持相同时间与镜头。
- 点「岭上观雨」，从山脊看松谷里有没有雨。第 2 秒开始局部降雨，第 8 秒停雨。
- 点「灵狐喷火」，在同一时刻切换两组。第 12 秒开始，灵狐向目标松树 `pine-1` 喷同样的火。雨后组的松树保持未燃，干燥组于第 13.38 秒起火。
- 点「折返看焦痕」，检查树的编号与位置。两组都是同一棵树，干燥组保留焦痕。拖动下方时间条可查看任意推演步。`1`、`2` 切换分组，`R` 回到起点。

画面读取本地参考模拟器的记录。当前的雨量、干燥速度、点火阈值和飞行路线用于固定用例，下一阶段训练可以沿用同一套数据接口。

## 松林动态模型 F

打开回放后点「F 留出对照」，再点「参考模拟器」或「自训 F」。切换数据来源会保留时间、镜头和干湿分组。点「灵狐喷火」比较两组。在这道留出题里，两组都在第 12 秒开始喷火，干松在第 12.75 秒起火，雨后湿松没有起火。点「折返看焦痕」检查焦痕是否持续。

这轮在 M1 Max 上用 320 条训练轨迹拟合了 7 个参数。模型根据上一步的湿度、蓄热和燃烧状态，加上当步雨强与火力，预测下一步。状态表示、回归特征和持久状态的提交规则由程序给出，湿度、蓄热的系数和三个事件分类边界从数据拟合。Godot 播放已从权重生成的模型轨迹。天气、灵狐喷火和镜头路线是外部输入。

12 道留出题各预测 40 秒。已重载的 F 通过 12 道，屏蔽动作和未训练对照各通过 1 道。未训练对照保持湿度和蓄热的初值，且不触发事件。留出通过线是最大湿度误差 0.03、最大蓄热误差 0.10、事件类型及顺序一致、事件时差不超过 0.5 秒。文件如下。

- `pine_f_cases.json` 是训练前冻结的留出题。
- `pine_f_results/split.json` 记录训练和留出参数及种子。
- `pine_f_results/pine_f.safetensors` 是可重载的本机权重。
- `pine_f_results/evaluation.json` 保存三组逐题评分及事件时间。
- `godot/data/pine_f_comparison.json` 保存留出干湿两支的参考轨迹和模型轨迹。

用 Python 3.12 和 MLX 0.32.4 复现训练，再运行全部 Python 测试。

```sh
uv run --no-project --python 3.12 --with 'mlx==0.32.4' python -B train_pine_f.py
uv run --no-project --python 3.12 --with 'mlx==0.32.4' python -B -m unittest discover -s tests -v
```

## 御剑避火与伤势

在 `PineReplay.app` 中点「御剑避火」→「经过火流」→「自训 F」。在同一时刻切换「直穿」「擦边」「爬升绕开」。橙色半透明区域是火流的作用范围，青色线是当前路线，韩立身上出现橙色环表示本步受火。用「飞离火流」和「伤势恢复」比较脱离后的变化，也可以切换成「参考模拟器」核对同一条路线。

三条演示路线共用同一个起点和火流。模型预测的峰值伤势依次为 24.9%、5.0%、0%，直穿后的伤势随后恢复为 0。留出题还包含单步高速穿越、斜向火流、已有伤势和无火等情况。12 道各自行推演 40 秒，全部通过。屏蔽飞行输入和未训练对照各通过 0 道。原来的 12 道松林留出题也全部通过。

这次用 240 条轨迹拟合 5 个御剑参数，随后与原松木参数打包。飞行速度和喷火参数由动作提供。共享几何提供本步扫掠距离，F 从这项距离预测受火程度，并用自身预测接续位置和伤势。窗口播放重载权重生成的轨迹，使用固定的第三人称观察视角。

- `flight_f_results/flight_f.safetensors` 包含松木和御剑权重。
- `flight_f_results/evaluation.json` 记录留出评分、动作消融、接触起止、峰值伤势和松林回归结果。
- `flight_f_results/split.json` 记录训练和留出题配置。
- `godot/data/flight_f_comparison.json` 保存三条路线的参考和模型回放。

在本目录运行以下命令可重新生成御剑权重和回放。

```sh
uv run --no-project --python 3.12 --with 'mlx==0.32.4' python -B train_flight_f.py
```


## 重新生成和验证

在本目录重新生成原来的两组规则回放，并运行只依赖 Python 标准库的测试。

```sh
python3 -B simulate_replay.py
python3 -B -m unittest discover -s tests -p 'test_pine_dynamics.py' -v
python3 -B -m unittest discover -s tests -p 'test_simulate_replay.py' -v
```

生成的 `godot/data/pine_replay.json` 含协议版本、世界种子、初态、两组动作、每组 961 个快照和事件。两组以 24 Hz 记录。同种子可复现同一份文件，`--seed` 可以改变周边森林布局。重新生成后重启回放即可加载。

下面的命令使用本机验证的 Godot 运行集成测试。

```sh
"$HOME/Library/Caches/worldmodel/godot-4.7.2/Godot.app/Contents/MacOS/Godot" \
  --headless --path godot --script res://tests/test_replay.gd
```
