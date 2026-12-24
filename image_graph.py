"""Dynamic multi-LoRA image catalog scanner and ComfyUI API graph builder (SDXL/Illustrious/SD1.5 + Krea 2)."""
from pathlib import Path
import random
from enginekit import safetensors_meta, read

VALID_SAMPLERS = (
    'euler_ancestral', 'euler', 'dpmpp_2m', 'dpmpp_2m_sde', 'dpmpp_sde',
    'dpmpp_2s_ancestral', 'dpmpp_3m_sde', 'uni_pc', 'ddim', 'lcm',
)
VALID_SCHEDULERS = (
    'normal', 'karras', 'simple', 'sgm_uniform', 'exponential', 'beta', 'ddim_uniform',
)


def parse_extra_model_paths(yaml_path: Path) -> dict[str, list[Path]]:
    """Lightweight parser for ComfyUI extra_model_paths.yaml without requiring PyYAML."""
    out: dict[str, list[Path]] = {}
    if not yaml_path.is_file():
        return out
    try:
        lines = yaml_path.read_text('utf-8', errors='replace').splitlines()
    except OSError:
        return out
    base_path: Path | None = None
    in_section = False
    for raw in lines:
        line = raw.split('#', 1)[0].rstrip()
        if not line.strip():
            continue
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        if indent == 0 and stripped.endswith(':'):
            base_path = None
            in_section = True
            continue
        if not in_section or ':' not in stripped:
            continue
        k, v = stripped.split(':', 1)
        k = k.strip().lower()
        v = v.strip().strip('"').strip("'")
        if not v:
            continue
        if k == 'base_path':
            base_path = Path(v).expanduser()
            continue
        for part in v.splitlines():
            part = part.strip()
            if not part:
                continue
            p = Path(part).expanduser()
            if not p.is_absolute() and base_path is not None:
                p = base_path / p
            out.setdefault(k, []).append(p)
    return out


def _model_roots(root: Path, cfg: dict) -> dict[str, list[Path]]:
    roots: dict[str, list[Path]] = {
        'checkpoints': [],
        'diffusion_models': [],
        'loras': [],
        'vae': [],
        'text_encoders': [],
        'upscale_models': [],
    }

    def add(bucket: str, p: Path):
        try:
            rp = p.expanduser().resolve()
        except OSError:
            return
        if rp.is_dir() and rp not in roots[bucket]:
            roots[bucket].append(rp)

    comfy_main = cfg.get('comfy_main', '')
    if comfy_main:
        cdir = Path(comfy_main).expanduser().parent
        extra = parse_extra_model_paths(cdir / 'extra_model_paths.yaml')
        for key, bucket in (
            ('checkpoints', 'checkpoints'),
            ('diffusion_models', 'diffusion_models'),
            ('unet', 'diffusion_models'),
            ('loras', 'loras'),
            ('vae', 'vae'),
            ('text_encoders', 'text_encoders'),
            ('clip', 'text_encoders'),
            ('upscale_models', 'upscale_models'),
        ):
            for p in extra.get(key, []):
                add(bucket, p)
        m = cdir / 'models'
        add('checkpoints', m / 'checkpoints')
        add('diffusion_models', m / 'diffusion_models')
        add('diffusion_models', m / 'unet')
        add('loras', m / 'loras')
        add('vae', m / 'vae')
        add('text_encoders', m / 'text_encoders')
        add('text_encoders', m / 'clip')
        add('upscale_models', m / 'upscale_models')

    ai_root = cfg.get('ai_root', '')
    if ai_root:
        img = Path(ai_root).expanduser() / 'Models' / 'Image'
        add('checkpoints', img / 'Checkpoints')
        add('diffusion_models', img / 'DiffusionModels')
        add('loras', img / 'Lora')
        add('vae', img / 'VAE')
        add('text_encoders', img / 'TextEncoders')
        add('upscale_models', img / 'Upscale')

    add('checkpoints', root / 'models')
    return roots


