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

从仓库根目录另建可复跑的项目副本。分支需要已包含待验文件，且 `.venv` 已由 `uv sync --locked` 准备。

```bash
mkdir -p "$PWD/assets/qa/s5"
workspace="$(mktemp -d "$PWD/assets/qa/s5/unity-work.XXXXXX")"
git ls-files -z -- unity-client | rsync -a --from0 --files-from=- "$PWD/" "$workspace/"
ln -s "$PWD/assets" "$workspace/assets"
ln -s "$PWD/worldmodel" "$workspace/worldmodel"
ln -s "$PWD/.venv" "$workspace/.venv"
project="$workspace/unity-client"
unity run "$project" --timeout 600 --log-file "$workspace/prepare.log" --no-tail -- \
  -executeMethod S3.S3SceneBuilder.Prepare
```

编辑器另加 `-s5ArtPreview` 可把地标外观放到 `chunk_data.landmarks` 标记的唯一入口。入口高度按同一区块的地表高度插值，外观保留接木、石板和建筑，地表沿用 M2 的区块网格。八群系配色读取八维实际权重。神手谷真实区块回执已通过唯一入口、重复回执合并、方向与离场卸载检查。换世界时立即清理旧地标，同区块新回执无地标时也会撤下旧模型。

Unity 镜头和瞄准沿用 S4 的 `Solid_` 实体三角网格。真实神手谷回执实例中的药庐地板已通过射线检测，见 `assets/qa/s5/reference-build/s5-landmark-solids.log`。建筑对玩家移动的效果仍需在 Python 世界服务的碰撞与存档里接通。真实机关、角色、法宝的状态驱动，以及群演、道具与四态件全库绑定仍要复验。正式候选发布须使用终版六簇权重和 M2 完整实机剧本，并复跑同一终版包的两套实机回归。

## 群演、四态件与道具全库交接

已用 S4 的原始模型、Blender 回执和 Unity 回执生成 S5 路径清单。每项包含素材根目录内的相对文件路径及 SHA-256。清单有 120 套群演的 360 档，四类四态件的 48 个外观和 4 个实体碰撞模型，17 件道具的 51 档，以及大庚剑阵的 1 套挂点。当前运行回执在 `assets/qa/s5/reference-build/s4-library-handoff.json`。

```bash
uv run --locked python -m tools.s5.s4_library_handoff --output "$qa/s4-library-handoff.json"
```

Unity 已导入 463 个全库网格，包含 360 个群演档位、52 个四态件外观和碰撞档位、51 个道具档位。群演各档使用已交接的人形动作，按视距请求当前档位。黄枫谷、落云宗、燕家堡、黄龙山和天星城各有两名群演，衣装按种子选择。角色的身份、门派和巡逻位置来自世界服务，换档时保留同一个角色视图身份。

百药园木棚和黄龙山石柱进入普通开局，与松树和山石一起读取实际破坏、燃烧、炭化和碎件编号。碎件使用自身世界位置和对应的破碎外观，原件解体后原位撤下。道具三档按同样的距离规则载入。编辑器实测从普通开局进入黄枫谷，近档和远档下同一个角色都只有一份视图，并从实际百药园世界读取木棚实体，以服务导出的外观字段复核四态。回执在 `assets/qa/s5/reference-build/s5-full-library-actors.log` 与 `s5-full-library-wiring.log`。普通世界的完整互动和帧率仍须随正式权重实测。

## 世界身份与表现

普通场景实体通过 `snapshot.entities` 提供唯一 `id`、实体 `kind`、位置、速度、姿态、生命、挂载和容器。客户端用 `kind` 选择 S4 已验收的造型，用 `id` 更新同一视图。现有王蝉的造型类型为 `core-wang-chan`，小绿瓶为 `ep003-green-vial`，灵兽袋为 `spirit-pouch`。角色动画从实际速度和伤势选择，收纳物的视图随 `container_id` 隐藏。物品归属仍通过 `m2_identity` 查询，客户端不会另写物品账本。

