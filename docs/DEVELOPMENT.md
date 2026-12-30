# AIHub 开发文档与长期演进路线图

> 本文档面向长期维护者与贡献者，记录 AIHub 的工程架构、模块职责、当前已知短板，以及面向未来多模态与新一代本地模型的演进方向。

---

## 一、整体架构

AIHub 采用 **「原生 Qt 桌面前端 + 单进程本机 FastAPI 调度后端 + 外部/内置推理进程托管」** 架构：

```mermaid
flowchart TB
    UI["PySide6 原生桌面 (desktop.py / chat_pro.py / voice_track.py)"]
    API["本机调度服务 hub.py (FastAPI · 127.0.0.1:8766 · 单 GPU 串行队列)"]
    MGR["资源与进程管理器 devices.py (显存预算 · 互斥/并发 · 硬件自适应)"]
    ENG1["内置二进制引擎<br/>llama.cpp / sd.cpp / audio.cpp / FFmpeg"]
    ENG2["外部高级引擎托管<br/>ComfyUI / InvokeAI / KoboldCpp / Forge / Ollama / GPT-SoVITS"]
    WEB["独立副窗口 WebEngine (studio.py · 按需加载原版 WebUI)"]

    UI -- "HTTP + 会话令牌 (.session)" --> API
    UI -. "原生界面按钮" .-> WEB
    API --> MGR
    MGR --> ENG1
    MGR --> ENG2
    WEB -. "直连 127.0.0.1 端口" .-> ENG2
```

### 核心设计原则
1. **代码与模型/引擎彻底解耦**：程序本体不内置权重、不硬编码目录路径；所有用户数据归档至 `AIHUB_HOME`（Linux 默认 `~/.local/share/AIHub`，支持随便携盘/AppImage 管理器迁移）。
2. **不造重型 WebUI 的轮子**：复杂节点画布与专业精修交给原软件的 **`原生界面`**，AIHub 专注做好**统一资源调度、极简预设入口、跨引擎协作**。
3. **低配友好、高配不设限**：8G 显存 / 16G 内存默认开启互斥与低内存策略防止 OOM；大显存主机关闭互斥后可并行常驻多个模型服务。

---

## 二、代码模块索引

| 文件 | 职责说明 |
|---|---|
| `launch.py` | 统一入口：桌面模式、`--service` 后台模式、`--mcp` 本机 MCP 服务模式 |
| `hub.py` | FastAPI 本机调度服务、鉴权中间件、串行任务队列 `Q`、SSE 流式对话接口、ComfyUI 任务提交流程 |
| `devices.py` | 5 档 `hardware_profile()` 硬件自动推荐、GGUF 显存估算与混合卸载（`chat_plan`）、各引擎子进程启停与互斥调度 |
| `enginekit.py` | 数据目录管理、`gguf_meta()` / `safetensors_meta()` 文件头极速解析、`lora_compatible()` 兼容判定、官方二进制校验下载 |
| `workflows.py` | 零私有格式 ComfyUI API 工作流分析器、拓扑追踪提示词/参考图、内嵌 `{{prompt}}` 替换、动态附加 LoRA 节点串联 |
| `image_graph.py` | 本地图像模型/LoRA/超分目录扫描（支持 `extra_model_paths.yaml`）与标准 ComfyUI API 图构建器 |
| `providers.py` | 外部服务协议适配器（InvokeAI、OpenAI 兼容对话、A1111/Forge、OpenAI TTS、GPT-SoVITS/VoiceStudio、自定义 WebUI） |
| `discover.py` | 目录结构无关的本机 AI 软件与模型扫描器（自动跳过 venv/缓存/隐私目录） |
| `profiles.py` | 侧边栏动态引擎卡片加载与端口冲突校验 |
| `desktop.py` | 主窗口 UI（常驻左侧栏监控、工作台主卡片、预设详情面板、连续出图、任务队列） |
| `chat_pro.py` | 三栏「对话 · 专业工作台」标签页（本地多会话持久化、流式 Markdown、角色卡、截断续写、多模态） |
| `cards_ui.py` / `library_ui.py` | 引擎扫描与卡片管理对话框、模型库与引擎库管理对话框 |
| `voice_track.py` | 基于 QtMultimedia + FFmpeg 的可视化配音音轨编辑器 |
| `studio.py` | 独立副窗口 Qt WebEngine 封装（避免主窗口 Wayland/NVIDIA 切换闪黑） |
| `bridge.py` | 本机 MCP Server 桥接层 |
| `packaging/` | Linux AppImage (`release.sh` / `linux.py`) 与 Windows 便携版 (`windows.py`) 打包脚本 |

