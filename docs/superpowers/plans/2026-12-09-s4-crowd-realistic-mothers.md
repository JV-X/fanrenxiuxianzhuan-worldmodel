# S4 写实群演母型量产实施计划

> **实施说明：** 本计划由当前执行者逐项完成，每个阶段独立验证、提交并推送。阶段之间保留可回滚点。

**目标：** 使用现有黄枫谷男女 PBR 母型重建 120 套 B 级群演及三档模型，并通过全库 Unity 导入、代表动作和指纹验收。

**架构：** 保留现有 120 套配方和交付路径，新增母型数据映射与 Blender 导入构建器。男女母型使用各自的模型分件与材质区域，按配方调整身形、门派颜色、脸型、发式和饰物。先在独立暂存目录生成样本和全库，扩展 Unity 验收以兼容男女母型的蒙皮分件数，再以指纹门禁切换正式库。

**技术栈：** Python `unittest`、Blender Python API、GLB/PBR、Unity 6000.6.11f1、Metal 独立 Player。

**设计：** `docs/superpowers/specs/2026-12-09-s4-crowd-realistic-mothers-design.md`

## 全局约束

- 维持现有 120 个配方键、五个门派、四类身形、三种脸型和三档模型接口。
- 复用现有男女母型，不产生新的 Tripo 扣点。
- 新模型先写入 `assets/production/s4_common_kit/crowd/` 下的独立暂存目录。
- 只有全库指纹、Unity 导入与实机代表动作通过后，才更新正式资产。
- 所有模型和验收媒体留在 `.gitignore` 覆盖的 `assets/` 内。

## 文件职责

- `tools/asset_pipeline/s4_crowd_mothers.py` 提供配方到母型、外观参数和源资产校验的纯 Python 接口。
- `tools/asset_pipeline/blender_s4_crowd_mothers.py` 导入男女母型、生成变体、导出 LOD 并写交接报告。
- `tools/asset_pipeline/tests/test_s4_crowd_mothers.py` 固定 120 套配方映射、输入指纹和安全失败行为。
- `tools/asset_pipeline/tests/blender_s4_crowd_mother_checks.py` 在 Blender 内复核实际网格、材质区域、蒙皮和变体差异。
- `tools/asset_pipeline/tests/s4_crowd/CrowdAvatarCheck.cs` 增加母型蒙皮布局验收，同时保留旧群演库四分件门槛。
- `tools/asset_pipeline/tests/run_s4_crowd_unity_check.sh` 增加暂存母型库的三档全量 Unity 验收入口。
- `tools/asset_pipeline/s4_library_integrity.py` 支持显式群演根目录，以便正式切换前验证暂存库。
- `docs/plans/S4-验收与运行.md` 记录阶段结果、证据位置与未完成门槛。
- `模型训练踩坑记录.md` 记录母型换装中经验证的失败原因及修正方法。

## Review Focus

- 单材质男母型的颜色分区可能把肤色或头发染成门派布色。Blender 检查须证明衣料遮罩与肤色、发色、靴色区域互斥，并在不确定时中断构建。
- 女母型存在多网格、多材质。Unity 检查须覆盖所有渲染网格，同时以 `S4_Base` 验证左右鞋尖和 Humanoid 映射。
- 四类身形的比例变换可能造成鞋底离地或骨骼、蒙皮不同步。样本检查须覆盖四类身形的模型边界和贴地。
- LOD 导出可能遗失母型贴图、法线或材质映射。Blender GLB 回读须逐档验证 UV、贴图通道和单一蒙皮。
- 暂存报告可能引用旧输入或不同目录的模型。所有 Unity 和完整性检查须绑定当前输入哈希并在切换前逐件覆盖 120×3 档。

## 任务 1：配方映射和母型输入合同

**文件：**

- 新建：`tools/asset_pipeline/s4_crowd_mothers.py`
- 新建：`tools/asset_pipeline/tests/test_s4_crowd_mothers.py`
- 测试：`tools/asset_pipeline/tests/test_s4_crowd.py`

**接口：**

- `mother_for_recipe(recipe) -> str` 根据现有 profile 返回 `male` 或 `female`。
- `source_levels(crowd_root, mother) -> tuple[Path, Path, Path]` 返回母型三档 GLB 的绝对路径。
- `appearance_for_recipe(recipe) -> dict` 返回不修改原配方的身形、门派颜色、脸型、发式和饰物参数。
- `verify_source_levels(crowd_root) -> dict` 按现有母型交接回执核对三档文件、哈希和数量。

- [ ] **步骤 1：编写失败测试**

