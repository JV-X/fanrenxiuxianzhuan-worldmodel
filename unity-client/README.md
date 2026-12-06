# S0 Unity 6 验收场

使用 Unity `6000.6.11f1` 和 URP。在仓库根目录执行旧资产冒烟运行。

```bash
bash tools/asset_pipeline/run_unity_lab.sh --baseline
```

旧版场景使用仓库本地的墨蛟、韩立、飞剑、松树和山石。交接目录若已提供石阶与动作，冒烟运行也会纳入这两项。每个文件的实际来源和 SHA-256 写入 `inputs.json`。

正式重跑采用下列入口。

```bash
bash tools/asset_pipeline/run_unity_lab.sh \
  --input assets/production/s0_benchmarks/unity-input \
  --output assets/production/s0_benchmarks/unity-acceptance
```

只复核正式松石、十个变体与石阶时，运行微场景分项。

```bash
bash tools/asset_pipeline/run_unity_lab.sh --environment
```

## 文件交接

- 放入 `MoJiao`、`HanLi`、`FlyingSword`、`Pine`、`RidgeRock` 和 `StoneSteps`。每个槽位选择一个同名 `.glb` 或 `.fbx`。建议把 GLB 的贴图与网格一并嵌入。
- 墨蛟连续动作须与 Blender B 同轮交接。将其导出的 `rigged.glb` 复制为 `MoJiao.glb`，旁边放入同一次导出的 `MoJiao.motion.json`。Unity 核对 GLB 的 SHA-256、尾到头相连的 24 节蒙皮骨骼、脊链中段固定点，以及 Blender 静止和极限姿态的三处关节位置。换模型时一起换清单。
- 松树与岩石变体分别命名为 `Pine-01` 至 `Pine-05`、`RidgeRock-01` 至 `RidgeRock-05`。默认交接使用 `qc/scene/<槽位>/lods/LOD0.glb` 至 `LOD2.glb`，自定义输入默认从其 `LOD/` 子目录找相同结构，也可用 `--lod-input` 指定。每个槽位的 `qc_report.json` 必须记录当前交接模型 SHA-256，资产和各层的质量结果均须通过，并逐层记录导出文件 SHA-256 与实际面数。Unity 检查导入面数与报告一致且三个级别面数递减，并通过实渲染确认近、中、远占屏比依次选中三层。
- 模型采用米制并以 Unity 的 Y 轴为上、+Z 为正前。模型底面置于 Y=0。验收场原样记录导入包围盒，另按报告中的 `floorOffset` 对展示副本做垂直平移。
- 石阶中线是模型的 X=0，从 -Z 低端沿 +Z 上行。自动验收以可见网格碰撞为准，1.10 米高、半径 0.17 米的胶囊需要沿中线从平地走到平台，同时检测四段相邻且至少 0.28 米深的水平踏面，每级高度在 0.10 至 0.24 米之间。
- 可在 `Motions/` 放入 FBX for Unity (Without Skin) 动作。韩立 FBX 可使用原生 Humanoid Avatar。GLB 的常见人形骨骼名可尝试构建 Avatar，是否有效以报告为准。
- 正式动作按用途整理，建议命名为 `idle.fbx`、`walk.fbx`、`run.fbx`、`stop.fbx`、`jump.fbx`、`swim.fbx`、`sword-swing.fbx`、`hit-reaction.fbx`、`fall-forward.fbx`、`fall-backward.fbx`、`fall-left.fbx`、`fall-right.fbx`、`sword-stance.fbx`。已知的 Mixamo 原名也会识别，例如 `Fast Run.fbx` 对应跑步。每个已交文件都会单独采样。定脚动作按蒙皮网格变化判断，鞋底高度与脚位移供走跑跳复核。

对已经绑骨、待交接的墨蛟 GLB，可在仓库根目录用 Blender B 生成与实际文件匹配的清单。以下以本轮贴图候选为例。

```bash
mojiao_dir=assets/production/s0_benchmarks/tripo_professional/mo-jiao-material
"$BLENDER_BIN" --background --factory-startup --python-exit-code 1 \
  --python tools/asset_pipeline/blender_rig.py -- \
  mo-jiao "$mojiao_dir/MoJiao.glb" "$mojiao_dir/rig-preflight" \
  --source-forward=-y --size-m 8.5 --motion-json "$mojiao_dir/MoJiao.motion.json"
```

