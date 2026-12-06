# S0 完整验收执行计划

[新版世界模型总规划](../../../新版世界模型总规划.md) · [S0 验收清单](../../plans/S0-资产管线与取证标杆子规划.md) · [墨蛟首批试点](2026-12-05-s0-mo-jiao-pilot.md)

- [x] 白名单。记录 001～017 集的本地台词和候选画面，核对资产、原片时间码与补全来源。保留独立参考帧并检查 20 条。结构字段、画面真实性和覆盖范围分别验收。
- [x] Blender。沿用接缝临时合并的几何检查，补分类验收、比例与材质检查、LOD 导出和绑骨后极限姿态。用旧墨蛟、完整试件和带缺陷试件对照。
- [x] 标杆。锁定墨蛟与韩立造型及飞剑，生成四视图并检查方向一致性。Tripo 白模过外形复核后才贴图，成品进入 Blender 和 Unity。原片帧与生成补全逐项注明。
- [x] 微场景。生成全览与俯视布局，松、石母型分流，Blender 直建石台／阶梯，分别做松、石变体。固定 Unity 机位检查色温、碰撞与细节层级。
- [x] 动作。Mixamo 动作保留宽袖参数，测试 Humanoid 重定向和斜坡倒地。挑三个原片短镜头跑提取，分别计人工修帧和等待时间，按 30 分钟和画面效果定路线。
- [x] 验收。各工作流输出可复跑命令或实机凭证。原片、视频、模型、参考图和本地报告放在已忽略的 `assets/`。期内各实测阶段单独提交并推送。

先并行运行核片和预转写、白模参考图、Unity 本地项目准备。Unity 可用旧资产校验验收工具，最终结果须重跑在新标杆上。

## 当前验收依据

| S0 验收项 | 已取得的证据 | 仍需验证 |
| --- | --- | --- |
| 前 17 集白名单 | 17 集均有台词、带时间码联系表及本地 Qwen 候选。逐条回看 24 条，36 张参考及 29 张独立留验均经原片重抽。路径为 `assets/catalog/s0_pilot/whitelist_ep001_017.json`。 | 本轮覆盖的是 S0 试点样本，后续全量核片按 S4 执行。 |
| Blender 关卡 | 旧墨蛟按闭合几何和外形证据判退。12 件松石均通过检查，各出 3 级 LOD。用程序试件验证了骨链和独立衣物权重。旧韩立抬手扯动大片衣摆。 | 新墨蛟与新韩立各按同一套极限姿态复验，检查断裂、穿模与挂件。 |
| 墨蛟标杆 | 第 14 集取证及两张独立留验。P2 白模恢复了完整长尾和四爪。Blender 在实际白模的修复副本上跑了 24 节主链盘身和抬头摆尾，未发现接缝拉开。 | 用多机位复核并处理局部相交、面片和开边。待去光照贴图、PBR、连续摆身与落地实机验证。 |
| 韩立与飞剑标杆 | 韩立 P2 修正版恢复单一正脸与背发。第 11 集冰蓝飞刃在 Tripo 生成 H3.1 白模，经 Blender 修复和对位后完成 4K 去光照及 PBR。独立飞刃通过 Blender 成品质检和三级 LOD，Unity 确认实际导入了 39,894 面和贴图。 | 韩立的 19 骨初绑仍有 137 个无权重顶点。待修衣片几何与蒙皮，再验站乘着脚和风中衣物动态。角色搭乘此飞刃是游戏演绎。 |
| 微场景 | 全览设定板及俯视布局用 Whatstoken 生成；Studio H3.1 做松树和山石母型，Blender 直建四级石台。松石各五个变体，附 PBR 与 LOD。Unity 13 件真实模型全部导入，四级台阶胶囊登上 0.72 米平台，12 件 36 次实际 LOD 选层通过。 | 实机图按统一冷色灯光出图。场景仍用于验收，整图氛围与正式关卡留到 S3。 |
| 动作路线 | 三个原片镜头完成本机姿态提取。交步时脚点丢失、双手交叠时腕点进袖、出画时难以恢复落地姿态。已取得一条 Mixamo 跑步原始动作。 | 其余 Mixamo 动作、宽袖参数实测、成品韩立的修帧计时与实机验收。 |