def _scan_bucket(dirs: list[Path], exts=('.safetensors', '.ckpt')) -> list[tuple[str, Path]]:
    items: list[tuple[str, Path]] = []
    seen_real: set[Path] = set()
    seen_rel: set[str] = set()
    for base in dirs:
        if not base.is_dir():
            continue
        for p in sorted(base.rglob('*')):
            if not p.is_file() or p.suffix.lower() not in exts or p.name.startswith('.'):
                continue
            try:
                rp = p.resolve()
            except OSError:
                continue
            if rp in seen_real:
                continue
            rel = str(p.relative_to(base)).replace('\\', '/')
            if rel in seen_rel:
                continue
            seen_real.add(rp)
            seen_rel.add(rel)
            items.append((rel, p))
    return items


def scan_image_catalog(root: Path, cfg: dict) -> dict:
    """Scan local checkpoints, diffusion models (e.g. Krea 2), LoRAs, VAEs, and Text Encoders."""
    roots = _model_roots(root, cfg)
    bases: list[dict] = []
    seen_paths: set[str] = set()

    for rel, p in _scan_bucket(roots['checkpoints']):
        meta = safetensors_meta(p) if p.suffix.lower() == '.safetensors' else {
            'arch': 'unknown', 'family': 'Checkpoint', 'kind': 'checkpoint', 'category': '底模',
            'triggers': [], 'size_mib': round(p.stat().st_size / (1024 * 1024)),
        }
        if meta['kind'] == 'lora':
            continue
        meta['kind'] = 'checkpoint'
        bases.append({'name': rel, 'label': p.stem, 'path': str(p), **meta})
        seen_paths.add(str(p.resolve()))

    for rel, p in _scan_bucket(roots['diffusion_models']):
        meta = safetensors_meta(p) if p.suffix.lower() == '.safetensors' else {
            'arch': 'unknown', 'family': 'Diffusion', 'kind': 'diffusion', 'category': '底模',
            'triggers': [], 'size_mib': round(p.stat().st_size / (1024 * 1024)),
        }
        meta['kind'] = 'diffusion'
        bases.append({'name': rel, 'label': p.stem, 'path': str(p), **meta})
        seen_paths.add(str(p.resolve()))

    # Also include any manually scanned SD checkpoints from library.json
    for fpath, rec in read(root / 'library.json').get('models', {}).items():
        if rec.get('role') != 'sd':
            continue
        p = Path(fpath)
        if not p.is_file():
            continue
        rp = str(p.resolve())
        if rp in seen_paths:
            continue
        meta = safetensors_meta(p)
        meta['kind'] = 'checkpoint'
        bases.append({'name': p.name, 'label': p.stem, 'path': str(p), **meta})
        seen_paths.add(rp)

    loras: list[dict] = []
    for rel, p in _scan_bucket(roots['loras'], exts=('.safetensors',)):
        meta = safetensors_meta(p)
        meta['kind'] = 'lora'
        loras.append({'name': rel, 'label': p.stem, 'path': str(p), **meta})

    vaes = [rel for rel, _ in _scan_bucket(roots['vae'], exts=('.safetensors', '.pt', '.ckpt'))]
    text_encoders = [rel for rel, _ in _scan_bucket(roots['text_encoders'], exts=('.safetensors', '.gguf'))]
    upscale_models = [rel for rel, _ in _scan_bucket(roots['upscale_models'], exts=('.pth', '.safetensors', '.pt'))]

    # Sort bases so Illustrious/NoobAI & Krea 2 appear prominently before SD 1.5
    arch_rank = {'sdxl': 0, 'krea2': 1, 'flux': 2, 'sd15': 3, 'unknown': 4}
    bases.sort(key=lambda x: (arch_rank.get(x['arch'], 9), 0 if 'noobai' in x['name'].lower() or 'illustrious' in x['name'].lower() else 1, x['name'].lower()))

    return {
        'bases': bases,
        'loras': loras,
        'vaes': vaes,
        'text_encoders': text_encoders,
        'upscale_models': upscale_models,
    }


def _pick_companion(items: list[str], preferred: str, keywords: tuple[str, ...]) -> str:
    if preferred and preferred in items:
        return preferred
    for kw in keywords:
        for name in items:
            if kw in name.lower():
                return name
    return preferred or (items[0] if items else '')


def _target_4k_size(w: int, h: int, long_edge: int = 3840) -> tuple[int, int]:
    """Scale (w, h) proportionally so the long edge hits 4K (3840px), rounded to multiples of 8."""
    scale = long_edge / max(w, h)
    tw = max(512, int(round(w * scale / 8)) * 8)
    th = max(512, int(round(h * scale / 8)) * 8)
    return tw, th