生态修士和妖兽通过 `m2_state` 的 `ecology` 领域提供同一账本的身份，以及位置、朝向、种族、阵营、生命和行为。客户端只在支持生态观察、已加载场景且没有世界步待发送时查询活动区，最快每 6 个世界步一次。独立生态视图按 `species` 或 `m2:story:<素材 ID>` 选择造型，同一身份始终只保留一份。离场或换世界时释放旧视图。普通物品和构件沿用 `snapshot.entities`，也可通过故事 ID 选造型。

普通 M2 开局会请求 `s5_campaign: true`。Unity 批处理从默认种子的神手谷凡人出生点实际出发，确认厉飞雨和小绿瓶分别出现且各有一份，身份账本分别为活体与无持有者的地面物品。独立生态回归另实测凌玉灵巡逻到新位置、邻区冻结角兽进入视野、原区角色离开后卸载。普通实体回归还验证了保持 `character`、`container` 这些真实实体类别时仍能从故事 ID 选造型。黄龙山新增真实穿越接缝的角兽巡逻。区块变化后，实测 Unity 仍使用同一个视图实例，坐标与账本区块一致。回执见 `assets/qa/s5/reference-build/` 下的 `s5-campaign-art.log` 和 `s5-campaign-beast.log`。

| 路段 | 现有入口 | 普通世界仍需配置的内容 |
| --- | --- | --- |
| 神手谷、太南谷、燕家堡、血色禁地、黄枫谷、百药园 | 默认开局位于神手谷，灵眼引气按实测门槛，血色禁地按世界时钟开放 | 凡人到灵眼的行走路线，角色和群演的地表位置，坊市与药材实机交互 |
| 魁星岛、天星城、虚天殿灵渊与冰火道、虚天殿内殿、外海传送厅 | 地标通过真实区块返回，虚天殿 (J) 可调用正式入境，附近机关通过 K 触发 | 使用正式权重和实际地表走完寻凭证、传送、三关与携物路线，验证同套资产的碰撞和画面 |
| 落云宗结婴洞府、黄龙山防线与慕兰战场 | 在满足境界、灵力和灵气门槛时可用 (N) 突破 | 结婴仪式与洞府完整流程，黄龙山的慕兰先锋和阵眼、二方角色和道具表现 |

普通世界已按金鼓原和黄龙山既定事件编号放入对应战场实体。战场活动时首次接敌记入同一世界账本。击退黄龙山先锋后，实测阵眼留存、防线仍由天南控制，先锋当步死亡并可查询先前的生存记录。所用角色外观匹配已交接的对应门派群演。上述战斗检查从普通地图配置开局，使用平地和预置的元婴灵力检验事件流水，正式路线仍需实走。

普通世界拾得法宝原件后，可按 K 祭起。首次祭起青竹蜂云剑在同一次账本提交中登记、交付 72 柄剑。重新读档继续使用同一组编号。展开大庚剑阵时，Unity 使用已验收的中心挂点、远档剑模型和当前有权使用的剑编号生成视图。编辑器复验实测 72 柄各显示一次，撤阵后剑阵消失、原件返回。回执在 `assets/qa/s5/reference-build/s5-full-library-swords.log`。

全库首次构建的 `Resources` 包含大量重复贴图，未压缩为 17,626,219,732 字节。Unity 导入现按贴图内容与颜色空间共享文件，保留原始几何、材质槽和 S4 指纹。只处理群演、四态件与道具的构建已降至 4,671,515,972 字节，并已在隔离打包运行环境验真。进一步处理地标与核心造型后，全部已验网格实际绑定 457 张共享贴图，使用原分辨率和高质量压缩。回执在 `assets/qa/s5/reference-build/s5-compressed-texture-import-r2.log`。

在隔离 Unity 项目用 `-s5LibraryHandoff <清单>` 导入全库。候选包构建要求加载完整交接清单，60 FPS 测量须覆盖活动区中群演和对象的实际加载与换档。

