# 修仙山域 · Unity

用 Unity Hub 的「添加」打开本目录。编辑器版本为 Unity 6.6.11f1，打开 `Assets/Scenes/WorldModel.unity` 后点击播放。编辑器内的实时试玩需要本机 `uv` 和 Python 3.12。发行包已带平台对应的 Python、推演依赖和权重。

## 实时试玩

打开游戏后选开局和种子，再点「进入实时试玩」。G 生成初态，F 逐步推进位置、天气、火势、伤势和事件。默认镜头从韩立背后跟随，画面中能看到他和脚下的飞剑。用鼠标转向，准星定下瞄点，术法从韩立身上发出。

| 默认按键 | 操作 |
| --- | --- |
| 按住鼠标右键并移动鼠标 | 绕看韩立，松开后恢复第三人称瞄准 |
| 鼠标滚轮 | 拉近或拉远镜头，环视时也可使用 |
| Q | 朝当前准星发射剑气 |
| E | 停止或恢复御剑，进入山域时默认开启 |
| WASD、空格、Ctrl、Shift | 方向、上升、下降、加速 |
| R、T、F | 当前区域下雨、收雨、朝准星引雷 |
| 3、4 | 召唤南宫婉、墨蛟 |
| Esc、Enter | 打开菜单、输入指令 |

在「快捷键设置」中点击「编辑」或「新增绑定」，选择键位，填写指令，再点「检查并保存」。系统会检查重复键和已占用的移动键。按住只触发一次。自定义指令在保存时转换为模板，保存在 Unity 本地用户数据的 `shortcuts.json`。按键直接提交已保存的模板。

文本支持本地命令词和常用组合，例如「让这里下雨，再朝准星使重剑气」「朝准星出剑，命中后收雨」和「全域放晴」。界面会提示超出词表的内容。

## 墨蛟相遇过场

选择「墨蛟相遇」，用种子 `37` 进入实时试玩，御剑靠近南宫婉和墨蛟。三人相遇后，墨蛟死亡，韩立和南宫婉的过场播放一次。播放期间世界暂停，播完或按 `Esc` 后恢复操作。菜单里的「相遇视频」留空即可，也可以填有效的本地 MP4 路径更换视频。

本地缺少短片时，在仓库根目录运行下面的命令，从第 15 集重制版的 `04:44–05:10` 导出 26 秒过场。需要本机安装 FFmpeg。

```sh
./scripts/prepare-encounter.sh assets/fanren-episodes-4k/015\ *.mp4
```

短片保存在 Git 忽略的 `assets/encounters`。编辑器可以直接读取该文件。构建脚本会把它带进试玩包，缺少短片时会在构建时给出提示。

## 韩立和飞剑

韩立和飞剑由 Tripo Studio 从 4K 原片裁图生成。原始 GLB 与试玩版模型保存在 Git 忽略的 `assets/han-li/tripo/hd`。韩立模型已绑定骨骼。试玩版校正了桃林镜头的红色偏光，进入山域后使用固定的御剑站姿。

```sh
./scripts/install-local-models.sh
```

命令将 GLB 放入 Unity 忽略的 `Assets/Resources/LocalModels`，由 Unity glTFast 导入贴图和网格。打开「松谷开局」可在第三人称视角查看。按 `E` 切换御剑并检查脚下飞剑，按 `Q` 可发射剑气。缺少任一 GLB 时，游戏对该模型使用原来的程序化占位。

## 第一阶段角色与山域素材

「墨蛟相遇」可查看蓝紫衣造型的南宫婉和墨蛟，按 `3`、`4` 仍可在其他开局召唤这两位角色。「银月观赏」开局可在韩立前方的地面看银月站立、摆尾和小范围绕行。银月是观赏用角色，原有的赤焰灵狐仍参与世界推演。

运行上面的导入脚本会同时导入 `assets/phase-one/models` 中可用的角色、松树、山石和地表素材。土、草、岩贴图取自 Poly Haven 的 [Forest Ground 05](https://polyhaven.com/a/forest_ground_05)、[Grass Path 2](https://polyhaven.com/a/grass_path_2)、[Rock Ground 02](https://polyhaven.com/a/rock_ground_02)。两块山石取自 [Rock 07](https://polyhaven.com/a/rock_07) 和 [Rock Moss Set 01](https://polyhaven.com/a/rock_moss_set_01)。溪潭用 Unity 实时水纹材质，原有地形、湖泊位置和相遇条件沿用世界推演结果。

## 构建与测试

在运行 Unity 的 Mac 上，从仓库根目录执行以下命令。macOS 目标为 Apple 芯片，Windows 目标为 x64，后者需要编辑器的 Windows Build Support（Mono）。脚本在临时 Unity 工程内暂存运行时，产物写入 `unity-client/Builds`。Windows 试玩时解压完整发行包，运行 `WorldModel.exe`。

```sh
./scripts/build-unity.sh macOS
./scripts/build-unity.sh Windows
uv run --no-project --python 3.12 --with mlx==0.32.4 --with numpy --with safetensors \
  python -B -m unittest discover -s runtime/tests -v
```

要验证发行包的实际输入，在 macOS 上以 `-worldmodel-smoke-test` 启动游戏。测试覆盖第三人称入画、镜头避让地形、准星选取可见目标、键位保存与重载、开局按 W 直接移动、按 3 和 4 召来两者、按 Q 出剑以及按 E 恢复御剑后升高。检查内置过场时，日志应先出现一次「墨蛟相遇过场播完」，后续操作通过后出现 `WORLDMODEL_SMOKE_OK`。

工具链使用仓库已有的冻结 G、F 权重。分辨率、同负载帧率和正式写实资产按整机需求另测。
