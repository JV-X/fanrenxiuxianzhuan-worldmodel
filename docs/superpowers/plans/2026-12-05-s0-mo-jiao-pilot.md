# S0 墨蛟首批试点实施计划

> 按 [S0 子规划](../../plans/S0-资产管线与取证标杆子规划.md) 的 S0-1 和 S0-2，以第 14 集墨蛟跑一次本地取证与旧模型几何检查。

**目标**　交付一张可以回原片核对的证据卡、一份旧模型质检报告和能重跑的脚本。

**边界**　与生成隔离的原片帧、联系表、模型和报告落在已忽略的 `assets/` 下。模型请求限本机服务。首批覆盖画面和几何基线，完整 S0 验收按上游规划继续。

## 原片取证

- [x] 先用合成短视频验证抽帧时间、格子顺序和标签。重复或超出片长的时间码应报错。
- [x] 在 `tools/asset_pipeline/contact_sheet.py` 实现固定时间点抽帧与编号，输出图与格子索引。
- [x] 用第 14 集局部样本实测本地 Qwen，对照原片逐项复核。证据卡写清已见部位、仍未知部位、小说补全与自由视角补全状态。另留两张未发给 Qwen 的不同镜头帧。

## 旧模型几何基线

- [x] 先用测试固定三种结果：真实开放边仍能查到，闭合物体的重复顶点不会误报破洞，闭合几何仍需外形复核。
- [x] 在 `tools/asset_pipeline/blender_qc.py` 对 GLB 逐网格核对开放边、非流形边、绕向冲突和面连通块。临时合并仅用于诊断，保留原文件。
- [x] 对旧绑骨墨蛟执行 Blender 脚本。结合原片和三维模型预览记录头、身、爪、尾的可辨程度与限制。
- [x] 复跑测试及实际输入，检查输出都被 Git 忽略，然后提交代码和本计划。

## 复跑

在仓库根目录执行。联系表使用 Python 3、Pillow、`ffmpeg`、`ffprobe`，几何使用 Blender 的 Python。

```sh
python3 -m unittest discover -s tools/asset_pipeline/tests -p 'test_*.py'
python3 tools/asset_pipeline/contact_sheet.py \
  'assets/fanren-episodes-4k/014 凡人风起天南14重制版 [ep733329].mp4' \
  assets/catalog/s0_pilot/mo-jiao/ep014-indexed-contact.jpg \
  --episode 14 771 804 812 823 865 870 897 908
"$BLENDER_BIN" --background --factory-startup --python-exit-code 1 \
  --python tools/asset_pipeline/tests/blender_geometry_checks.py
"$BLENDER_BIN" --background --factory-startup --python-exit-code 1 \
  --python tools/asset_pipeline/blender_qc.py -- \
  assets/phase-one/models/MoJiao-rigged.glb \
  assets/production/s0_benchmarks/mo-jiao/legacy_geometry.json
```

`BLENDER_BIN` 指向 Blender 可执行文件。几何报告的 `FAIL` 表示发现明确的网格问题，`NEEDS_VISUAL_REVIEW` 表示还要按原片核对外形。旧墨蛟是后一种情况，外形复核判退。接缝诊断的默认合并距离是 `1e-6` 网格单位。
