"""Read-only, layout-agnostic discovery of local AI installations.

Works across arbitrary user folder structures (modular ~/AI/Engines+Models,
StabilityMatrix, portable ComfyUI/InvokeAI, standalone model folders, etc.)
by matching file fingerprints rather than hardcoding directory layouts.
No imports of discovered packages, no shell calls, no file moves.
"""
import json
import os
import shutil
from pathlib import Path

LABELS = {
    'comfy_python': 'ComfyUI · Python',
    'comfy_main': 'ComfyUI · main.py',
    'workflows': 'ComfyUI · API 工作流目录',
    'invoke_root': 'InvokeAI · 运行目录',
    'invoke_exe': 'InvokeAI · 服务端',
    'kobold': 'KoboldCpp · 程序',
    'llms': '语言模型目录',
    'design': 'VoiceDesign · 权重',
    'audio_cli': 'audio.cpp · 程序',
    'gsv_dir': 'GPT-SoVITS · 引擎目录',
    'voice_studio_dir': 'VoiceStudio · 配音界面',
}

_NON_LLM_GGUF_HINTS = (
    'voicedesign', 'qwen3tts', 'qwen3-tts', 'voxcpm', 'tts', 'vocoder',
    'mmproj', 'tokenizer', 'umt5', 't5-xxl', 't5xxl', 'clip',
    'flux', 'sdxl', 'lora', 'vae', 'controlnet',
)


def _looks_like_api_workflow(path: Path) -> bool:
    try:
        if path.stat().st_size > 4_000_000 or path.stat().st_size < 16:
            return False
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
        return (
            isinstance(raw, dict)
            and bool(raw)
            and 'nodes' not in raw
            and all(isinstance(n, dict) and 'class_type' in n and isinstance(n.get('inputs'), dict) for n in raw.values())
        )
    except (OSError, ValueError, TypeError):
        return False


def _is_llm_gguf_name(filename: str) -> bool:
    low = filename.lower()
    if not low.endswith('.gguf'):
        return False
    compact = low.replace('_', '').replace('-', '')
    return not any(h.replace('_', '').replace('-', '') in compact for h in _NON_LLM_GGUF_HINTS)


