# S0 完整验收执行计划

[新版世界模型总规划](../../../新版世界模型总规划.md) · [S0 验收清单](../../plans/S0-资产管线与取证标杆子规划.md) · [墨蛟首批试点](2026-12-05-s0-mo-jiao-pilot.md)

- [x] 白名单。记录 001～017 集的本地台词和候选画面，核对资产、原片时间码与补全来源。保留独立参考帧并检查 20 条。结构字段、画面真实性和覆盖范围分别验收。
- [ ] Blender。沿用接缝临时合并的几何检查，补分类验收、比例与材质检查、LOD 导出和绑骨后极限姿态。用旧墨蛟、完整试件和带缺陷试件对照。
- [ ] 标杆。锁定墨蛟与韩立造型及飞剑，生成四视图并检查方向一致性。Tripo 白模过外形复核后才贴图，成品进入 Blender 和 Unity。原片帧与生成补全逐项注明。
- [x] 微场景。生成全览与俯视布局，松、石母型分流，Blender 直建石台／阶梯，分别做松、石变体。固定 Unity 机位检查色温、碰撞与细节层级。
- [ ] 动作。Mixamo 动作保留宽袖参数，测试 Humanoid 重定向和斜坡倒地。挑三个原片短镜头跑提取，分别计人工修帧和等待时间，按 30 分钟和画面效果定路线。
- [ ] 验收。各工作流输出可复跑命令或实机凭证。原片、视频、模型、参考图和本地报告放在已忽略的 `assets/`。期内各实测阶段单独提交并推送。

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

### 返修后的验收缺口

- 韩立原 PBR 的背裙黑条在只显示底色时仍出现。合并成一张 4K 贴图、改用参考图对位后也出现相同现象。已在 Blender 单独修后裙底色，重新投放整个角色没有消除问题。脸部近景仍有下眼睑碎边，与第 16 集留验帧相比也缺肩部云纹。[贴图对位与角色留验](../../../assets/production/s0_benchmarks/tripo_professional/han-li-material/hanli-source-reference-grid.jpg)
- 韩立用局部连续权重替换腋下不连续权重后，抬手时主外衣拉伸峰值从 23.7 倍降到 3.54 倍。弯腿时前襟与裤腿的穿插仍可见。关卡 B 保留 `FAIL`。[权重试验与姿态](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-torso-fit/B/rig_report.json)
- Unity 已对走跑跳逐帧采集两侧鞋底。双腿 IK 对照中，三类动作的支撑帧均无超阈穿地或悬高，跳跃腾空保持原轨迹。部分走路和落地帧的膝角变化更急，原验收路径仍报告穿地或悬高。待将修正正式用于动作并复核衣摆后，再认定三种动作通过。[走跑跳修正对照](../../../assets/production/s0_benchmarks/unity-wind-hit/grounding-ik-smooth/unity-report.json)

本轮最后一次 Unity 复跑使用局部调权墨蛟及去叠眉、修背裙的韩立。墨蛟、韩立和飞剑均实际导入。12 个 Mixamo 动作、1 个御剑站姿、12 件松石的三级 LOD 和四级石阶均已采样。墨蛟盘身与摆尾、三组倒地、韩立御剑急转、阵风和受击衔接均已取证。报告的自动失败项为原走跑跳的鞋底接触。韩立的 Blender 外观和极限姿态仍有独立验收缺口，保留为测试候选。[最终 Unity 报告](../../../assets/production/s0_benchmarks/unity-s0-dec06-handoff/unity-report.json) · [导入文件指纹](../../../assets/production/s0_benchmarks/unity-s0-dec06-handoff/inputs.json) · [韩立近景](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-handoff/compared-closeups/merged-head-front.png) · [韩立成品候选关卡 B](../../../assets/production/s0_benchmarks/tripo_professional/whiteboxes/han-li-repair/studio-handoff/B-with-linked-secondary/rig_report.json)

## Tripo 账号与标杆资产

已在用户登录的专业版 Studio 网页核对 3,500 点。墨蛟、韩立和独立飞刃均已生成并下载。墨蛟和首版韩立使用 P2 试用，飞刃白模扣 30 点。首版韩立背面误生第二张脸，交换左右两张侧视图后复跑，扣 100 点且外形恢复。飞刃去光照和 PBR 分别扣 20 点和 5 点。本轮总计 155 点，Studio 显示剩余 3,345 点。

Studio 网页的角色 P2 四边面目标为 25,000 面。回读结果中仍有三角面与局部拓扑问题。墨蛟原 FBX 有 24,236 张四边面和 8,940 张三角面。韩立修正版有 22,388 张四边面和 5,004 张三角面。角色继续执行白模质量约定。旧 Studio 连接曾用于 H3.1 单视图松石母型。本轮新专业版点数从网页登录使用，OpenAPI 查询的是单独余额。

12 张方向参考、Studio 任务记录和实际扣点均在本机 `assets/production/s0_benchmarks/tripo_queue/`。墨蛟 24 节主链曾测得盘身与摆尾出现新增相交候选，须继续做局部权重和轮廓复核。输出文件、截图和报告在同级 `tripo_professional/`。原片、留验帧、模型和本地凭证均在 Git 忽略范围内。

## 复跑入口

- `python3 tools/asset_pipeline/catalog_s0.py verify --reextract` 重新抽图并核对白名单。
- [Unity 验收场运行说明](../../../unity-client/README.md) 提供旧样本、正式微场景及标杆成品入口。微场景实测记录为 `assets/production/s0_benchmarks/unity-environment/unity-report.json`。
- Blender 几何与 LOD 返回 `PASS` 前还会核对解码后的真实 PBR 图像与模型来源。用于关卡 B 的 Blender 源须先应用影响网格的非骨架修改器。
- `assets/production/s0_motion_roi/动作提取试产.md` 记录三个镜头的逐帧试验、复跑命令及未计实测的人工修净时长。