`S5BridgeCheck.VerifyEntityArt` 在真实参考服务的独立小场景中实测。王蝉实际速度触发走路，金术实扣 6.25 点生命后进入受击。小绿瓶正式装入灵兽袋后从活动视图消失，标准读档后仍保持隐藏，取出后只恢复一份；同时查到原物仍由同一玩家持有。回执为 `assets/qa/s5/reference-build/s5-entity-art.log`。

```bash
uv run --locked python -m tools.s5.s4_library_handoff --output "$qa/library.json"
unity run "$project" --timeout 600 --log-file "$qa/s4-import-entities.log" --no-tail -- \
  -executeMethod S3.S5ArtImport.VerifyHandoff -s5ArtHandoff "$qa/s4-handoff.json" -s5S4Project "$s4/project" \
  -s5LibraryHandoff "$qa/library.json"
unity run "$project" --timeout 360 --log-file "$qa/s5-entity-art.log" --no-tail -- \
  -executeMethod S3.S5BridgeCheck.VerifyWorldArt
unity run "$project" --timeout 360 --log-file "$qa/s5-campaign-interactions.log" --no-tail -- \
  -executeMethod S3.S5BridgeCheck.VerifyCampaignInteractions
unity run "$project" --timeout 420 --log-file "$qa/s5-full-library-wiring.log" --no-tail -- \
  -executeMethod S3.S5BridgeCheck.VerifyLibraryArt
```

普通剧情中靠近设施时出现 K 键提示，有多项时用 ↑↓ 切换。Unity 批处理逐项验证近处提示和真实结算。魁星岛无凭证拒绝，拾取后双向传送每次扣 12 点灵力，返回仍使用同一凭证。虚天殿开殿前不准入，开殿后按灵渊、冰火道、内殿的顺序通关，破阵后可取鼎一次。百药园可按提示采收成熟灵草。该轮为复核控件与世界协议，使用平地、已有结丹修为和成熟植株存档。真实地表上的完整成长、移动与采集仍待正式产物验收。回执为 `assets/qa/s5/reference-build/s5-campaign-interactions.log`。

## 普通剧情自动实机复跑

`-s5Qa <目录>` 让同一个播放场景接收实际移动和修仙请求。预定路线从凡人开局，步行至黄枫谷灵眼，引气、吐纳及逐级突破至结丹。黄枫谷木桩检查五行术的真实前摇、扣费和实体变化，包括火术点燃及水术灭火并生成蒸汽。到落云宗灵眼闭关结婴，核对天兆和当地区块的唯一里程碑。黄龙山追踪同一只驮亭角兽越界，守住防线，再用真实御空动作连续飞出 5 公里。到天星城圣山补充灵力，进魁星岛祭起并收回 72 剑阵，再持原件凭证双向使用古阵。进入虚天殿、按三道机关破阵取鼎，随后保存并读回世界，核对时点、位置、修为、携物以及虚天鼎的唯一账本归属。静坐练气和等待开殿用服务原有的批步，行走和御剑仍逐步运行。

参考首轮在 1920×1080 从默认种子神手谷步行至黄枫谷，位于世界坐标 `(1214.15, 39.09, 257.13)`。第 14,076 步完成步行段，采样 61,969 帧、零失焦、零模型碰撞准备错误，平均 65.38 FPS、P99 帧时间 52.63 毫秒。第 14,078 步的引气提示条件未满足。自动输入当时只确认脚底接地，未等待速度低于引气的 0.15 米／秒门槛。复跑加入速度校验与短暂等待，并在真实引气成功后保存 `灵眼起修检查点.json`。首轮回执见 `assets/qa/s5/campaign-editor-reference/summary.json`，完整实机与正式权重仍待验收。

参考复跑于第 14,076 步再次步行抵达灵眼，第 14,082 步站稳后正常引气，已写入起修检查点。此轮沿旧路线在黄枫谷经历三次突破，至第 35,685 步进入元婴。前半程失焦显著拖慢步进，一小时上限触发前连续飞行 1,517.30 米，运行错误和碰撞准备异常均为 0。该轮整段未通过。落云宗改线另在独立 Unity 批处理中调用真实突破，回执确认一个天兆外观在服务时限结束后退场。见 `assets/qa/s5/campaign-editor-reference-r2/summary.json` 和 `assets/qa/s5/reference-build/s5-cave-omen.log`。

