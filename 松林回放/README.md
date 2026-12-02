# 松林对照回放

在 Finder 里双击「松林对照回放.app」，直接打开 Godot 窗口。请把它和同目录的 `打开回放.command`、`godot/` 放在一起。也可以用 Godot 4.7 导入 `godot/project.godot`，按 F5 运行。本机验证使用 Godot 4.7.2，启动时优先使用已校验的本机副本。

## 怎样比较

- 点「播放」或按空格。雨后组与干燥组共用 40 秒的飞行路线。切换分组时保持相同时间与镜头。
- 点「岭上观雨」，从山脊看松谷里有没有雨。第 2 秒开始局部降雨，第 8 秒停雨。
- 点「灵狐喷火」，在同一时刻切换两组。第 12 秒开始，灵狐向目标松树 `pine-1` 喷同样的火。雨后组的松树保持未燃，干燥组于第 13.38 秒起火。
- 点「折返看焦痕」，检查树的编号与位置。两组都是同一棵树，干燥组保留焦痕。拖动下方时间条可查看任意推演步。`1`、`2` 切换分组，`R` 回到起点。

画面读取本地参考模拟器的记录。当前的雨量、干燥速度、点火阈值和飞行路线用于固定用例，下一阶段训练可以沿用同一套数据接口。

## 重新生成和验证

在本目录重新生成两组记录并运行 Python 测试。

```sh
python3 -B simulate_replay.py
python3 -B -m unittest discover -s tests -v
```

生成的 `godot/data/pine_replay.json` 含协议版本、世界种子、初态、两组动作、每组 961 个快照和事件。两组以 24 Hz 记录。同种子可复现同一份文件，`--seed` 可以改变周边森林布局。重新生成后重启回放即可加载。

下面的命令使用本机验证的 Godot 运行集成测试。

```sh
"$HOME/Library/Caches/worldmodel/godot-4.7.2/Godot.app/Contents/MacOS/Godot" \
  --headless --path godot --script res://tests/test_replay.gd
```