---

## 三、已知短板与技术债（优先改进清单）

为了保证项目长期健康演进，以下短板将按优先级逐步偿还：

### P0 · 体验与可用性
- [ ] **底部图片缩略图画廊条**：当前生图结果需在文本队列里双击弹窗查看；计划在任务队列旁新增轻量横向缩略图条，支持悬停放大、一键复用提示词/参数、一键送入图生图预设。
- [ ] **配置与卡片热更新（免重启）**：目前增删引擎卡片或修改设置后需重启 AIHub；计划将后端配置重载与左侧栏卡片刷新改为热生效。
- [ ] **首次启动向导与环境自检**：为陌生用户增加一键检测提示（未装 ComfyUI / 缺超分模型 / 缺 `extra_model_paths.yaml` 时给出清晰定位与一键修复指引）。

### P1 · 工程结构与跨平台
- [ ] **拆分 `desktop.py`（消除单文件膨胀）**：当前 `desktop.py` 超过 1700 行，计划拆分为 `ui/sidebar.py`、`ui/image_panel.py`、`ui/settings_dialog.py`、`ui/queue_panel.py` 等独立模块。
- [ ] **本地回归测试与 Windows 真机验证**：完善本地无头 pytest / UI smoke test，并在 Windows x64 实测手动打包产物与 CUDA/Vulkan 路径兼容（已停用云端自动构建，统一本地手动打包发布）。
- [ ] **预设包与模型清单标准化**：让每个 ComfyUI 预设附带可选的依赖声明，便于用户一键查看缺失权重。

---

## 四、长期演进路线图（顺应 AI 生态发展）

AIHub 的核心定位不会盲目膨胀成全能巨无霸，而是围绕 **「本地多模型编排」** 持续进化：

### 阶段 1 · 本地 T2T → T2I 联动流水线（高配主机多引擎协作）
- **场景**：在大显存/大内存主机上关闭互斥保护后，同时运行本地对话模型（如 Qwen / Gemma）与生图引擎（ComfyUI / Krea 2 / Illustrious）。
- **规划功能**：
  - 生图提示词框旁新增 **`本地 LLM 扩写 / 中译英标签`** 按钮：直接调用 AIHub 已启动的本地 T2T 服务（或用户指定的外部兼容 API），将中文自然语言实时转换为英文 Danbooru 标签（适配 Illustrious/SDXL）或电影级细节描述（适配 Krea 2 / Flux）。
  - 全部推理可在纯离线本机完成，兼顾隐私与自由度。

### 阶段 2 · 插件化适配器与新一代模型跟进
- **新一代架构支持**：随着扩散模型（Krea 2 / Flux 2 / Qwen-Image / Wan 等）和量化格式（NVFP4 / GGUF / FP8）演进，持续更新 `enginekit.py` 的权重头识别、`workflows.py` 的节点拓扑规则以及预设库。
- **外部引擎插件化**：将 `providers.py` 抽象为声明式适配器接口，方便社区以单个 Python 文件或 JSON 扩展新的本地推理引擎（如 vLLM、SGLang、SwarmUI、CosyVoice 等）。
- **多卡 / 异构显存调度**：支持多 GPU 主机按卡分配不同引擎（例如 GPU 0 跑 T2I，GPU 1 常驻 T2T / TTS），进一步释放并发工作流潜力。

### 阶段 3 · 本机 Agent / MCP 深度联动
- 扩展 `bridge.py` 的 MCP 工具集，让外部 AI 编程/自动化客户端可以直接查询可用预设、叠加 LoRA、提交生图/配音任务并取回成品路径，把 AIHub 变成个人电脑上的统一本地算力底座。
