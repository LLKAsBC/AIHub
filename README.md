# AIHub

> **轻量级原生桌面本地 AI 总控台与多引擎工作站**（PySide6 + FastAPI）  
> 把分散在本地的 **对话（LLM）· 图像（ComfyUI / InvokeAI / SD.cpp / Forge）· 配音（Qwen3-TTS / GPT-SoVITS）** 收进同一个界面：统一显存调度、硬件自适应防 OOM、复杂生图工作流预设化，随时切换原生 WebUI。

---

## 核心特性

### 1. 硬件感知与显存/内存统一调度
- **5 档硬件自适应配参**：启动时自动检测 NVIDIA 显存与系统内存，为各引擎给出默认上下文、KV 量化、分块解码与防 OOM 策略。
- **互斥模式 / 并发模式自由切换**：
  - **小显存设备（如 8 GB 显存 + 16 GB 内存）**：默认开启互斥启用，切换工具时自动停用上一个 GPU 进程；支持 GGUF 显存自动估算与 GPU/RAM 混合卸载层数，ComfyUI 自动附加 `--cache-none --fast-disk` 并在出图后主动释放缓存。
  - **大显存/大内存主机**：可在设置中关闭互斥保护，同时运行本地对话（T2T）与生图（T2I）引擎，实现本地提示词翻译/扩写 → 联机出图的完整离线链路。
- **常驻监控侧边栏**：左侧栏实时显示显存占用、系统内存与引擎运行状态，跨标签页始终可见。

### 2. 开箱即用的本地对话工作台
- 内置 **llama.cpp** 官方二进制按需下载（带 SHA-256 校验）与 **KoboldCpp** / **Ollama** 等 OpenAI 兼容服务接入。
- 独立的三栏 **`对话 · 专业工作台`** 标签页：本地 JSON 多会话持久化、真实 SSE 流式 Markdown 渲染、角色卡预设、16K+ 长上下文与 KV 缓存量化（`q8_0` / `q4_0`）、截断检测与一键续写、多模态 `mmproj` 贴图。

### 3. 极简生图预设 + 原生 WebUI 双轨体验
- **普通模式选预设，只写提示词**：支持直接导入 ComfyUI WebUI 通过 **`工作流 → 导出 (API)`** 导出的标准 JSON（零私有格式，自动拓扑追踪提示词与参考图节点，也兼容内嵌质量起手词的 `{{prompt}}` 模板）。
- **附加 LoRA 自动叠加 & 兼容性检测**：在 1K / 2K / 4K 任意预设上均可额外串联角色/画风 LoRA（不覆盖预设内置细节 LoRA）；只读 `.safetensors` 文件头（`<1 ms`）自动识别架构兼容性（SD 1.5 / SDXL·Illustrious / Krea 2 / Flux）、自动分类（`角色` / `画风` / `细节/光影` / `内容/概念`）并提取触发词一键插入。
- **预设详情常驻面板 & 连续出图**：任务队列上方直接展示当前预设所用底模、内置 LoRA、配套权重与 LoRA 架构下载指南；支持 `1 ~ 20` 张逐张排队自动换种子生成（不增加显存峰值）。
- **独立窗口原生界面**：需要深度连节点或画布编辑时，点击 **`原生界面`** 在独立副窗口按需加载 ComfyUI / InvokeAI / VoiceStudio 等原版 WebUI。

### 4. 本地语音合成与音轨编辑
- 支持 `audio.cpp`（Qwen3-TTS VoiceDesign）按任务加载与释放，内置波形音轨裁剪、音高/语速调整与导出；支持托管接入本地 `GPT-SoVITS` + `VoiceStudio`。

### 5. 任意目录结构兼容 & 本机安全边界
- **不绑定固定目录**：通过「扫描引擎 / 扫描模型」自动识别本机已安装的软件与权重（跳过缓存、venv 与个人隐私目录），可自由增删和命名侧边栏引擎卡片。
- **纯本机通信**：后端仅监听 `127.0.0.1:8766`，附带会话令牌与 `Origin` / `Sec-Fetch-Site` 校验；支持作为本机 MCP Server（`--mcp`）供外部 Agent 调用。

---

## 快速开始

### 方式一：下载发行包（推荐）
1. 前往 [Releases](https://github.com/LLKAsBC/AIHub/releases) 下载对应平台的发行包（Linux 提供单文件 `AIHub-1.0-x86_64.AppImage`）。
2. Linux 赋予可执行权限后双击运行：
   ```bash
   chmod +x AIHub-1.0-x86_64.AppImage
   ./AIHub-1.0-x86_64.AppImage
   ```
3. 首次打开点击左侧 **`扫描引擎`** / **`扫描模型`** 指向你的 AI 软件与模型目录，或直接点 **`＋ 添加引擎`** 创建卡片。

### 方式二：从源码运行（Python 3.12+）
```bash
git clone https://github.com/LLKAsBC/AIHub.git
cd AIHub
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python launch.py
```

### 打包 Linux AppImage
```bash
bash packaging/release.sh 1.0
# 产物位于 releases/AIHub-1.0-x86_64.AppImage
```

---

## 文档与内置预设

- **[2K / 4K 本地生图极简教程](docs/2K_4K_Image_Guide.md)**：面向 8G ~ 16G 显存的 1K 构图 → 2K 潜空间精修 → 4K 超分完整流程与参数速查表。
- **[内置 ComfyUI API 预设](presets/comfyui/)**：含 6 套即用预设（二次元 1K / 2K / 4K、Krea 2 高精 4K 极速与精修版、2K 图生图），可直接在 AIHub 点「导入 WebUI 预设」加载。
- **[开发文档与长期路线图](docs/DEVELOPMENT.md)**：系统架构、模块说明、当前已知短板与长期演进规划（含 T2T→T2I 本地联动、代码重构与多端适配）。

---

## 运行测试

```bash
QT_QPA_PLATFORM=offscreen .venv/bin/python tests/image_pro_test.py
QT_QPA_PLATFORM=offscreen .venv/bin/python tests/adapters_and_cards.py
.venv/bin/python tests/workflows_and_discovery.py
```

---

## 第三方组件与许可

- 本项目不包含任何模型权重或推理引擎二进制文件；内置可选引擎通过 `packages.json` 从官方上游 Release 拉取并校验 SHA-256。
- 第三方依赖许可说明见 [THIRD-PARTY.txt](THIRD-PARTY.txt)（PySide6 / Qt WebEngine 遵循 LGPLv3，发行包以动态链接目录形式分发）。
- 本项目源码基于 [GNU Affero General Public License v3.0 (AGPL-3.0)](LICENSE) 开源。
