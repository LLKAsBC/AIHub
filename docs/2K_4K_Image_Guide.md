# AIHub 本地 2K / 4K 高清生图极简教程

> 面向 **8 GB ~ 16 GB 显存**的个人显卡（如 RTX 4060 / 3060 / 4070）。
> **设计原则：不搞复杂参数面板**——普通模式直接选「预设」+ 写提示词即可出 1K / 2K / 4K 成图；需要折腾节点时随时点 **`原生界面`** 打开 ComfyUI WebUI，导出的 API 预设也能一键导入回 AIHub 复用。

---

## 一、核心原理：为什么 8G 显存也能稳出 2K / 4K？

扩散模型都是在 **1K 级别**（`832×1216` / `1344×768`）训练的，直接把宽高拉到 4K 会**爆显存 + 画面崩坏**。
AIHub 内置的 2K / 4K 预设已经把下面三步封装好，你无需手动配置任何参数：

```mermaid
flowchart LR
    A["1. 1K 稳构图<br/>(832×1216 / 1344×768)"] --> B["2. 2K 潜空间精修 (Hires.fix)<br/>放大 1.5x · 低重绘 0.42<br/>真正补出眼神/发丝/纹理细节"]
    B --> C["3. 4K AI 无损超分<br/>RealESRGAN / 4x-UltraSharp<br/>3~5 秒锐化至长边 3840px"]
```

---

## 二、3 步上手：普通模式选预设，只写提示词

1. **启动引擎**：在 AIHub 左侧选中 **ComfyUI** → 点击右上角 **`启动 / 连接`**。
2. **选择预设**：在 **预设** 下拉框中任选其一（全部存放在 `presets/comfyui/`，可直接复制进你的 `workflows` 目录，或点击 **`导入 WebUI 预设`** 一键导入）：
   - `01_二次元_日常极速_1K.json` — 日常快速抽卡（`832×1216`，约 20 秒/张）
   - `02_二次元_2K高清精修.json` — 2K 细节精修（`1248×1824`，发丝与五官细节大幅提升）
   - `03_二次元_4K超清终稿.json` — **2K 精修 + 4K AI 超分**（`2624×3840`，二次元终稿首选）
   - `04_Krea2_高精二次元_4K极速.json` — **Krea 2 Turbo + 3 重精绘二次元 LoRA + 4K 超分**（10 步约 50 秒，`3840×2192`，中英自然语言）
   - `05_Krea2_极致4K_2K精修+剧场版.json` — **Krea 2 + 剧场版光影 LoRA + 2K 潜空间补细节 + 4K 超分**（高精度终稿）
   - `06_图生图_垫图精修_2K.json` — 选一张参考图 + 写提示词，保留构图重绘或换画风至 2K
3. **（可选）附加角色 / 画风 LoRA**：
   - 任何 1K / 2K / 4K 预设都可在 **`附加 LoRA`** 下拉框中额外叠加一个你的角色 LoRA（**不会覆盖**预设自带的细节 LoRA），列表会自动过滤掉不兼容架构的 LoRA 并把 `[角色]` 置顶；选中后点击 **`+ 插入触发词`** 即可一键填入。
4. **（可选）垫图图生图（基于已有图片转画风 / 精修）**：
   - 选择含 `垫图` / `图生图` 的预设时，界面会自动弹出 **`参考图 [选择图片]`** 栏；选入已有角色图或草图，AIHub 会自动上传给 ComfyUI，保留原构图/配色重绘成目标画风或高清 2K 成图。
5. **写提示词 → 选张数 → 生成**：
   - 预设已内置高质量起手词与通用负向词，你**只需要输入画面主体描述**（注意：`NoobAI-XL / Illustrious` 预设请写英文 Danbooru 标签；`Krea 2` 预设可直接写中文自然语言）。
   - 右下角可将 **`张数`** 设为 `1 ~ 20 张`（逐张自动换随机种子排队，不增加显存峰值），点击 **`生成图片`**，完成后在下方任务队列双击预览原图。
   - **预设详情速查**：任务队列正上方的「当前预设配置」面板会实时显示所用底模、内置 LoRA 与下载兼容 LoRA 需筛选的架构。