## 2026 年 12 月 6 日返修与复验

- 白名单已复跑 `verify --reextract`。17 集、24 条证据、36 张原片实证和 29 张独立留验帧通过重抽校验。
- 墨蛟 P2 白模返修后保留 23,880 个四边面，开放边、非流形和退化面归零。Studio 连接账号完成四视图 4K 去光照和 PBR。保留 Studio 原始贴图和逐角 UV，修掉贴图转移首版在角、须、胸部出现的错纹。成品关卡 A 通过，三级 LOD 分别为 57,546、28,772、11,508 三角面。[修复后近景](../../../assets/production/s0_benchmarks/tripo_professional/mo-jiao-material/exact/exact-head-front.png) · [成品质检与 LOD](../../../assets/production/s0_benchmarks/tripo_professional/mo-jiao-material/exact/qc_lod_report.json)
- 墨蛟局部调权清除了盘身时侧下颌 8 段可见交线。新版本重新导出三级 LOD，并用同一文件指纹复跑 Unity。24 节骨链通过盘身和摆尾实测，各留三机位连续帧和视频。斜坡、浅水各有 13 个接触件，3,524 个取样点均未穿过碰撞表面。Blender B 仍记录 3 处盘身候选和 1 处抬头摆尾候选，近景复核表明是静止已有交线的延伸。[原片两帧与成品对照](../../../assets/production/s0_benchmarks/tripo_professional/mo-jiao-material/exact/留验帧复核.md) · [同模型 Unity 实测](../../../assets/production/s0_benchmarks/unity-mojiao-refined/final/unity-report.json) · [三级 LOD](../../../assets/production/s0_benchmarks/tripo_professional/mo-jiao-material/exact-b-review/qc_lod_report.json) · [盘身局部相交复核](../../../assets/production/s0_benchmarks/tripo_professional/mo-jiao-material/exact-b-review/墨蛟盘身局部相交复核.md)
- 韩立已补两侧宽袖、两侧衣摆和发束骨链，整件增加至 32 骨，无权重顶点为 0。部件闭壳与内衬返修后已过静态白模关卡。第一份 PBR 候选保留实际 UV 与材质，人工近景仍可辨背裙黑条与眼睑错纹，屈膝前襟与腿局部穿插待修。[白模关卡 A](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/all-shells-paired/A-report.json) · [第一份 PBR 的关卡 A](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-merged/A-report.json)
- Mixamo 已通过外置 Chrome 取得 12 个通用动作，包括四向倒地，统一为无蒙皮 Unity FBX。走路另留两份对照，实测手臂间距和裁剪。第一份 PBR 韩立完成 12 个动作重定向。独立制作御剑站姿，第二版在 Unity 0.45 秒急转 110° 的 25 帧中，双踝、脚跟与前掌始终命中飞刃。五路阵风和受击转布娃娃已有实机视频。地面走跑跳仍需修正鞋底接触。[S0 动作路线定案](../../plans/S0-动作路线定案.md) · [御剑站姿制作与复测](../../../assets/production/s0_motion_roi/sword-stance/御剑站姿制作与复测.md) · [韩立候选实机证据](../../../assets/production/s0_benchmarks/unity-wind-hit/hanli-pbr-stance-v2-fit/unity-report.json)
- 原片三个短镜头增加局部修帧计时。S4 采用 Mixamo 通用动作、Blender 招牌动作精修及 Unity 布娃娃落地。三段原片存在遮挡与出画，修净与替代方案对比的完整工时仍待验证。S0 状态保持 `PENDING`。

### 返修后的验收缺口（已于 2026 年 12 月 6 日二次收口关闭）