测试 `test_all_catalog_recipes_map_to_a_hashed_three_lod_mother`，断言原有 120 个配方键不变，男女各 60 套，每套只映射到一种母型，源母型均提供 LOD0、LOD1、LOD2 且哈希匹配交接记录。

- [ ] **步骤 2：运行测试确认失败**

运行：`.venv/bin/python -m unittest tools.asset_pipeline.tests.test_s4_crowd_mothers -v`

预期：因母型映射模块尚不存在而失败。

- [ ] **步骤 3：实现纯数据映射接口**

从 `s4_crowd_catalog.py` 复用 `Recipe` 和 profile 结构，不复制 120 套目录生成逻辑。源文件校验读取现有男女母型交接清单并拒绝缺档、重复 LOD 或指纹变化。

- [ ] **步骤 4：运行映射测试**

运行：`.venv/bin/python -m unittest tools.asset_pipeline.tests.test_s4_crowd_mothers -v`

预期：映射、三档完整性和输入哈希测试通过。

- [ ] **步骤 5：提交阶段**

```bash
git add tools/asset_pipeline/s4_crowd_mothers.py tools/asset_pipeline/tests/test_s4_crowd_mothers.py
git commit -m "建立写实群演母型配方映射"
git push origin main
```

## 任务 2：Blender 母型变体构建器

**文件：**

- 新建：`tools/asset_pipeline/blender_s4_crowd_mothers.py`
- 新建：`tools/asset_pipeline/tests/blender_s4_crowd_mother_checks.py`
- 修改：`tools/asset_pipeline/s4_crowd_mothers.py`

**接口：**

- `build_variant(recipe, crowd_root, output_root) -> dict` 生成一套配方的 LOD0、LOD1、LOD2 并返回现有 `crowd-report.json` 兼容结构。
- Blender CLI 支持 `--samples`、`--recipe <key>` 和 `--preview`，输出目录必为独立暂存目录。

- [ ] **步骤 1：添加变体构建失败测试**

新增 Blender 脚本检查男女两套样本的三档数量、单蒙皮、PBR 通道、当前配方哈希及外观差异。测试也检查男母型分区中衣料、肤色、头发和靴部无互染。

- [ ] **步骤 2：运行 Blender 检查确认失败**

运行：`/Applications/Blender.app/Contents/MacOS/Blender -b --python-exit-code 1 --python tools/asset_pipeline/tests/blender_s4_crowd_mother_checks.py`

预期：因变体构建器尚不存在而失败。

- [ ] **步骤 3：实现母型导入、外观变体和三档导出**

逐档导入对应性别母型，保持其原始身体、面部、布料细节、UV、PBR 与骨骼结构。配方驱动身形、脸型、发式、饰物、滚边和门派布色。男母型单材质按 UV 与空间分区产生遮罩，女母型沿用已有分件材质。对无法可靠分区或缺少必要骨骼的输入中断导出。每档回读 GLB 并检查贴图、UV、蒙皮、骨骼和贴地。

- [ ] **步骤 4：生成十套代表样本并检查图片和回执**

运行：`/Applications/Blender.app/Contents/MacOS/Blender -b --python-exit-code 1 --python tools/asset_pipeline/blender_s4_crowd_mothers.py -- --samples --preview <暂存目录>`

预期：五门派、男女母型各一套，共十套，每套三档；所有几何与 PBR 检查通过，正、侧、背预览显示有效配方差异。

- [ ] **步骤 5：提交阶段**

```bash
git add tools/asset_pipeline/blender_s4_crowd_mothers.py tools/asset_pipeline/s4_crowd_mothers.py tools/asset_pipeline/tests/blender_s4_crowd_mother_checks.py
git commit -m "建立写实群演母型三档变体构建"
git push origin main
```

## 任务 3：Unity 母型全库门禁

**文件：**

- 修改：`tools/asset_pipeline/tests/s4_crowd/CrowdAvatarCheck.cs`
- 修改：`tools/asset_pipeline/tests/run_s4_crowd_unity_check.sh`
- 修改：`tools/asset_pipeline/s4_library_integrity.py`
- 修改：`tools/asset_pipeline/tests/test_s4_library_integrity.py`

**接口：**

- 新增 `--mother-library` 模式，逐档检查暂存库。
- Unity 参数 `-s4CrowdMotherLibrary` 允许单网格男母型和多网格女母型，继续检查全部必需 Humanoid 骨、左右鞋尖、主网格肩部与脚尖位移及三角面数。
- `verify_crowd_library(root, variants)` 接受显式 `root` 并沿用哈希绑定。

- [ ] **步骤 1：增加 Unity 布局回归测试**

测试旧四分件模型仍受原门槛约束，母型模式接受一至六个蒙皮网格，并拒绝缺 `S4_Base`、缺左右鞋尖、错误哈希或三角面数的输入。

