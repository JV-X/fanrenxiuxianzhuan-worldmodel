# Qwen4 本地部署与压测

## 使用本机服务

- 模型名使用 `qwen4-35b-a3b`。
- 浏览器打开 `http://127.0.0.1:8088/`。OpenAI 兼容客户端将 Base URL 填为 `http://127.0.0.1:8088/v1`。
- 服务监听本机回环地址，由 `local.qwen4.llama-server` 在用户登录后启动。服务闲置 15 分钟后释放模型内存，下次生成会重新载入。
- 权重保存在 `~/Library/Application Support/Qwen4/models`。两份模型分片加图像组件共约 33.6 GiB，已按发布源的 SHA-256 核对。

## 部署配置

2026 年 12 月 4 日在 64 GB 统一内存的 Apple M1 Max 上部署 Unsloth 的 `UD-Q4_K_M` 混合 4 bit GGUF 和 `mmproj-BF16.gguf`。推理使用 llama.cpp `b12977`、Metal、Flash Attention 和连续批处理。服务配置 8 个请求槽，共享 65,536 token 的上下文空间，单路最多使用 49,152 token，输入和输出共用。模型的 n-gram 词组表按需从映射文件读取，降低常驻内存。[官方模型卡](https://huggingface.co/Qwen/Qwen4-35B-A3B) [量化权重](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF/tree/85a51187d937d87d799be9a10fa30732ee31432c/UD-Q4_K_M) [llama.cpp 发布版本](https://github.com/ggml-org/llama.cpp/releases/tag/b12977)

同一接口通过了中文答题、纯色图片识别和 3 秒 MP4 识别。视频从红色切换到蓝色，模型正确按顺序返回两种颜色。FFmpeg 按 4 帧每秒采样。视频时长会受分辨率、采样率和上下文限制。本次验证覆盖短视频画面，接口的音频能力关闭。

将下面命令中的路径改成你的 MP4 路径，即可把本地视频交给模型。

```bash
python3 - "/path/to/video.mp4" <<'PY'
import base64
import json
import sys
from pathlib import Path
from urllib.request import Request, urlopen

encoded = base64.b64encode(Path(sys.argv[1]).read_bytes()).decode()
body = {
    "model": "qwen4-35b-a3b",
    "messages": [{"role": "user", "content": [
        {"type": "video_url", "video_url": {"url": "data:video/mp4;base64," + encoded}},
        {"type": "text", "text": "按时间顺序描述视频中发生的主要变化。"},
    ]}],
    "reasoning_effort": "none",
    "max_tokens": 512,
}
request = Request(
    "http://127.0.0.1:8088/v1/chat/completions",
    data=json.dumps(body).encode(),
    headers={"Content-Type": "application/json"},
)
with urlopen(request, timeout=180) as response:
    print(json.load(response)["choices"][0]["message"]["content"])
PY
```

## WorkBuddy 接入

在 WorkBuddy 的「设置 → 模型」中添加 OpenAI 兼容的自定义模型。接口地址填写 `http://127.0.0.1:8088/v1/chat/completions`，模型名称填写 `qwen4-35b-a3b`。API Key 一栏填写任意本机占位文字。输入上限填 `45056`，输出上限填 `4096`，启用工具调用和图片输入。

在新建任务的模型菜单中选择 `qwen4-35b-a3b`。标题和会话摘要等辅助任务也可在「设置 → 模型 → 辅助任务模型」中选用它。WorkBuddy 的辅助模型失效时会按应用内置规则回退。

WorkBuddy 会把工具和技能说明一起送入模型。本机 LaunchAgent 启用了 `LLAMA_ARG_KV_UNIFIED=1` 和 `LLAMA_ARG_KV_UNIFIED_PER_SLOT=49152` 来容纳这些说明。多个请求共享同一份容量。WorkBuddy 5.11.3 的新任务实测收到预期回复。本机服务处理了 30,311 个输入 token，WorkBuddy 显示整个任务用时 1 分 25 秒。

## Pi 接入

本机已安装 Pi 1.8.0。在终端进入要处理的目录，运行 `pi` 即可。用户配置位于 `~/.pi/agent/models.json` 和 `~/.pi/agent/settings.json`。默认模型为 `qwen-local/qwen4-35b-a3b`，通过 `http://127.0.0.1:8088/v1` 请求本机服务。Pi 将单次输出上限设为 4,096 token。[Pi 模型配置](https://github.com/earendil-works/pi/blob/v1.8.0/packages/coding-agent/docs/models.md)

Pi 启动时启用读文件、运行终端命令、编辑和写文件四项工具，关闭思考，不自动加载全局技能目录或内置 MCP。项目的 `AGENTS.md` 照常读取。可以用 `/thinking` 调整思考档位，用 `pi --skill /path/to/SKILL.md` 为本次启动加载指定技能。

正式配置已验证文字回复、`read` 工具和图片输入。本项目目录下的短文本验证首轮输入 1,580 token，从启动 Pi 到得到回复用时 4.75 秒。

## 复测

```bash
python3 scripts/bench-qwen4.py --output /tmp/qwen4-bench.jsonl
```

下表记录的是启用共享上下文之前的压测，彼时每个请求槽固定分配 8,192 token。在模型预热后并发发送相同的短请求，关闭思考和输入缓存，每次输入 65 token，生成 128 token。每个并发档位分别用中文说明和 Python 代码两类题目各做 3 批。首字等待从客户端发出请求计到第一段正文。单路输出速度使用服务端生成计时。总吞吐用整批输出 token 除以从首个请求发出到最后一个请求结束的时间。结果适用于本次短文本负载。

中位数结果如下。速度单位是 token/秒，首字等待单位是秒。

| 配置 | 并发 | 首字等待 | 单路输出 | 总吞吐 |
| --- | ---: | ---: | ---: | ---: |
| 基线 | 1 | 0.49 | 29.44 | 26.65 |
| 基线 | 2 | 0.82 | 21.65 | 38.19 |
| 基线 | 4 | 1.12 | 13.24 | 47.66 |
| 基线 | 8 | 2.02 | 7.46 | 53.73 |
| MTP 深度 1 | 1 | 0.58 | 30.23 | 26.80 |
| MTP 深度 1 | 2 | 0.93 | 20.58 | 36.15 |
| MTP 深度 1 | 4 | 1.26 | 13.13 | 46.32 |
| MTP 深度 1 | 8 | 1.80 | 7.13 | 52.15 |
| MTP 深度 2 | 1 | 0.63 | 26.90 | 24.20 |
| MTP 深度 2 | 2 | 0.96 | 18.06 | 32.12 |
| MTP 深度 2 | 4 | 1.30 | 9.74 | 35.66 |
| MTP 深度 2 | 8 | 1.85 | 6.09 | 44.73 |

服务默认使用基线配置。它在本机这组负载下的总吞吐最高。MTP 深度 1 保留在 `run.sh` 中，可以手动运行 `run.sh mtp1 on` 对比单路请求。MTP 深度 2 在这台机器上没有带来速度收益。