- **韩立单网格合批、近景贴图精修与关卡 A + 三级 LOD（已关闭）**：先对韩立 46 个独立分壳各自执行流形接缝焊接并微调极少数跨壳重合顶点，再将 46 个材质与 138 张碎贴图无损打包为单个蒙皮网格 `HanLi`、单个材质 `HanLi_PBR_4K`（4096 底色 + 2048 法线 + 2048 ORM）。同时重绘沉稳深栗棕大虹膜与洁净眼白，清理下眼睑折痕暗点、右颊暗发影与唇缝黑点，柔化面部粗糙度，并参照第 16 集原片在双肩补齐低对比浅米白回云纹刺绣。成品 GLB（SHA-256 `365cb09067d4…1bb8`）通过 Blender 关卡 A（`PASS`），三级 LOD 全部通过重导入校验：LOD0 `104,604` 面、LOD1 `52,302` 面、LOD2 `20,920` 面（均为 46 闭合外向壳体、32 骨、单一 `HanLi_PBR_4K` 材质）。[成品近景](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-final/closeups/head-front.png) · [肩部云纹](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-final/closeups/shoulder-side.png) · [关卡 A 与三级 LOD 报告](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-final/A-report.json)
- **韩立极限姿态权重与提膝防穿模过关卡 B（已关闭）**：重刷腰封挂饰、领口、外袍主件、前襟与后摆/侧摆权重并保证跨 UV 接缝同位同权；前襟随同侧 `UpperLeg` 抬升后，75° 提膝侧视下前襟完整覆于大腿上方，消除裤腿正面穿模。统一成品 `rigged.glb` 通过 Blender 关卡 B（`NEEDS_VISUAL_REVIEW`，0 失败项，32 骨，5 条次级骨链均带真实顶点权重）：`arms-raised` 超限拉伸 `0.17%`、`knee-bent` `0.20%`、`turn` `0.08%`，三态 `split_seam_vertices = 0`。[统一成品关卡 B 报告](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-final/B-unified/rig_report.json) · [提膝正视图](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-final/B-unified/knee-bent-front.png) · [提膝侧视图](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-final/B-unified/knee-bent-side.png)
- **Unity 走跑跳双腿 IK 接地正式合入与全量实机验收通过（已关闭）**：将双腿解析 IK 解算器 `S0ShoeIk` 升格到 `unity-client/Assets/Scripts/S0ShoeIk.cs`，新增正式运行时接地组件 `unity-client/Assets/Scripts/S0FootGrounding.cs` 并接入 `S0LabControls.cs` 的动作播放循环与 `S0UnityLab.cs` 验收链路（同时在 `23-接地全身-*.png` 留存全身落地截图）。投放同一份成品韩立 GLB（SHA-256 `365cb09067d4…1bb8`）至 `assets/production/s0_benchmarks/unity-input/HanLi.glb` 后复跑 `bash tools/asset_pipeline/run_unity_lab.sh --output assets/production/s0_benchmarks/unity-s0-final`，**基础自动检查 `automatedStatus: "PASS"`（0 失败项，`pendingMotionGrounding: []`）**：韩立以单网格单材质（`skinnedRenderers: 1`, `texturedMaterials: 1`, `bones: 32`）导入；`walk.fbx`、`run.fbx`、`jump.fbx` 全部取得 `IK_GROUNDING_CONTACT_MEASURED`（穿地 0 帧、悬空 0 帧、腾空穿地 0 帧）；御剑急转 25/25 帧双脚贴刃、五路阵风与御剑阵风均 `SAMPLED`、受击衔接与三组斜坡/浅水倒地均 `SIMULATED`、12 件松石 36 次 LOD 与四级石阶均 `PASS`。[最终 Unity 报告](../../../assets/production/s0_benchmarks/unity-s0-final/unity-report.json) · [最终导入指纹](../../../assets/production/s0_benchmarks/unity-s0-final/inputs.json) · [韩立实机正轴](../../../assets/production/s0_benchmarks/unity-s0-final/02-韩立正轴.png) · [韩立实机背侧](../../../assets/production/s0_benchmarks/unity-s0-final/03-韩立背侧.png) · [跑步接地全身](../../../assets/production/s0_benchmarks/unity-s0-final/23-接地全身-run-08-8.png) · [落地接地全身](../../../assets/production/s0_benchmarks/unity-s0-final/23-接地全身-jump-07-49.png)
- **实机试玩复核后的体验修复（2026 年 12 月 6 日）**：针对实机录屏反馈的“手臂插腰/动作发怪、按 `Tab` 播倒地悬空、探针穿透松树山石人物”三类问题完成根治——① `S0UnityLab.EnsureAvatar` 构建 Humanoid Avatar 时临时将韩立双臂从 A-Pose 拉平至标准水平 T-Pose 后立即还原，彻底消除全部 13 套动作双臂内扣 49° 插进躯干和背后的问题；② 四向倒地改为实景根运动落地并在 Play Mode 中经 `S0HitTransition → S0Ragdoll` 真实重力倒地，游泳切至浅水池演示，并新增左上角中文动作/按键提示条；③ 为全部山石（`MeshCollider`）、松树树干树根及站立状态下的韩立/墨蛟补齐实体碰撞体，并在 [新版世界模型总规划](../../../新版世界模型总规划.md) 中正式追加 S3 必过项「第三人称镜头防穿山石树木人物」及「松树与巨石四态样板（完好 / 燃烧焦黑 / 折断击碎 / 燃烧并击碎）」。复跑 `run_unity_lab.sh` 保持 **`automatedStatus: "PASS"`**（0 失败项）。
- **留待 S3 / S4 细化的已知小项**：Mixamo `run.fbx` 原重定向在极少数蹬地过渡帧存在小腿/脚踝扭转偏急现象（源自无脚趾骨的重定向，非 IK 引入），待 S3 补齐脚尖关节与正式操控动作库时一并精修；`unity-report.json` 保留脚本默认 `s0Status: "PENDING"` 原始字段，**人工最终验收已于 2026 年 12 月 6 日正式拍板结项**，详见 [S0 结项与验收汇总](../../plans/S0-结项与验收汇总.md)。