共享并压缩全库贴图后，隔离项目实测生成 arm64 参考应用，Unity 构建为 1,759,848,084 字节，ZIP 为 762,591,120 字节。随包运行环境在空用户目录中通过开局、引气、吐纳、神识扣费与签名校验。产物位于 `assets/builds/s5-reference/`。全库参考应用可带 `-s5ArtPreview` 启动。正式版签验仍使用同一套终版六簇权重完成双端全路线。

装有完整 S4 全库的隔离项目位于 `assets/qa/s5/full-library-workspace/unity-client`。`BuildM2` 已用该项目编译正式场景，产物架构为 arm64，Unity 回执的构建大小为 1,759,855,203 字节。本次先验证客户端编译和素材清单，绑定通过总验的正式权重后再进行解压实机验收。只做过基础资源导入的 `reference-workspace` 会因目录缺少全库条目与剑阵挂点而被构建检查拒绝。 [构建预检](../../assets/qa/s5/arm64-client.DFZw5R/build.log)

```bash
project="$PWD/assets/qa/s5/full-library-workspace/unity-client"
weights="$PWD/assets/training/m2/s5/final"
qa="$PWD/assets/qa/s5/campaign-editor"
mkdir -p "$qa"
caffeinate -disu unity open "$project" --wait \
  --args "-logFile $qa/editor.log -s3EditorReplay -s5M2 -s5Weights $weights -s5ArtPreview -s5Qa $qa"

qa="$PWD/assets/qa/s5/campaign-player"
mkdir -p "$qa"
app="$PWD/assets/builds/s5-candidate/凡人修仙世界.app"
caffeinate -disu "$app/Contents/MacOS/凡人修仙世界" \
  -screen-width 1920 -screen-height 1080 -screen-fullscreen 0 \
  -logFile "$qa/player.log" -s5Qa "$qa"
```

两端均写 `summary.json`、`events.ndjson` 和 `frames.csv`。活动段逐帧记录分辨率与焦点，分路段统计平均帧率和 P99 帧时间。批步静坐和等待开殿不计入常速玩法帧率。回执要求 1920×1080，活动段无失焦，每段平均至少 60 FPS，并同时通过玩法判据。

完整素材版编辑器参考路线已从神手谷步行到黄枫谷，正常引气、两次突破、完成五行术，再落地落云宗结婴。第 37,420 步实测天兆出现并在落云宗区块登记里程碑。随后飞往黄龙山时，第 39,730 步后的请求超过 60 秒。已采样的步行、落云宗飞行、黄龙山飞行三段平均帧率分别为 69.23、64.98、66.34，零失焦，世界碰撞就绪异常为 0。完整参考回执在 `assets/qa/s5/campaign-reference-r3.GcCoMy/summary.json`。

用起修旧档运行同样的正常飞行动作时，逐步诊断确定未进入过的剧情区块被当作第零步离场。首次靠近一个放置了剧情角色的区块时，原流程要重算 14,531 步。开局陈设现保留原编号与开局账本位置，首次进入区块才把对应实体加入活动场景。已生效的历史与普通回访继续沿用原账本。符合无交互条件的旧开局陈设可迁移。修正后的旧档诊断顺利飞越两处原问题路段并落地黄龙山，其中包含为单独诊断移动预置的修为。新开局完整编辑器复跑另行记录。

下一次完整参考复跑已在第 40,356 步落地黄龙山，前一轮世界服务超时没有复现。之后等待角兽过界超时，回执为 `assets/qa/s5/campaign-reference-r4.6Plqvl/summary.json`。同种子在实际黄龙山的独立服务复跑中，角兽从横坐标 3,325 自然跑到 3,329，跨过 3,328 米的区块线，生命值保持 100。自动路线现主动把必要的生态观测排入请求队列。Unity 已编译该路线，独立角兽复验确认过界后外观实例和世界账本仍是同一实体，回执为 `assets/qa/s5/reference-build/s5-campaign-priority-qa.log`。

