# 凌啸风、曲魂、厉飞雨关卡 B 复跑

三个造型复用元瑶与银月的多蒙皮关卡 B 场景。运行脚本把关卡代码复制到独立工程，并应用曲魂的腿部、衣面和相机变更。原始 GLB 与各自验收指纹通过 `characters.json` 固定。

| 角色 | 本轮输入 | 关卡 A |
| --- | --- | --- |
| 凌啸风 | 揭面彩版 `rig-candidate/mobility-v3/lod/LOD0.glb` | 三档关卡 A 通过。蒙面外披 V5 的 LOD0 指纹为 `ad8434673f871b4d81d975546f2ca671928b82ee110f990713f80d757e209f42`，三档静态 A 通过，历史 Metal 深屈膝第 32 帧外披穿插，已在本页后段按三档复验 |
| 曲魂 | 彩版分靴蒙皮 `rig/segmented-boot/QuHun-rigged.glb` | 白模 A 通过。彩版原片留验的五官、帽檐织纹及肩袖未过 |
| 厉飞雨 | 局部权重修版 `rig-motion-structure/weight-candidate/LiFeiyu-rig.glb` | 白模 A 通过。彩版面部与交领的原片留验未过 |

在仓库根目录执行。另两位使用 `S4_CHARACTER=qu-hun` 或 `S4_CHARACTER=li-feiyu`。

```bash
export S4_CHARACTER=ling-xiao-feng
tools/asset_pipeline/tests/s4_next_humanoids/run.sh build
tools/asset_pipeline/tests/s4_next_humanoids/run.sh play gate-b-front -s4GameFrontView
tools/asset_pipeline/tests/s4_next_humanoids/run.sh play gate-b-rear
```

每次复跑需使用新的回执目录名。结果位于角色素材目录的 `gameplay-check`。实拍阶段保留 Player 可见窗口。需要 Unity CLI、macOS Metal、jq、FFmpeg 及包含 Pillow 的 Python。可用 `PYTHON_BIN` 指定解释器。

三位的右掌攻击来自基准挥击片段，保持长衣站姿并限制头颈过度折返。曲魂的跑步抬膝约束先于脚底定位，轻跳减小屈膝幅度。布娃娃倒地时，曲魂保留刚体位置及下落接触，外袍和衣身蒙皮由渲染时的地面约束接住。

## 实机结果

六条录像均为 Metal 1280×720、360 帧。步行实测 2.8 m/s，跑步实测 5.5 m/s，挡板阻挡 18 帧。第 206 帧右掌命中，近靶从 100 扣到 76，远靶保持 100。120 Hz 倒地均使用 12 个贴形碰撞体，可见网格下穿超过 2.5 cm 的帧数与相机遮挡帧数均为 0。

| 角色 | 前斜回执 | 后斜回执 | 可见网格最深下穿 |
| --- | --- | --- | ---: |
| 凌啸风揭面 | `next-v2-front` | `next-v2-rear` | 1.76 cm |
| 曲魂 | `next-v3-front` | `next-v3-rear` | 0.98 cm |
| 厉飞雨 | `next-v2-front` | `next-v2-rear` | 1.77 cm |

曲魂首轮第 357 帧衣身网格最深下穿 9.89 cm。修正后第 357 帧可在 `next-v3-front/frames/0357.jpg` 对照，整体最深下穿为 0.98 cm。曲魂和厉飞雨复验的是上述彩版的正常玩法机位，近景留验仍按关卡 A 的未过项目跟进。


## 凌啸风蒙面 V5 三档

蒙面版本使用已验静态 A 的原模型。播放低收膝轻跳，倒地后仅处理穿过地面的下袍蒙皮。更改前中、远档有 1 帧和 8 帧下穿超过 2.5 厘米。更改后前后斜角各 360 帧，三档都在 2.5 厘米以内。

```bash
for lod in 0 1 2; do
  export S4_CHARACTER="ling-xiao-feng-masked-lod$lod"
  tools/asset_pipeline/tests/s4_next_humanoids/run.sh build
  tools/asset_pipeline/tests/s4_next_humanoids/run.sh play review-front -s4GameFrontView
  tools/asset_pipeline/tests/s4_next_humanoids/run.sh play review-rear
done
```

各档的回执写在 `gameplay-check-masked-lod0`、`gameplay-check-masked-lod1` 和 `gameplay-check-masked-lod2`。