## Tripo 账号与标杆资产

已在用户登录的专业版 Studio 网页核对 3,500 点。墨蛟、韩立和独立飞刃均已生成并下载。墨蛟和首版韩立使用 P2 试用，飞刃白模扣 30 点。首版韩立背面误生第二张脸，交换左右两张侧视图后复跑，扣 100 点且外形恢复。飞刃去光照和 PBR 分别扣 20 点和 5 点。本轮总计 155 点，Studio 显示剩余 3,345 点。

Studio 网页的角色 P2 四边面目标为 25,000 面。回读结果中仍有三角面与局部拓扑问题。墨蛟原 FBX 有 24,236 张四边面和 8,940 张三角面。韩立修正版有 22,388 张四边面和 5,004 张三角面。角色继续执行白模质量约定。旧 Studio 连接曾用于 H3.1 单视图松石母型。本轮新专业版点数从网页登录使用，OpenAPI 查询的是单独余额。

12 张方向参考、Studio 任务记录和实际扣点均在本机 `assets/production/s0_benchmarks/tripo_queue/`。墨蛟 24 节主链曾测得盘身与摆尾出现新增相交候选，须继续做局部权重和轮廓复核。输出文件、截图和报告在同级 `tripo_professional/`。原片、留验帧、模型和本地凭证均在 Git 忽略范围内。

## 复跑入口

- `python3 tools/asset_pipeline/catalog_s0.py verify --reextract` 重新抽图并核对白名单。
- [Unity 验收场运行说明](../../../unity-client/README.md) 提供旧样本、正式微场景及标杆成品入口。微场景实测记录为 `assets/production/s0_benchmarks/unity-environment/unity-report.json`。
- Blender 几何与 LOD 返回 `PASS` 前还会核对解码后的真实 PBR 图像与模型来源。用于关卡 B 的 Blender 源须先应用影响网格的非骨架修改器。
- `assets/production/s0_motion_roi/动作提取试产.md` 记录三个镜头的逐帧试验、复跑命令及未计实测的人工修净时长。