def scan(folder):
    root = Path(folder).expanduser().resolve()
    private = {'voices', 'voicelibrary', 'voiceoutput', '参考音频'}
    if any(part.casefold() in private for part in root.parts):
        raise ValueError('自动查找跳过音频库和成品目录，请选择软件安装目录。')
    if not root.is_dir() or root == Path(root.anchor) or root == Path.home():
        raise ValueError('请选择存放 AI 软件的目录，例如 ~/AI 或安装根目录。')

    paths = {k: [] for k in LABELS}
    seen = []

    def add(key, path):
        path = Path(path).absolute()
        if str(path) not in paths[key]:
            paths[key].append(str(path))

    def exe(k, p):
        if p.is_file() and os.access(p, os.X_OK):
            add(k, p)

    def flag(name):
        if name not in seen:
            seen.append(name)

    for name, key in [('koboldcpp', 'kobold'), ('audiocpp_cli', 'audio_cli'), ('invokeai-web', 'invoke_exe')]:
        command = shutil.which(name)
        if command:
            exe(key, Path(command))

    # NOTE: Do NOT skip 'models'/'engines'/'workflows' so layout-agnostic scanning
    # discovers Models/LLM, Models/Audio, Engines/*, Workflows/AIHub_API, AND legacy layouts.
    skip = private | {
        'output', 'outputs', 'input', 'images', 'logs', 'cache', '_python',
        'node_modules', '__pycache__', 'site-packages', 'assets', 'custom_nodes',
        'checkpoints', 'lora', 'loras', 'vae', 'embeddings', 'controlnet',
        'diffusionmodels', 'diffusion_models', 'textencoders', 'text_encoders',
        'upscale', 'realesrgan', 'esrgan', 'lib', 'dist-packages',
        'pretrained_models', 'site', 'docs', 'venv', 'env', 'runtime', 'tests',
    }
    count = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        p = Path(directory)
        count += 1
        if count > 2000:
            flag('已到达 2000 个目录上限，可选择更具体的路径。')
            break
        dirs[:] = sorted(
            d for d in dirs
            if not d.startswith('.') and d.lower() not in skip
            and len(p.relative_to(root).parts) < 5 and not (p / d).is_symlink()
        )
        low = p.name.casefold()

        # ComfyUI fingerprint
        if 'main.py' in files and ((p / 'comfy').is_dir() or 'comfyui' in low):
            flag('ComfyUI · 连接后通过软件读取底模和 LoRA')
            add('comfy_main', p / 'main.py')
            for env in ('venv', '.venv', 'env'):
                for py in ('python', 'python3', 'python.exe'):
                    f = p / env / ('Scripts' if py.endswith('.exe') else 'bin') / py
                    if f.is_file() and os.access(f, os.X_OK):
                        add('comfy_python', f)
                        break
            for emb in (p / 'python_embeded' / 'python.exe', p.parent / 'python_embeded' / 'python.exe'):
                if emb.is_file():
                    add('comfy_python', emb)

        # InvokeAI fingerprint
        if 'invokeai.yaml' in files:
            flag('InvokeAI · 连接后读取已登记的本地模型')
            add('invoke_root', p)
        if 'invokeai' in low or 'invokeai.yaml' in files:
            for env in ('venv', '.venv', 'env', ''):
                exe('invoke_exe', p / env / 'bin' / 'invokeai-web')
                exe('invoke_exe', p / env / 'Scripts' / 'invokeai-web.exe')

        # Fooocus fingerprint (if user has one)
        if 'fooocus' in low and 'webui.py' in files:
            flag('Fooocus · 可通过原版界面连接已启动的服务')

        # GPT-SoVITS fingerprint
        if 'api_v2.py' in files and 'webui.py' in files:
            flag('GPT-SoVITS · 检测到角色配音推理引擎')
            add('gsv_dir', p)

        # VoiceStudio fingerprint (read-only; never executes scripts)
        if 'studio_server.py' in files and (p / 'scripts/start_dubbing.sh').is_file():
            flag('VoiceStudio · 检测到本地配音工作室')
            add('voice_studio_dir', p)
            dirs.clear()

        # LLM GGUF directory fingerprint (both legacy folder names and generic GGUF dirs)
        if low in ('koboldcpp', 'koboldcpp-linux', 'koboldcpp_models'):
            flag('KoboldCpp · 语言模型文件由本地程序加载')
            add('llms', p)
        elif any(_is_llm_gguf_name(fn) for fn in files):
            flag('语言模型目录 · 检测到 GGUF 权重')
            add('llms', p)

        # ComfyUI API workflows directory fingerprint
        json_files = [fn for fn in files if fn.lower().endswith('.json') and not fn.startswith('.')]
        if json_files and ('workflow' in low or 'aihub_api' in low or 'api' in low):
            if any(_looks_like_api_workflow(p / fn) for fn in json_files[:8]):
                flag('工作流目录 · 检测到标准 ComfyUI API JSON')
                add('workflows', p)

        # Executables & VoiceDesign GGUF
        for name in sorted(files):
            n = name.lower().removesuffix('.exe')
            if n == 'audiocpp_cli':
                exe('audio_cli', p / name)
            if n == 'invokeai-web':
                exe('invoke_exe', p / name)
            if n == 'koboldcpp' or (n.startswith('koboldcpp-linux') and '.' not in n):
                exe('kobold', p / name)
            if n.endswith('.gguf') and 'voicedesign' in n.replace('-', '').replace('_', '') and 'qwen' in n:
                add('design', p / name)

    return {k: v for k, v in paths.items() if v}, seen