---

## 三、如何把自己调好的 ComfyUI WebUI 流程做成预设？

1. 在 AIHub 点右上角 **`原生界面`** 打开 ComfyUI 网页，自由搭好你的底模、多 LoRA、Hires.fix 或 4K 超分节点。
2. 在 ComfyUI 顶部菜单选择 **`工作流 → 导出 (API)`** 保存为 `.json`（注意是 **API 格式**，不是普通画布保存）。
   - 小技巧：如果在正向提示词框里写上 `masterpiece, best quality, {{prompt}}`，AIHub 会保留你的起手词，只把 `{{prompt}}` 替换成你每次输入的内容；不写 `{{prompt}}` 也没关系，AIHub 会自动顺着连线定位提示词节点！
3. 回到 AIHub 普通模式，点 **`导入 WebUI 预设`** 选中刚才导出的 JSON，以后每次只需选预设 + 写提示词即可复用。

---

## 四、配套模型清单与目录位置

将模型放入对应目录（ComfyUI 通过 `extra_model_paths.yaml` 或 `ComfyUI/models/` 读取）：

| 预设所需模型 | 存放目录 | 推荐文件 | 大小 |
|---|---|---|---|
| 二次元底模 | `Models/Image/Checkpoints/` | `NoobAI-XL-v1.1.safetensors` | 6.7 GB |
| 细节强化 LoRA | `Models/Image/Lora/Aesthetic/` | `detail-slider-lora-illustrious-xl.safetensors`<br>`AddMicroDetails_Illustrious_v1.safetensors` | 8 MB<br>218 MB |
| Krea 2 极速底模 (可选) | `Models/Image/DiffusionModels/` | `krea2_turbo_nvfp4.safetensors` | 7.2 GB |
| Krea 2 配套编码器/VAE | `TextEncoders/` & `VAE/` | `qwen3vl_4b_fp8_scaled.safetensors`<br>`qwen_image_vae.safetensors` | 4.9 GB<br>243 MB |
| Krea 2 复古画风 LoRA | `Models/Image/Lora/Krea2/` | `krea2_retroanime.safetensors` | 448 MB |
| **4K 超分模型** | `Models/Image/Upscale/` | `RealESRGAN_x4plus_anime_6B.pth`（二次元首选）<br>`4x-UltraSharp.pth`（通用/写实首选） | 18 MB<br>64 MB |

---

## 五、不同硬件耗时参考 & 防爆内存提醒

| 硬件档位 | 1K 抽卡 | 2K 精修 | 4K 终稿（2K+4K超分） |
|---|---|---|---|
| **8 GB 显存 + 16 GB 内存**（如 RTX 4060 Laptop） | ~25 秒 | ~65 秒 | ~75 秒（已内置分块 VAE，不爆显存） |
| **12 GB 显存**（如 RTX 3060 12G / 4070） | ~15 秒 | ~40 秒 | ~45 秒 |
| **16 GB+ 显存**（如 RTX 4080 / 4090） | ~8 秒 | ~22 秒 | ~25 秒 |

- **16 GB 内存防 OOM**：在 AIHub **设置 → ComfyUI** 保持勾选 **`16GB 内存优化`**（自动附加 `--cache-none --fast-disk`，每次生图后自动释放缓存，同时兼容旧版 `.pth` 超分模型）。
- **自定义底模与额外 LoRA**：所有预设均支持在普通模式的 **`附加 LoRA`** 下拉框叠加额外角色/画风 LoRA（不覆盖预设内置 LoRA）；如需深度调整节点参数（如图生图重绘幅度 `denoise`），可点右上角 **`原生界面`** 修改后导出为新预设复用。