def _append_4k_upscale(graph: dict, img_ref: list, w: int, h: int, upscale_model: str, catalog: dict | None) -> list:
    um_list = (catalog or {}).get('upscale_models', [])
    um = _pick_companion(um_list, upscale_model, ('anime_6b', 'ultrasharp', 'realesrgan', '4x'))
    if not um:
        raise ValueError('未检测到 4K 超分模型（请放入 RealESRGAN_x4plus_anime_6B.pth 或 4x-UltraSharp.pth 至 Models/Image/Upscale 目录）。')
    tw, th = _target_4k_size(w, h, 3840)
    graph['25'] = {'class_type': 'UpscaleModelLoader', 'inputs': {'model_name': um}}
    graph['26'] = {'class_type': 'ImageUpscaleWithModel', 'inputs': {'upscale_model': ['25', 0], 'image': img_ref}}
    graph['27'] = {
        'class_type': 'ImageScale',
        'inputs': {'image': ['26', 0], 'upscale_method': 'lanczos', 'width': tw, 'height': th, 'crop': 'disabled'},
    }
    return ['27', 0]


def build_pro_graph(
    *,
    base_name: str,
    base_kind: str = 'checkpoint',
    base_arch: str = 'sdxl',
    positive: str,
    negative: str = '',
    loras: list[dict] | None = None,
    width: int = 832,
    height: int = 1216,
    steps: int = 28,
    cfg: float = 5.5,
    sampler: str = 'euler_ancestral',
    scheduler: str = 'normal',
    seed: int = -1,
    hires_fix: bool = False,
    hires_scale: float = 1.5,
    hires_steps: int = 14,
    hires_denoise: float = 0.42,
    upscale_4k: bool = False,
    upscale_model: str = '',
    uploaded_image: str = '',
    img2img_denoise: float = 0.65,
    text_encoder: str = '',
    vae: str = '',
    catalog: dict | None = None,
) -> tuple[dict, int]:
    """Build a 100% ComfyUI built-in node API graph supporting 0..12 stacked LoRAs, Hires.fix, img2img, and Krea 2."""
    if not base_name:
        raise ValueError('请先选择一个底模。')
    if not positive.strip():
        raise ValueError('请填写正向提示词。')

    actual_seed = random.randint(1, 2**32 - 1) if seed < 0 else int(seed)
    sampler_name = sampler if sampler in VALID_SAMPLERS else ('euler' if base_arch == 'krea2' else 'euler_ancestral')
    sched_name = scheduler if scheduler in VALID_SCHEDULERS else ('simple' if base_arch == 'krea2' else 'normal')
    w = max(256, min(2048, (int(width) // 8) * 8))
    h = max(256, min(2048, (int(height) // 8) * 8))
    active_loras = [
        x for x in (loras or [])
        if x.get('enabled', True) and x.get('name') and abs(float(x.get('strength_model', 0.8))) > 1e-4
    ][:12]

    graph: dict = {}

    if base_arch == 'krea2' or base_kind == 'diffusion':
        cat_te = (catalog or {}).get('text_encoders', [])
        cat_vae = (catalog or {}).get('vaes', [])
        te_name = _pick_companion(cat_te, text_encoder, ('qwen3vl', 'qwen', 'krea'))
        vae_name = _pick_companion(cat_vae, vae, ('qwen_image_vae', 'qwen', 'ae'))
        if not te_name:
            raise ValueError('未找到 Krea 2 所需的文本编码器（qwen3vl_4b_fp8_scaled.safetensors），请确认已放入 Models/Image/TextEncoders。')
        if not vae_name:
            raise ValueError('未找到 Krea 2 所需的 VAE（qwen_image_vae.safetensors），请确认已放入 Models/Image/VAE。')

        graph['1'] = {
            'class_type': 'UNETLoader',
            'inputs': {'unet_name': base_name, 'weight_dtype': 'default'},
        }
        graph['2'] = {
            'class_type': 'CLIPLoader',
            'inputs': {'clip_name': te_name, 'type': 'krea2', 'device': 'default'},
        }
        graph['3'] = {
            'class_type': 'VAELoader',
            'inputs': {'vae_name': vae_name},
        }
        model_ref = ['1', 0]
        clip_ref = ['2', 0]
        vae_ref = ['3', 0]

        for idx, lr in enumerate(active_loras):
            nid = str(10 + idx)
            graph[nid] = {
                'class_type': 'LoraLoaderModelOnly',
                'inputs': {
                    'model': model_ref,
                    'lora_name': lr['name'],
                    'strength_model': round(float(lr.get('strength_model', 0.8)), 3),
                },
            }
            model_ref = [nid, 0]

        graph['4'] = {
            'class_type': 'CLIPTextEncode',
            'inputs': {'clip': clip_ref, 'text': positive.strip()},
        }
        graph['5'] = {
            'class_type': 'ConditioningZeroOut',
            'inputs': {'conditioning': ['4', 0]},
        }
        pos_ref = ['4', 0]
        neg_ref = ['5', 0]

        if uploaded_image:
            graph['40'] = {'class_type': 'LoadImage', 'inputs': {'image': uploaded_image}}
            graph['41'] = {
                'class_type': 'ImageScale',
                'inputs': {'image': ['40', 0], 'upscale_method': 'lanczos', 'width': w, 'height': h, 'crop': 'center'},
            }
            graph['6'] = {'class_type': 'VAEEncode', 'inputs': {'pixels': ['41', 0], 'vae': vae_ref}}
            denoise = max(0.05, min(1.0, float(img2img_denoise)))
        else:
            graph['6'] = {'class_type': 'EmptyLatentImage', 'inputs': {'width': w, 'height': h, 'batch_size': 1}}
            denoise = 1.0

        graph['7'] = {
            'class_type': 'KSampler',
            'inputs': {
                'model': model_ref,
                'positive': pos_ref,
                'negative': neg_ref,
                'latent_image': ['6', 0],
                'seed': actual_seed,
                'steps': max(1, min(60, int(steps))),
                'cfg': round(max(0.5, min(15.0, float(cfg))), 2),
                'sampler_name': sampler_name,
                'scheduler': sched_name,
                'denoise': round(denoise, 3),
            },
        }
        graph['8'] = {
            'class_type': 'VAEDecode',
            'inputs': {'samples': ['7', 0], 'vae': vae_ref},
        }
        img_ref = ['8', 0]

        if hires_fix:
            sc = max(1.1, min(2.5, float(hires_scale)))
            graph['20'] = {
                'class_type': 'ImageScaleBy',
                'inputs': {'image': img_ref, 'upscale_method': 'lanczos', 'scale_by': round(sc, 2)},
            }
            graph['21'] = {
                'class_type': 'VAEEncode',
                'inputs': {'pixels': ['20', 0], 'vae': vae_ref},
            }
            graph['22'] = {
                'class_type': 'KSampler',
                'inputs': {
                    'model': model_ref,
                    'positive': pos_ref,
                    'negative': neg_ref,
                    'latent_image': ['21', 0],
                    'seed': (actual_seed + 1) % (2**32),
                    'steps': max(4, min(20, int(hires_steps))),
                    'cfg': 1.0,
                    'sampler_name': sampler_name,
                    'scheduler': sched_name,
                    'denoise': round(max(0.1, min(0.8, float(hires_denoise))), 3),
                },
            }
            graph['23'] = {
                'class_type': 'VAEDecode',
                'inputs': {'samples': ['22', 0], 'vae': vae_ref},
            }
            img_ref = ['23', 0]

        if upscale_4k:
            img_ref = _append_4k_upscale(graph, img_ref, w, h, upscale_model, catalog)

        graph['30'] = {
            'class_type': 'SaveImage',
            'inputs': {'images': img_ref, 'filename_prefix': 'AIHub_Krea2'},
        }
        return graph, actual_seed

    # Standard Checkpoint pipeline (SDXL / Illustrious / NoobAI / Pony / SD 1.5)
    graph['1'] = {
        'class_type': 'CheckpointLoaderSimple',
        'inputs': {'ckpt_name': base_name},
    }
    model_ref = ['1', 0]
    clip_ref = ['1', 1]
    vae_ref = ['1', 2]

    for idx, lr in enumerate(active_loras):
        nid = str(10 + idx)
        sm = round(float(lr.get('strength_model', 0.8)), 3)
        sc = round(float(lr.get('strength_clip', sm)), 3)
        graph[nid] = {
            'class_type': 'LoraLoader',
            'inputs': {
                'model': model_ref,
                'clip': clip_ref,
                'lora_name': lr['name'],
                'strength_model': sm,
                'strength_clip': sc,
            },
        }
        model_ref = [nid, 0]
        clip_ref = [nid, 1]

    graph['2'] = {
        'class_type': 'CLIPTextEncode',
        'inputs': {'clip': clip_ref, 'text': positive.strip()},
    }
    graph['3'] = {
        'class_type': 'CLIPTextEncode',
        'inputs': {'clip': clip_ref, 'text': negative.strip()},
    }
    pos_ref = ['2', 0]
    neg_ref = ['3', 0]

    if uploaded_image:
        graph['40'] = {'class_type': 'LoadImage', 'inputs': {'image': uploaded_image}}
        graph['41'] = {
            'class_type': 'ImageScale',
            'inputs': {'image': ['40', 0], 'upscale_method': 'lanczos', 'width': w, 'height': h, 'crop': 'center'},
        }
        graph['4'] = {'class_type': 'VAEEncode', 'inputs': {'pixels': ['41', 0], 'vae': vae_ref}}
        denoise = max(0.05, min(1.0, float(img2img_denoise)))
    else:
        graph['4'] = {'class_type': 'EmptyLatentImage', 'inputs': {'width': w, 'height': h, 'batch_size': 1}}
        denoise = 1.0

    graph['5'] = {
        'class_type': 'KSampler',
        'inputs': {
            'model': model_ref,
            'positive': pos_ref,
            'negative': neg_ref,
            'latent_image': ['4', 0],
            'seed': actual_seed,
            'steps': max(1, min(100, int(steps))),
            'cfg': round(max(1.0, min(25.0, float(cfg))), 2),
            'sampler_name': sampler_name,
            'scheduler': sched_name,
            'denoise': round(denoise, 3),
        },
    }
    graph['6'] = {
        'class_type': 'VAEDecodeTiled',
        'inputs': {
            'samples': ['5', 0], 'vae': vae_ref,
            'tile_size': 512, 'overlap': 64, 'temporal_size': 64, 'temporal_overlap': 8,
        },
    }
    img_ref = ['6', 0]

    if hires_fix:
        sc = max(1.1, min(2.5, float(hires_scale)))
        graph['20'] = {
            'class_type': 'ImageScaleBy',
            'inputs': {'image': img_ref, 'upscale_method': 'lanczos', 'scale_by': round(sc, 2)},
        }
        graph['21'] = {
            'class_type': 'VAEEncodeTiled',
            'inputs': {
                'pixels': ['20', 0], 'vae': vae_ref,
                'tile_size': 512, 'overlap': 64, 'temporal_size': 64, 'temporal_overlap': 8,
            },
        }
        graph['22'] = {
            'class_type': 'KSampler',
            'inputs': {
                'model': model_ref,
                'positive': pos_ref,
                'negative': neg_ref,
                'latent_image': ['21', 0],
                'seed': (actual_seed + 1) % (2**32),
                'steps': max(4, min(40, int(hires_steps))),
                'cfg': round(max(1.0, min(25.0, float(cfg))), 2),
                'sampler_name': sampler_name,
                'scheduler': sched_name,
                'denoise': round(max(0.1, min(0.8, float(hires_denoise))), 3),
            },
        }
        graph['23'] = {
            'class_type': 'VAEDecodeTiled',
            'inputs': {
                'samples': ['22', 0], 'vae': vae_ref,
                'tile_size': 512, 'overlap': 64, 'temporal_size': 64, 'temporal_overlap': 8,
            },
        }
        img_ref = ['23', 0]

    if upscale_4k:
        img_ref = _append_4k_upscale(graph, img_ref, w, h, upscale_model, catalog)

    graph['30'] = {
        'class_type': 'SaveImage',
        'inputs': {'images': img_ref, 'filename_prefix': 'AIHub_Pro'},
    }
    return graph, actual_seed