第五轮参考路线实测从凡人走到结婴，跨区识别同一只角兽，守住黄龙山，连续飞行超过 5 公里。魁星岛拾取剑匣后，世界仍在推进，但机关查询一直排在已到期的下一步之后。用 Unity Pipeline 补发实际机关查询，已能祭起原件、核对 72 柄实剑、收阵、拾取凭证与双向跨海。该轮含人工补查询和失焦样本，用于功能诊断。正式客户端现在定期查询机关，即使下一步已到时间也会发出查询。批处理在每次泵入时都让下一步到期，修复前收不到回执，修复后在第 6 步确认了第二次查询。回执为 `assets/qa/s5/reference-build/s5-campaign-query-after.log` 和 `assets/qa/s5/campaign-reference-r5.kY4QVz/events.ndjson`。

同一参考复跑在第 52,166 步抵达虚天殿门口，批量等候后被服务拒绝入场。用相同地形、开窗时间和等待步数复现，角色从入口坡面滑出约 67 米。回到入口后同一轮实际动作取得入场凭证。自动路线现在每次等待后重新校验坐标，离开入口就继续靠近。Unity 批处理用复现的离场坐标验证了这一分支。 [参考路线回执](../../assets/qa/s5/campaign-reference-r5.kY4QVz/summary.json)

从同种子真实坡地的滑离坐标和预设元婴存档启动 Unity 分段复验。原自动输入在第 321 步返回入口，第 803 步获准入场，第 1,440、1,921 和 2,396 步依次通过三道门，第 2,704 步破阵取鼎并保存。读档恢复同一时点、位置、修为、携物，唯一虚天鼎仍归玩家。该轮用批处理进入末段，不测全程帧率。 [分段事件回执](../../assets/qa/s5/xutian-real.g40b5m/events.ndjson)

参考全路线报告三次碰撞就绪异常。真实地表上的古阵传送独立复现了同样的标记错误。普通移动在新区块到达前检查预加载，古阵横跨远区时在同一步同步备好落点碰撞，再发布到达快照。修复后双向测试均报告碰撞就绪，同一凭证的归属和两次扣费一致。Unity 的传送、三关、取鼎和采收桥接复验通过。 [Unity 桥接回执](../../assets/qa/s5/xutian-real.g40b5m/bridge-after.log)

### 六簇权重的全程功能复验

实载 G、A、B、C、D、T 的原第 8 组 Unity 批处理在第 624 步收到木箱砸穿薄冰的事件，第 4,139 步通过原有 75 项判据。错误、碰撞异常和残留瞬态均为 0。该入口的碰撞地形沿用原试玩版本，G 仍生成群系。 [第 8 组回执](../../assets/qa/s5/group8-legacy-map-batch.P15yTH/final-throw/summary.json)

同一组六簇权重从神手谷凡人开局运行 M2 普通剧情。五行术全部实际生效，落云宗结婴登记天兆。黄龙山连续观测到同一只驮亭角兽越界，术法击退慕兰先锋且防线保留。连续御剑达到 5,001.18 米，魁星岛核对 72 柄实剑，拾取唯一凭证后完成古阵往返。

候选在第 69,680 步获准进入虚天殿，随后依次通过三道门，第 71,595 步破阵取鼎并存读档。世界时点、位置、修为、携物全部恢复，唯一虚天鼎仍归玩家。Unity 错误和世界碰撞异常均为 0。该轮为无渲染批处理，1080p 帧率继续用编辑器和签名离线包实测。 [全程回执](../../assets/qa/s5/campaign-final-batch.iEpxU1/batch-summary.json) [世界步与事件](../../assets/qa/s5/campaign-final-batch.iEpxU1/events.ndjson)

