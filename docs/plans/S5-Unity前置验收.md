# S5 Unity 前置验收

## 飞剑鞋底接触

S3 的旧飞剑站姿从静止姿势取一次鞋底与脚踝的高度差，再向剑面投一条射线。正式模型的鞋尖和鞋跟会跟随动画改变位置，旧测量在两个世界位置各取三个方向时，实际蒙皮留有 19.867～20.523 毫米的净空。

御剑时按正式剑面对应的鞋底点对齐两脚。每帧由腿部与鞋尖的骨骼计算鞋底样点，较高的一脚确定剑的高度，另一侧用原有腿部定位贴近剑面。48 帧的独立网格回读确认最小净空为 0.534～0.626 毫米，均无穿入。未改动地面鞋底定位。每次测试将整片鞋面重新烘焙，再向正式剑面射线检查，远处测点离开世界原点超过 5 公里。

```bash
qa="$PWD/assets/qa/s5/sword-contact"
mkdir -p "$qa"
unity run "$PWD/unity-client" --timeout 420 --log-file "$qa/sword-contact.log" --no-tail -- \
  -executeMethod S3.S3SwordContactCheck.Run
```

M1 第 8 组的独立包和编辑器复跑沿用原有入口，过程说明见 [S3 验收与运行](S3-验收与运行.md)。鞋底修复版独立包的本地回执在 `assets/qa/s5/sword-contact/group8-player/summary.json`。独立包在 1920×1080 下 75 项全过，错误、乱序与最后残留瞬态均为 0。该轮有桌面失焦长帧，作为功能回归证据。

第一轮编辑器带录像走到第 5 段第 3753 步，Metal 窗口呈现等待占住主线程，没有出总结回执。采样在 `assets/qa/s5/sword-contact/group8-editor/editor-stall.sample.txt`。
第二轮在隔离项目关闭录像，运行到第 460 步后 Editor 进程退出。macOS 记录了进程退出，未给出崩溃诊断，故用原项目和 `unity open --wait` 持有进程复跑。
第三轮到达第 6 段第 4036 步，接近最后静置完成。Metal 呈现等待复现，采样在 `assets/qa/s5/sword-contact/group8-editor-r3/editor-stall.sample.txt`。该轮后期还因本次审查改动触发 Unity 脚本热重载，运行对象丢失，亦未形成通过回执。

第四轮在隔离项目加 `-s3QaNoCapture`，最终在 1920×1080 跑完原 75 项判据，运行错误、乱序、模型碰撞准备错误与残留瞬态均为 0，用时 326.66 秒。该入口保留事件与帧时间，关闭录像、截图和底层 GPU 取样，只用于功能验收。Unity 启动时有一条 Search 索引异常，游戏已正常进入播放并产出通过回执。回执在 `assets/qa/s5/sword-contact/group8-editor-r4/summary.json`。

```bash
project="$PWD/assets/qa/s5/reference-workspace/unity-client"
mkdir -p "$PWD/assets/qa/s5/sword-contact"
qa="$(mktemp -d "$PWD/assets/qa/s5/sword-contact/editor.XXXXXX")"
caffeinate -disu unity open "$project" --wait \
  --args "-logFile $qa/editor.log -s3EditorReplay -s3QaExam -s3QaNoCapture -s3Qa $qa"
```

## M2 参考桥接

编辑器启用 M2 后，同一个 Unity 场景使用 `worldmodel.runtime.s5_playtest` 开启修仙世界，送入 `ruleset: m2` 和地理、术法、神识、海域天气及秘境场景配置。自然动作与 `m2_actions` 共用实际的 24 Hz 步进，`snapshot.m2_results` 接收当步动作回执。B 键开关吐纳，N 键在凡人时引气、炼气之后尝试突破，V 键触发神识。首次引气须找到灵气至少 0.4 的位置，在地面站稳且当步未受伤。只登记一次引气里程碑，初始灵力和修炼进度由后续吐纳累积。1～5 键切换金、木、水、火、土，左键瞄准实体启动术法前摇。J 键在血色禁地和虚天殿入口发起入境，由世界时钟和位置决定结果。修仙存档保存到独立路径。原 S3 启动命令仍走原版世界。

`S5BridgeCheck` 实际启动 Python 子进程，校验完整整数种子、八群系、神识动作当步消耗灵力、同一世界步的表现状态查询和标准存读档。

`S5BridgeCheck.VerifyPlay` 已经验证五个术法均经历实际前摇、释放、命中和扣费，虚天殿在正式开启步之前拒绝，开放后接受并只登记一次。回执在 `assets/qa/s5/reference-build/s5-play-bridge.log`。该批处理从预设炼气开始验证施法桥接，当地开局、完整成长与高阶跨区路线仍需在候选发行包上实走。

另在与客户端默认种子相同的真实参考地图中实测引气。神手谷开局位灵气为 0.10，按原门槛拒绝。用服务定位命令抵达黄枫谷灵眼（世界平面坐标 `1216, 257`），灵气为 1.00，正式引气动作成功进入炼气。此处定位只用于复核规则，凡人从神手谷走到灵眼的路线和导航仍待实机验证。

```bash
unity run "$PWD/unity-client" --timeout 360 --log-file "$qa/s5-bridge.log" --no-tail -- \
  -executeMethod S3.S5BridgeCheck.Run
unity open "$PWD/unity-client" --args '-s3EditorReplay -s5M2 -s5Reference'
bash tools/s5/build_reference_macos.sh
```

