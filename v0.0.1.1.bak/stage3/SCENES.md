# 创世 G 的动态场景约束

在创世条件写入 `scene`，G 使用现有权重生成地形、溪流和角色初态，再检查并调整该场景需要的位置、视线或火流参数。已有静态条件继续生效。空间选择使用当前地形，无法满足条件的候选会说明原因，可尝试调用时指定的后备种子。

| `scene` | 创世时约束的内容 |
| --- | --- |
| `sword_qi` | 韩立到蓄火灵狐有无遮挡的术法视线，灵狐能承受单独一支重击。 |
| `crow_fire_lane` | 松谷有可安排穿火与高空绕行的路线，离火鸦从山脊蓄火出发。 |
| `fox_fire_boundary` | 未起火的干松与湿松分处无雨区和下雨的松谷，同一股狐火能接触两棵树。 |
| `mo_jiao_encounter` | 韩立在雨中溪潭与南宫婉、墨蛟保持初始距离，靠近时可触发相遇，紫灵处在独立位置。 |
| `zi_ling_encounter` | 紫灵仍戴面纱，从山脊飞往湿松旁，墨蛟和南宫婉彼此分开。 |

角色位置、状态和部分火流参数由场景解码器处理。G 与 F 使用本轮之前的权重，生成初态时只读取空间几何与明确条件。离线参考和 F 的自主推演都在评测时执行。

## 独立验证结果

开发集在 80 题上从 46/80 提升到 80/80。锁定代码、权重和样本后，新验证集也从 46/80 提升到 80/80。新验证集每种场景覆盖 16 种岭侧与溪流方向组合，两组的种子和布局均独立于旧冻结考题。

| 新验证集 | 原始生成接 F | 场景约束生成接 F |
| --- | ---: | ---: |
| 剑气命中 | 6/16 | 16/16 |
| 离火鸦穿火 | 16/16 | 16/16 |
| 狐火跨雨区 | 0/16 | 16/16 |
| 墨蛟相遇 | 14/16 | 16/16 |
| 紫灵相遇 | 10/16 | 16/16 |

两种生成方式使用同一静态条件，80 份配对地形全部一致。检查包含预期分支、数值误差、一次性事件与状态提交的同步。此轮验证聚焦新短场景的 G 初态接 F，整套正式双入口验收仍需另行冻结新考题后运行。

[开发逐题报告](results/scenes/development.json) · [锁定记录](results/scenes/selection.json) · [独立验证逐题报告](results/scenes/verification.json)

## 生成并复现

从仓库根目录执行。示例生成跨雨区狐火初态并写入指定路径，输出记录包含被接受的 `accepted` 初态与逐种子的 `attempts`。

```sh
scene_dir=$(mktemp -d /tmp/worldmodel-g-scene.XXXXXX)
printf '%s\n' '{"scene":"fox_fire_boundary","ridge_side":"west","stream_direction":"north"}' \
  > "$scene_dir/conditions.json"

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage3.generate stage3/results/v2/genesis_g.safetensors \
  "$scene_dir/conditions.json" "$scene_dir/initial.json" --seed 20261230 20261231

uv run --no-project --python 3.12 --with 'mlx==0.32.4' --with numpy \
  python -B -m stage3.scene_eval stage3/results/v2/genesis_g.safetensors stage4/results/world/world_f.json \
  "$scene_dir/scene-validation.json" --split showcase --count 16 --seed 681492031
```

评测用相同 G/F 权重、种子和静态条件对照原始生成和场景约束生成，检查地形保持一致。F 与离线参考各从对应生成结果展开，核对指定事件、相遇状态提交时机、播片启动记录与检查点误差。