由 `.blend` 重新导出时加 `--export`，然后把输出目录的 `rigged.glb` 和本次清单作为一组交给 Unity。

## 在编辑器中复查

运行脚本会生成 `Assets/S0Generated/S0Lab.unity`。打开 `unity-client` 后，选择 **S0 → 打开验收场**，进入 Play 模式。

- 数字键 1 至 9 切换全场、沿 +Z 看韩立、韩立背侧、墨蛟正侧、墨蛟反侧、石阶和松石、斜坡、浅水、松树变体。数字键 0 切换山石变体。
- F 查看飞剑单件。
- G 切换并循环播放墨蛟盘身、抬头摆尾，使用同一份 Blender B 旋转清单。Esc 恢复静止姿态。
- H 将韩立和飞剑移到御剑验收机位并悬停。J 触发 0.45 秒、110° 转向，可重复，Esc 退出。交付 `Motions/sword-stance.fbx` 后会使用该人形动作的中点站姿。缺文件时可用休止姿态诊断，报告标 `STAND_POSE_NOT_APPROVED`。批处理沿真实剑面寻找平移、站向，在 25 帧检查两踝下方及鞋跟和前掌共六处的支撑与离剑间距，站姿观感及其他局部穿插仍需目检。
- K 开关韩立阵风，驱动左右袖、左右衣摆和发束五条已蒙皮的副骨链，也可在御剑模式打开。批处理记录五段副骨与真实网格的位移，人工查看袖摆、腿和剑是否互相穿插。
- W、A、S、D 控制黄色胶囊，朝 +Z 上阶。
- Tab 依次播放导入的人形动作。R 先播放 `hit-reaction.fbx` 的受击姿态，再把关节姿态和末段运动速度交给布娃娃。缺动作时运行斜坡静止投放诊断。T 和 Y 分别把墨蛟切到斜坡和浅水。Esc 恢复角色与探针起点。

报告中的 `automatedStatus` 记录本轮自动检查，`missingRequiredAssets` 和 `requiredMotions` 分别列出缺件及动作覆盖。走跑跳的 `SAMPLED` 记录重定向成功，脚跟、前掌的接地相位和跳跃腾空仍列在 `pendingMotionGrounding`。墨蛟试验使用 13 米宽长坡和 13×9 米浅水池，各节碰撞凸体取实际蒙皮的外缘支撑点。报告分开记录物理接触、躯干是否在目标上方、落地网格采样的最低间距及浅水水线，方便复核接触、穿透和浸没。最终 `s0Status` 由完整正式证据与人工复核另行确认，包括服装穿模、盲测对照、御剑和整段表演。截图和本地输入副本均在已忽略目录。

走跑跳的 `grounding` 只取左右脚跟、前掌附近受脚和脚趾骨驱动的鞋底网格，向实际平地碰撞体测距。走、跑若有明显偏低，批处理可用整段固定根部偏移重新渲染并实测，源 FBX 保持原样。跳跃逐帧累积原动画的根运动，并分别记录起跳、腾空和落地。鞋底在空中高于地面属于正常轨迹，入地会单列。

正式入口同时会输出独立的双腿 IK 对照，原动画、固定抬升试验和 IK 预览分别保留。IK 只调整已识别的支撑脚，限制短时水平滑移并按真实腿长限制根部高度，跳跃腾空区间仍使用原动作。报告的 `ikSamples` 和 `22-shoe-*-ik-*.png` 来自重新采集实际鞋底，每个预览时间点都有对应的 `22-shoe-*-source-*.png`。预览不覆盖 FBX，也不改变原动作的自动与人工验收结果。

墨蛟试验沿用正式运行命令，`--input` 可指向仅有墨蛟和配套清单的临时目录。报告中的 `moJiaoMotion` 单列实际关节和网格位移、与 Blender 的位置误差及三机位序列。序列每秒 12 帧，每机位每个动作 25 张图。批处理逐帧渲染 Unity 蒙皮烘焙后的网格。贴图观感、结构穿插与连续动作仍需对照正式素材人工复核。