- [ ] **步骤 2：运行测试确认母型模式失败**

运行：`.venv/bin/python -m unittest tools.asset_pipeline.tests.test_s4_crowd_mothers tools.asset_pipeline.tests.test_s4_library_integrity -v`

预期：母型模式参数和完整性根目录接口不存在时失败。

- [ ] **步骤 3：实现新增模式并保持旧模式门槛**

使母型全库和旧程序化库使用不同的网格数量判据。旧 `--library` 仍要求 120×3 档与每件四个蒙皮部件。母型验收用对应母型布局，但继续验证输入哈希、Humanoid、足趾权重、导入三角面和肩部、左右脚尖形变。

- [ ] **步骤 4：运行五门派代表动作及十套母型样本**

使用现有 `CrowdMotionCheck.ClipNames` 复验走、跑、跳、挥剑、受击。动作包绑定输入指纹，门槛按既有 Unity 报告执行。

- [ ] **步骤 5：运行暂存库三档 360 件 Unity 导入**

运行：`S4_CROWD_OUTPUT=<暂存目录> bash tools/asset_pipeline/tests/run_s4_crowd_unity_check.sh --mother-library`

预期：LOD0、LOD1、LOD2 每档 120/120 通过，输入、Unity 导入三角面及独立动作回执的哈希一致。

- [ ] **步骤 6：提交阶段**

```bash
git add tools/asset_pipeline/tests/s4_crowd/CrowdAvatarCheck.cs tools/asset_pipeline/tests/run_s4_crowd_unity_check.sh tools/asset_pipeline/s4_library_integrity.py tools/asset_pipeline/tests/test_s4_library_integrity.py
git commit -m "扩展群演母型Unity全库验收"
git push origin main
```

## 任务 4：全库生成、验收与切换

**文件：**

- 修改：`tools/asset_pipeline/s4_library_integrity.py`
- 修改：`docs/plans/S4-验收与运行.md`
- 修改：`模型训练踩坑记录.md`
- 素材：仅在 `.gitignore` 下的 `assets/production/s4_common_kit/crowd/` 内新增或切换。

- [ ] **步骤 1：全量构建 120 套**

运行母型构建器生成全部配方、360 个 GLB、清单、预览图和输入指纹到暂存目录。构建中断时保留暂存结果并按哈希恢复，不覆盖旧库。

- [ ] **步骤 2：复核全库变体与 PBR 指纹**

运行：`/Applications/Blender.app/Contents/MacOS/Blender -b --python-exit-code 1 --python tools/asset_pipeline/tests/blender_s4_crowd_mother_checks.py -- --full <暂存目录>`

预期：120 个配方键无缺漏重号，360 个档位均通过拓扑、骨骼、贴地、材质和 PBR 检查，120 套可由配方参数区分。

- [ ] **步骤 3：复核完整性和所有自动测试**

运行：`.venv/bin/python -m unittest discover -s tools/asset_pipeline/tests -p 'test*.py' -v`

运行：`S4_CROWD_OUTPUT=<暂存目录> bash tools/asset_pipeline/tests/run_s4_crowd_unity_check.sh --mother-library`

运行：`.venv/bin/python -m tools.asset_pipeline.s4_library_integrity --crowd-library --crowd-root <暂存目录>`

预期：Python 自动测试全过，Unity 360/360 全库通过，完整性校验指向暂存报告中的当前哈希。

- [ ] **步骤 4：实机验收并切换正式目录**

从暂存库覆盖十套样本，独立 Metal Player 按男女、五门派和身形覆盖待机、走、跑、跳、挥剑与受击。检查结果通过后，在同一文件系统内保留旧库备份，并将暂存 120 套及回执切换到正式 `crowd/` 目录。复跑合体场验证正式引用模型。

- [ ] **步骤 5：更新阶段记录和提交代码**

在 S4 验收文档中记录数量、配方覆盖、点数变化、所有验收命令、报告路径、模型指纹和遗留项。把经验证的材质分区失败原因与解决方法追加到模型训练记录。

```bash
git add tools/asset_pipeline docs/plans/S4-验收与运行.md 模型训练踩坑记录.md
git commit -m "完成S4写实群演母型量产验收"
git push origin main
```

## 自检结果

- 设计目标逐项由任务 1 至任务 4 覆盖。
- 输入风险已归属到配方合同、Blender 检查、Unity 布局门禁和切换指纹测试。
- 暂存目录在全库和实机通过前保持独立，旧资产可由备份恢复。
- 现有 `unittest` 是项目自动测试入口，不依赖当前环境未安装的 `pytest`。