`tools/s5/build_reference_macos.sh` 的参考产物放在 `assets/builds/s5-reference/`，随包自带 Python，签名前用隔离环境实跑 M2 开局与神识扣费。`S5Runtime/reference-only` 将该包标明为参考试玩。该次参考构建早于 S4 资源导入。候选目录需要六份 `G.safetensors`、`A.safetensors`、`B.safetensors`、`C.safetensors`、`D.safetensors`、`T.safetensors`，编辑器使用 `-s5M2 -s5Weights <目录>` 明确加载。当候选包或候选编辑器运行 `-s3QaExam` 时，客户端选用 M1 冻结题的摆位与规则，并在回执中记录实际模块。候选构建接收权重目录和 S5-4 通过回执，验证六份权重的 SHA-256，并在隔离环境自检。签验包每次启动使用包内回执和实际载入的六份权重校对，忽略命令行传入的参考模式和其他权重路径。

修仙快捷键由服务返回的 `m2_action_domains` 决定。有吐纳数据、没有修仙场景的 v3 旧存档仍可继续移动和吐纳，只有对应配置存在时才启用引气、神识、施法和入境。`S5BridgeCheck.VerifyRuntime` 已在 Unity 批处理中复验协议、五行与虚天殿、v3 旧档及地标生命周期，四项检查全部通过。回执在 `assets/qa/s5/reference-build/s5-bridge-integrated.log`。

## S4 资源桥接

`s4_handoff` 用原 S4 性能和取证回执指纹逐件校验 8 群系、15 地标、14 核心造型及外海阵台 3 档。凌玉灵、乐上师与驮亭角兽另逐档绑定三件联合入场的模型和 55 张实拍指纹。已在 Unity 实际导入这些模型，次级成品复核三角面数，角兽保有可拆背亭、挂点和鞍座。燕家堡和外海传送厅沿用 S4 的模型文件，经别名绑定 M2 地标。金鼓原现有 M2 地标坐标和 S4 古战场群系素材，交接范围内尚无与该地标一对一的独立模型。导入回执在 `assets/qa/s5/reference-build/s4-import-secondary.log`。

```bash
mkdir -p "$PWD/assets/qa/s5/reference-build"
qa="$(mktemp -d "$PWD/assets/qa/s5/reference-build/run.XXXXXX")"
s4="$PWD/assets/production/s4_common_kit/unity-landmarks-combined-spacing-1080p"
project="$PWD/assets/qa/s5/reference-workspace/unity-client"
uv run --locked python -m tools.s5.s4_handoff --source "$s4" --output "$qa/s4-handoff.json"
unity run "$project" --timeout 600 --log-file "$qa/s4-import.log" --no-tail -- \
  -executeMethod S3.S5ArtImport.VerifyHandoff -s5ArtHandoff "$qa/s4-handoff.json" -s5S4Project "$s4/project"
unity run "$project" --timeout 360 --log-file "$qa/s5-bridge.log" --no-tail -- \
  -executeMethod S3.S5BridgeCheck.VerifyRuntime
```

导入使用 `assets/` 下的 Unity 项目副本。副本和主项目共用仓库 Python、规则源代码与素材目录，避免 S5 的生成资源进入 M1 的 `Resources`。

编辑器另加 `-s5ArtPreview` 可把地标外观放到 `chunk_data.landmarks` 标记的唯一入口。入口高度按同一区块的地表高度插值，外观保留接木、石板和建筑，地表沿用 M2 的区块网格。八群系配色读取八维实际权重。神手谷真实区块回执已通过唯一入口、重复回执合并、方向与离场卸载检查。换世界时立即清理旧地标，同区块新回执无地标时也会撤下旧模型。

Unity 镜头和瞄准沿用 S4 的 `Solid_` 实体三角网格。真实神手谷回执实例中的药庐地板已通过射线检测，见 `assets/qa/s5/reference-build/s5-landmark-solids.log`。建筑对玩家移动的效果仍需在 Python 世界服务的碰撞与存档里接通。真实机关、角色、法宝的状态驱动，以及群演、道具与四态件全库绑定仍要复验。正式候选发布须使用终版六簇权重和 M2 完整实机剧本，并复跑同一终版包的两套实机回归。

## 群演、四态件与道具全库交接

已用 S4 的原始模型、Blender 回执和 Unity 回执生成 S5 路径清单。每项包含素材根目录内的相对文件路径及 SHA-256。清单有 120 套群演的 360 档，四类四态件的 48 个外观和 4 个实体碰撞模型，17 件道具的 51 档，以及大庚剑阵的 1 套挂点。当前运行回执在 `assets/qa/s5/reference-build/s4-library-handoff.json`。

```bash
uv run --locked python -m tools.s5.s4_library_handoff --output "$qa/s4-library-handoff.json"
```

现有无限世界会按实际温度、炭化与碎件记录驱动松树和山石的外观。木棚和石柱仍须接入世界生成或地图实例，并把实际碎件编号绑定到对应四态模型。S4 的独立样板使用 Unity 刚体，合体需由世界服务继续计算破碎、引燃、跨区和读档。

群演还缺区块内的身份和门派摆位，游戏装配需按地点及视距加载实际档位。14 件核心造型与三件次级成品有导入回执，行走、战斗和受击仍要按世界状态驱动骨架和服装。角兽的背亭拆卸需绑定实际挂载关系。17 件道具有三档和挂点回执，具体玩法仍需用物品唯一 ID 对应持有、释放、使用与道具视图，阵台还需接到真实传送凭证和落点规则。
