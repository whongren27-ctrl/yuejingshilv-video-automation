# 越境食旅 AI 视频自动化控制台（v1）

👉 **在线直接点开操作网址（GitHub Pages）**：**https://whongren27-ctrl.github.io/yuejingshilv-video-automation/**
> - 在你的 **Mac mini** 上打开该网址时，会自动探测并直连本机后台（`127.0.0.1:8788`），直接使用 Chrome 自动填词、自动下载归档与本地 FFmpeg 配音合成；
> - 在任何**其他电脑、手机或未开后台**时打开该网址，会自动运行**纯浏览器可操作模式**（支持导入/解析 ChatGPT 脚本、三道审核闸门、断点保存、一键复制整套 12 镜 Flow Agent 指令、Canvas 模拟分镜图及导出 Antigravity 后期任务书）。

面向 macOS 本地运行的 **ChatGPT 结构化脚本导入 ➔ Google Flow 分镜生图/图生视频与自动拉取归档 ➔ Google Antigravity 配音字幕后期合成** 全链路串联工作台。

## 核心特性

1. **零收费 API · 100% 复用现有会员**
   - **脚本环节**：内置 ChatGPT 标准提示词模板，支持一键粘贴或上传 GPT 输出的 `JSON` / `YAML` / `Markdown` 分镜任务（兼容嵌套项目元数据与统一视觉风格定义），无需接入 OpenAI 收费 API。
   - **视觉生成环节**：通过 macOS 原生 AppleScript（及可选 Manifest V3 本地 Chrome 扩展）直连用户日常已登录的 **Google Chrome (`flow.google.com`)**：
     - 支持 **「整套 12 镜生图词 / 图生视频词一键打包填入 Flow Agent」**（兼容 Flow `ProseMirror` 编辑器原生 `ClipboardEvent` 事务与 `TrustedHTML` 安全策略）；
     - 支持 **「免切屏逐镜智能接力填词队列」**（上一镜生成结束自动填入下一镜提示词）；
     - 支持 **「一键从 Flow 画布自动下载全部视频并按 `S01~S12` 规范重命名归档入库」**，彻底免去手动逐个下载与重新上传。
   - **后期合成环节**：
     - 自动生成完整的 **Google Antigravity 后期任务包**（`ANTIGRAVITY_POST_TASK.md` + `post_manifest.json` + 一键执行脚本），并支持直连本机 `agy` CLI 或唤起 Antigravity 桌面端；
     - 内置 **本地零收费快速合成引擎**：免费 `edge-tts`（`zh-CN-XiaoxiaoNeural`，离线自动回退 macOS `say`）+ Pillow 苹方双行透明字幕层（**重点词芥末黄高亮** + 轮换防盗水印）+ 静态 `ffmpeg` 合成 `1080×1920` 带字幕成片、无字幕纯净版及 `.srt` / `.ass` 字幕文件。

2. **三道人工审核节点 & 断点续传 & 积分安全锁**
   - 默认保留 **① 选题与脚本审核 ➔ ② 分镜图片审核 ➔ ③ 后期成片审核** 三道闸门；
   - 首次触发实际 Flow 操作前强制弹出人工确认锁，并提供 **零积分模拟素材生成器** 供日常开发与流程测试；
   - 每次镜头状态变更均通过 `os.replace` 原子写入 `state.json`，中断重启后自动自检磁盘文件并精确恢复至待续传镜头。

3. **隐私与平台合规边界**
   - 绝不读取、复制或输出任何浏览器 Cookie、密码或登录令牌；
   - 严格遵守 Google Flow 前端 `event.isTrusted` 真人点击校验与 reCAPTCHA Enterprise 安全机制，不伪造底层硬件点击，保护 Google AI Pro 账号安全。

---

## 快速启动

### 1. 环境准备（macOS + Python 3.11+ / `uv`）

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
```

在日常使用的 **Google Chrome** 顶部菜单栏勾选一次：
**`显示` ➔ `开发者` ➔ `允许 Apple 事件中的 JavaScript`**（开启本地直连自动填词）。

### 2. 启动控制台

- **双击启动**：在 Finder 中双击 `启动越境食旅自动化.command`（自动选择空闲端口并打开浏览器）。
- **命令行启动**：
  ```bash
  ./.venv/bin/python -m uvicorn app.server:app --host 127.0.0.1 --port 8788
  ```
  浏览器访问：`http://127.0.0.1:8788`

### 3. 运行零积分全流程验收测试

```bash
./.venv/bin/python tests/verify_e2e_zero_credit.py
```

---

## 项目工程与生成物目录结构

```text
yuejingshilv-video-automation/
├── app/
│   ├── server.py               # FastAPI 本地服务端与 REST 接口
│   ├── models.py               # 项目、审核闸门与镜头级断点状态模型
│   ├── task_parser.py          # ChatGPT JSON / YAML / Markdown 多格式解析器
│   ├── storage.py              # 原子持久化 state.json 与中断自检恢复
│   ├── chrome_applescript.py   # 正常 Chrome Flow ProseMirror 自动填词与批量下载
│   ├── flow_queue.py           # Flow Agent 整包指令与免切屏逐镜智能接力队列
│   ├── ext_bridge.py           # 可选 Chrome Manifest V3 扩展通信桥
│   ├── asset_matcher.py        # 下载目录自动监听、镜头匹配与规范重命名归档
│   ├── antigravity_bridge.py   # Antigravity 后期任务书生成与 agy CLI 提交通道
│   ├── local_composer.py       # 免费 Edge-TTS 配音 + 双行高亮字幕 + FFmpeg 合成
│   └── mock_generator.py       # 零积分本地模拟分镜图与推镜视频生成器
├── chrome_extension/           # 可选 Chrome 本地桥接扩展 (Manifest V3)
├── static/index.html           # 单页可视化操作控制台界面
├── examples/                   # 内置 ChatGPT 结构化脚本示例 (.json / .md)
├── tests/                      # 零积分端到端自动化验收测试
└── projects/                   # 各期视频工程目录（默认已加入 .gitignore）
```