终版六簇第一次在编辑器走 M1 第 8 组时，旧布局只生效了摆位，脚下仍是参考底图。参考底图在冰潭前的岸坡与旧试玩不同，角色 480 步仍未到达水岸。回归入口恢复旧试玩真实使用的碰撞高度和初始水潭，M2 的 G 继续生成同一区块的群系，两者随包均按指纹校验。相同输入在 109 步到达水岸。用该入口驱动原 Unity 路线的批处理完成全部 75 项判据，其中 74 项通过，木箱破冰仍待修正，碰撞就绪异常和残留瞬态均为 0。 [批处理回执](../../assets/qa/s5/group8-legacy-map-batch.P15yTH/summary.json)

复核木箱时，旧试玩打中同一片薄冰的格内，六簇组合沿用旧投掷角度时，箱子中心越过冰缘后才降到冰面高度。第 8 组在 M2 受力模式里另外保存了一组对准这块冰的玩家投掷输入。原版 M1 仍用既有输入。完整 Unity 批处理在第 624 步收到同一木箱的 `ice_break` 事件，在第 4,139 步结束，75 项全部通过。账本没有残留瞬态，碰撞就绪异常为 0。正式发行包和界面帧率需要在可见桌面上复跑，锁屏样本曾出现约一秒的 Metal 呈现等待。 [六簇批处理回执](../../assets/qa/s5/group8-legacy-map-batch.P15yTH/final-throw/summary.json)

完整素材版 Unity 编辑器前台预验以 1920×1080 加载六簇，在第 4,165 步通过第 8 组全部 75 项。游戏错误、碰撞就绪异常和残留瞬态均为 0。编辑器启动日志另有一次 Unity 自带搜索索引异常。正式签包后的独立客户端和 M2 分段帧率仍待验收。 [前台预验回执](../../assets/qa/s5/group8-rendered-preflight.yEKWYr/summary.json)

完整素材版编辑器以 1920×1080 实载六簇从凡人开局，在第 71,595 步完成三道秘境门、取鼎和存读档，最远连续飞行 5,001.18 米，游戏错误和碰撞就绪异常均为 0。十二个活动段的平均帧率为 60.21 至 70.37 FPS，其中抵达古阵一段最低。本轮记录了 120,778 个失焦帧，性能回执失分，正式验收仍需独占前台。 [全剧情预验回执](../../assets/qa/s5/campaign-rendered-preflight.7tQvzY/summary.json)

### 第十四轮权重的首次签包

独立包第八组一次返航超时，复测通过 75/75。M2 直接启动时记录到 180 帧失焦，改用系统前台启动后完整跑完 71,619 步，最远飞行 5,001.18 米，十二段最低平均 77.89 FPS，零失焦和碰撞异常。编辑器在第 1,854 步复现返航超时。保留这版数据供排查，修正大窗口调度后两端从头复跑。 [原包回执](../../assets/qa/s5/r14-before-window-fix/official-player/m2-campaign/summary.json) [编辑器返航记录](../../assets/qa/s5/r14-before-window-fix/official-editor/m1-group8/summary.json)

### 双端回执复核

在仓库根目录运行 `uv run --locked python -m tools.s5.check_playthrough`。默认检查 `assets/qa/s5/official-player` 和 `assets/qa/s5/official-editor`，每端各有 `m1-group8` 和 `m2-campaign` 两个目录。传入其他验收根目录可以复核历史场次。四场全部通过才返回 0。各轮应使用独立目录，随构建保留来源记录、包和原始日志。该工具不能从帧记录推断构建版本或权重指纹。

第八组核对 48 个操作节点和 27 个专项判断。全剧情复核五行、飞行距离、取鼎和存读档，再逐帧核对前台状态、分辨率及各段的帧数与平均帧时间。每段按 Unity 原始精度的平均帧率判定，CSV 中的毫秒值只保留四位小数。缺失总结时保留已有文件，重新开一场完整测试，不能拼接中断前后的帧记录。

### 大窗口返航修复后双端第八组

`e6e1a19` 的 Apple Silicon 候选包从 ZIP 解压后运行，编辑器从完整素材工作区运行。两端均使用第十四轮六份正式权重，文件大小和 SHA-256 与 S5-4 回执逐一相符。包内 Python 源码与工作区相符，签名通过本机校验。ZIP 共 806,692,750 字节，SHA-256 为 `0e645811f4d886eddd86d79539fae34a38e51bc9d2371cbe916873c9d7c50447`。

| 环境 | 分辨率 | 第八组 | 第 1,853 步首帧到第 1,854 步首帧 | 游戏错误、碰撞异常、乱序、残留瞬态 |
| --- | --- | --- | --- | --- |
| [独立包](../../assets/qa/s5/before-conditions/official-player/m1-group8/summary.json) | 1920×1080 | 75/75 | 3.360 秒 | 均为 0 |
| [编辑器](../../assets/qa/s5/before-conditions/official-editor/m1-group8/summary.json) | 1920×1080 | 75/75 | 3.279 秒 | 均为 0 |

两端均通过原有 60 秒超时判定。此处测量的是 25 块区返航时等待世界更新的时间，和 S5-4 的小窗口回访计时分开记录。编辑器在进入播放前的 Unity SearchDatabase 索引阶段记录一次越界异常，随后至回放结束没有新增控制台错误。

修复后的独立包 M2 首轮在第 47,097 步退出，未生成总结。第二轮从第 2,966 步出现失焦，提前停止。两轮分别保存在 `official-player/interrupted-47097` 和 `official-player/focus-loss-2966`，均不计入正式结果。

### 修正版独立包全剧情

2026 年 12 月 15 日从同一个解压目录前台启动，耗时 1,777.61 秒，在第 71,619 步完成。连续飞行 5,001.177 米。五行实际施放、黄龙山守卫、剑阵收放、古阵双向传送、三关取鼎和读档后的唯一归属均通过。1920×1080 下十二段平均帧率最低为接近古阵的 78.90 FPS。逐帧复算通过，失焦、分辨率错误、游戏错误、模型碰撞异常均为 0。[独立包全剧情回执](../../assets/qa/s5/before-conditions/official-player/m2-campaign/summary.json)

独立包全剧情在仓库根目录按以下方式复跑。输出保存在新目录，系统前台启动会等待游戏退出。

```bash
qa="$(mktemp -d "$PWD/assets/qa/s5/player-replay.XXXXXX")"
app="$PWD/assets/qa/s5/before-conditions/official-player/解压验收/凡人修仙世界.app"
caffeinate -disu /usr/bin/open -n -W "$app" --args \
  -screen-width 1920 -screen-height 1080 -screen-fullscreen 0 \
  -logFile "$qa/player.log" -s5Qa "$qa"
```

### 生态状态与元婴遁出

上述四场均来自 `e6e1a19`，已归档到 `assets/qa/s5/before-conditions`。编辑器全剧情在第 71,619 步通过，连续飞行 5,001.177 米，12 段最低平均 82.77 FPS。失焦、分辨率错误、游戏错误、模型碰撞异常均为 0。[编辑器全剧情回执](../../assets/qa/s5/before-conditions/official-editor/m2-campaign/summary.json)

原版生态角色只播放挨打动作和冰封暂停。现在以世界生命值和状态为准，死亡灰暗、生命不高于 20 时重伤偏红、冻结达到 0.8 时偏蓝、中毒偏绿，按此顺序处理重叠状态。染色仅作用于当前实例，恢复后撤销。元婴遁出由真实死亡结算产生的事件触发上升金光，按事件身份去重并在过期后清除。视觉变化不改动生命、速度、存档或权重。

完整素材项目的 `S3.S5BridgeCheck.VerifyActorConditions` 在原版本报出缺失状态。修复后同时检查五种状态的材质覆盖、解毒、重复快照和遁出过期，随 `VerifyWorldArt` 复跑，五项检查通过。[Unity 批处理回执](../../assets/qa/s5/status-world.log)
