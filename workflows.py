"""Zero-proprietary-format ComfyUI API image workflow analyzer and patcher.

Works directly with standard ComfyUI API-format JSON exported from ComfyUI:
1. Priority 1: Explicit {{prompt}} / {{negative}} placeholders (100% backward compatible).
2. Priority 2: Automatic graph topology tracing from sampler positive/negative links
   back to upstream CLIPTextEncode / text prompt nodes.
3. Auto-detects SaveImage output, LoadImage (img2img), model loaders (Checkpoint / UNET / GGUF), and LoRA loaders.
"""
import copy
import json
import secrets
from pathlib import Path

IMAGE_OUT_CLASSES = {'SaveImage', 'PreviewImage'}
SAMPLER_CLASSES = {'KSampler', 'KSamplerAdvanced', 'SamplerCustom', 'SamplerCustomAdvanced'}
GUIDER_CLASSES = {'CFGGuider', 'BasicGuider', 'DualCFGGuider'}
TEXT_NODE_CLASSES = {'CLIPTextEncode', 'CLIPTextEncodeSDXL', 'CLIPTextEncodeFlux'}
MODEL_LOADER_FIELDS = {
    'CheckpointLoaderSimple': 'ckpt_name',
    'CheckpointLoader': 'ckpt_name',
    'UNETLoader': 'unet_name',
    'UnetLoaderGGUF': 'unet_name',
    'UnetLoaderGGUFAdvanced': 'unet_name',
}
LORA_CLASSES = {'LoraLoader', 'LoraLoaderModelOnly'}


def is_api_graph(obj) -> bool:
    return (
        isinstance(obj, dict)
        and bool(obj)
        and 'nodes' not in obj
        and all(isinstance(n, dict) and 'class_type' in n and isinstance(n.get('inputs'), dict) for n in obj.values())
    )


def load_api_graph(path: Path) -> dict:
    if not path or not path.is_file() or path.stat().st_size > 4_000_000:
        raise ValueError('请在 workflows 目录放入小于 4 MB 的 ComfyUI API 格式工作流。')
    try:
        raw = json.loads(path.read_text(encoding='utf-8-sig'))
    except (OSError, ValueError) as e:
        raise ValueError('工作流 JSON 无法解析：' + str(e)[:80]) from e
    if isinstance(raw, dict) and isinstance(raw.get('nodes'), list) and isinstance(raw.get('links'), list):
        raise ValueError('这是 ComfyUI 画布格式 JSON，请在 ComfyUI 菜单选择“工作流 → 导出 (API)”后放入。')
    if not is_api_graph(raw):
        raise ValueError('请从 ComfyUI 导出标准 API 格式工作流 JSON。')
    return raw


def _link_target(val):
    if isinstance(val, list) and len(val) >= 1 and isinstance(val[0], (str, int)):
        return str(val[0])
    return None


def _text_field(node: dict) -> str | None:
    inputs = node.get('inputs', {})
    for key in ('text', 'prompt', 'positive_prompt', 'text_g', 'text_l'):
        if isinstance(inputs.get(key), str):
            return key
    return None


def _trace_text_nodes(graph: dict, start_id: str, branch: str = 'positive', max_depth: int = 12) -> list[tuple[str, str]]:
    found = []
    visited = set()
    stack = [(start_id, 0)]
    while stack:
        nid, depth = stack.pop()
        if nid in visited or depth > max_depth or nid not in graph:
            continue
        visited.add(nid)
        node = graph[nid]
        ctype = node.get('class_type', '')
        field = _text_field(node)
        if field and (ctype in TEXT_NODE_CLASSES or 'text' in ctype.lower() or 'prompt' in ctype.lower()):
            found.append((nid, field))
            continue
        # Follow conditioning / prompt inputs backwards; respect branch on dual-conditioning nodes (e.g. WanVaceToVideo)
        inputs = node.get('inputs', {})
        if 'positive' in inputs and 'negative' in inputs and branch in inputs:
            target = _link_target(inputs[branch])
            if target:
                stack.append((target, depth + 1))
            continue
        for k, v in inputs.items():
            if k in ('clip', 'model', 'vae', 'latent_image', 'samples', 'image', 'start_image', 'reference_image', 'control_video', 'control_masks'):
                continue
            target = _link_target(v)
            if target:
                stack.append((target, depth + 1))
    return found


def inspect_workflow(graph: dict) -> dict:
    has_image = any(n.get('class_type') in IMAGE_OUT_CLASSES for n in graph.values())
    if not has_image:
        raise ValueError('工作流缺少 SaveImage 输出节点（AIHub 仅支持图像工作流）。')
    mode = 'image'

    # 1. Priority 1: Explicit {{prompt}} / {{negative}} placeholders (supports exact or inline template)
    pos_slots = []
    neg_slots = []
    for nid, n in graph.items():
        for k, v in n.get('inputs', {}).items():
            if isinstance(v, str) and '{{prompt}}' in v:
                pos_slots.append((nid, k))
            elif isinstance(v, str) and '{{negative}}' in v:
                neg_slots.append((nid, k))

    # 2. Priority 2: Automatic graph topology tracing from samplers / guiders
    if not pos_slots:
        for nid, n in graph.items():
            ctype = n.get('class_type', '')
            if ctype in SAMPLER_CLASSES or ctype in GUIDER_CLASSES:
                inp = n.get('inputs', {})
                pos_src = _link_target(inp.get('positive')) or _link_target(inp.get('conditioning'))
                if pos_src:
                    for hit in _trace_text_nodes(graph, pos_src, 'positive'):
                        if hit not in pos_slots:
                            pos_slots.append(hit)
                neg_src = _link_target(inp.get('negative'))
                if neg_src and not neg_slots:
                    for hit in _trace_text_nodes(graph, neg_src, 'negative'):
                        if hit not in neg_slots:
                            neg_slots.append(hit)

    # 3. Priority 3: Fallback to CLIPTextEncode nodes by metadata title
    if not pos_slots:
        for nid, n in graph.items():
            if n.get('class_type') in TEXT_NODE_CLASSES:
                field = _text_field(n)
                if not field:
                    continue
                title = str((n.get('_meta') or {}).get('title', '')).lower()
                if any(w in title for w in ('negative', '负', '反')):
                    if (nid, field) not in neg_slots:
                        neg_slots.append((nid, field))
                else:
                    pos_slots.append((nid, field))

    # Ensure positive & negative sets don't collide
    pos_set = set(pos_slots)
    neg_slots = [x for x in neg_slots if x not in pos_set]

    image_nodes = [nid for nid, n in graph.items() if n.get('class_type') == 'LoadImage']
    ckpt_nodes = [
        (nid, MODEL_LOADER_FIELDS[n['class_type']])
        for nid, n in graph.items()
        if n.get('class_type') in MODEL_LOADER_FIELDS
    ]
    lora_nodes = [nid for nid, n in graph.items() if n.get('class_type') in LORA_CLASSES]
    sampler_nodes = [nid for nid, n in graph.items() if n.get('class_type') == 'KSampler']
    has_upscale = any(n.get('class_type') == 'ImageUpscaleWithModel' for n in graph.values())
    has_hires = len(sampler_nodes) >= 2
    base_model = ''
    base_loader = ''
    if ckpt_nodes:
        nid0, fld0 = ckpt_nodes[0]
        base_loader = graph[nid0].get('class_type', '')
        base_model = str(graph[nid0].get('inputs', {}).get(fld0, ''))

    loras_detail = []
    for nid in lora_nodes:
        inp = graph[nid].get('inputs', {})
        lname = str(inp.get('lora_name', ''))
        if lname:
            loras_detail.append({
                'name': lname,
                'strength': inp.get('strength_model', 1.0),
            })
    text_encoders = [
        str(n.get('inputs', {}).get('clip_name', ''))
        for n in graph.values()
        if n.get('class_type') == 'CLIPLoader' and n.get('inputs', {}).get('clip_name')
    ]
    clip_types = [
        str(n.get('inputs', {}).get('type', '')).lower()
        for n in graph.values()
        if n.get('class_type') == 'CLIPLoader'
    ]
    vaes = [
        str(n.get('inputs', {}).get('vae_name', ''))
        for n in graph.values()
        if n.get('class_type') == 'VAELoader' and n.get('inputs', {}).get('vae_name')
    ]
    upscalers = [
        str(n.get('inputs', {}).get('model_name', ''))
        for n in graph.values()
        if n.get('class_type') == 'UpscaleModelLoader' and n.get('inputs', {}).get('model_name')
    ]
    base_w, base_h = 0, 0
    for n in graph.values():
        if n.get('class_type') in ('EmptyLatentImage', 'ImageScale') and isinstance(n.get('inputs', {}).get('width'), int):
            w0, h0 = int(n['inputs']['width']), int(n['inputs']['height'])
            if base_w == 0 or (n.get('class_type') == 'EmptyLatentImage'):
                base_w, base_h = w0, h0
    target_w, target_h = 0, 0
    for n in graph.values():
        if n.get('class_type') == 'ImageScale' and isinstance(n.get('inputs', {}).get('width'), int):
            w0, h0 = int(n['inputs']['width']), int(n['inputs']['height'])
            if max(w0, h0) > max(target_w, target_h):
                target_w, target_h = w0, h0
    steps_val, cfg_val, sampler_val = 0, 0.0, ''
    if sampler_nodes:
        s0 = graph[sampler_nodes[0]].get('inputs', {})
        if isinstance(s0.get('steps'), int):
            steps_val = s0['steps']
        if isinstance(s0.get('cfg'), (int, float)):
            cfg_val = float(s0['cfg'])
        if isinstance(s0.get('sampler_name'), str):
            sampler_val = s0['sampler_name']

    bn = base_model.lower()
    if 'krea2' in clip_types or 'krea2' in bn or 'krea_2' in bn:
        arch_label, lora_guide = 'Krea 2', 'Krea 2 专用 LoRA（不可与 SDXL / Illustrious / Flux 混用）'
    elif 'flux' in bn:
        arch_label, lora_guide = 'Flux', 'Flux.1 架构 LoRA'
    elif any(w in bn for w in ('noobai', 'illustrious', 'ilxl', 'wai-nsfw', 'hassaku', 'rouwei')):
        arch_label, lora_guide = 'Illustrious / NoobAI (SDXL)', 'Illustrious / NoobAI 系列 LoRA（也兼容大部分 SDXL 角色/画风 LoRA）'
    elif 'pony' in bn:
        arch_label, lora_guide = 'Pony (SDXL)', 'Pony XL 系列 LoRA'
    elif 'xl' in bn or 'animagine' in bn:
        arch_label, lora_guide = 'SDXL', 'SDXL 1.0 / Illustrious 架构 LoRA'
    elif base_loader in ('CheckpointLoaderSimple', 'CheckpointLoader'):
        arch_label, lora_guide = 'SD 1.5 / Checkpoint', '对应底模同架构 LoRA'
    else:
        arch_label, lora_guide = '自定义架构', '请核对底模对应架构的 LoRA'

    has_model_wire = any(
        isinstance(n.get('inputs', {}).get('model'), list)
        for n in graph.values()
        if n.get('class_type') in SAMPLER_CLASSES or n.get('class_type') in GUIDER_CLASSES
    )

    return {
        'mode': mode,
        'positive_slots': pos_slots,
        'negative_slots': neg_slots,
        'image_nodes': image_nodes,
        'checkpoint_nodes': ckpt_nodes,
        'lora_nodes': lora_nodes,
        'sampler_nodes': sampler_nodes,
        'has_image': bool(image_nodes),
        'has_negative': bool(neg_slots),
        'has_prompt': bool(pos_slots),
        'has_hires': has_hires,
        'has_upscale': has_upscale,
        'lora_count': len(lora_nodes),
        'base_model': base_model,
        'arch_label': arch_label,
        'lora_guide': lora_guide,
        'loras_detail': loras_detail,
        'text_encoders': text_encoders,
        'vaes': vaes,
        'upscalers': upscalers,
        'base_size': f'{base_w}×{base_h}' if base_w and base_h else '',
        'target_size': f'{target_w}×{target_h}' if target_w and target_h else '',
        'steps': steps_val,
        'cfg': cfg_val,
        'sampler': sampler_val,
        'can_override_ckpt': any(graph[nid]['class_type'] in ('CheckpointLoaderSimple', 'CheckpointLoader') for nid, _ in ckpt_nodes),
        'can_override_lora': has_model_wire,
    }


def summarize_workflows(wf_map: dict[str, Path]) -> dict[str, dict]:
    meta = {}
    for name, path in wf_map.items():
        try:
            g = load_api_graph(path)
            info = inspect_workflow(g)
            meta[name] = {
                'valid': True,
                'mode': info['mode'],
                'has_image': info['has_image'],
                'has_negative': info['has_negative'],
                'has_prompt': info['has_prompt'],
                'has_hires': info['has_hires'],
                'has_upscale': info['has_upscale'],
                'lora_count': info['lora_count'],
                'base_model': info['base_model'],
                'arch_label': info['arch_label'],
                'lora_guide': info['lora_guide'],
                'loras_detail': info['loras_detail'],
                'text_encoders': info['text_encoders'],
                'vaes': info['vaes'],
                'upscalers': info['upscalers'],
                'base_size': info['base_size'],
                'target_size': info['target_size'],
                'steps': info['steps'],
                'cfg': info['cfg'],
                'sampler': info['sampler'],
                'can_override_ckpt': info['can_override_ckpt'],
                'can_override_lora': info['can_override_lora'],
            }
        except ValueError as e:
            meta[name] = {'valid': False, 'error': str(e)}
    return meta


def _next_node_id(graph: dict) -> str:
    nums = [int(k) for k in graph.keys() if isinstance(k, str) and k.isdigit()]
    cand = (max(nums) + 100) if nums else 9000
    while str(cand) in graph:
        cand += 1
    return str(cand)


def _append_extra_lora(graph: dict, info: dict, lora: str, strength: float) -> None:
    """Splice one extra LoRA cleanly onto the end of the preset's model(/clip) chain without overwriting built-in LoRAs."""
    model_ref = None
    for nid, n in graph.items():
        if n.get('class_type') in SAMPLER_CLASSES or n.get('class_type') in GUIDER_CLASSES:
            ref = n.get('inputs', {}).get('model')
            if isinstance(ref, list) and len(ref) >= 2:
                model_ref = [str(ref[0]), ref[1]]
                break
    if not model_ref:
        raise ValueError('未找到可串联 LoRA 的模型连线，请在 ComfyUI 原生界面中调整。')

    is_ckpt_graph = any(
        graph[nid].get('class_type') in ('CheckpointLoaderSimple', 'CheckpointLoader')
        for nid, _ in info.get('checkpoint_nodes', [])
    )
    clip_ref = None
    if is_ckpt_graph:
        for nid, _ in info.get('positive_slots', []):
            ref = graph.get(nid, {}).get('inputs', {}).get('clip')
            if isinstance(ref, list) and len(ref) >= 2:
                clip_ref = [str(ref[0]), ref[1]]
                break

    new_id = _next_node_id(graph)
    if is_ckpt_graph and clip_ref:
        graph[new_id] = {
            'class_type': 'LoraLoader',
            'inputs': {
                'model': list(model_ref),
                'clip': list(clip_ref),
                'lora_name': lora,
                'strength_model': round(float(strength), 3),
                'strength_clip': round(float(strength), 3),
            },
        }
        for nid, n in graph.items():
            if nid == new_id:
                continue
            inp = n.get('inputs', {})
            for k, v in list(inp.items()):
                if isinstance(v, list) and len(v) >= 2:
                    cur = [str(v[0]), v[1]]
                    if cur == model_ref and k == 'model':
                        inp[k] = [new_id, 0]
                    elif cur == clip_ref and k == 'clip':
                        inp[k] = [new_id, 1]
    else:
        graph[new_id] = {
            'class_type': 'LoraLoaderModelOnly',
            'inputs': {
                'model': list(model_ref),
                'lora_name': lora,
                'strength_model': round(float(strength), 3),
            },
        }
        for nid, n in graph.items():
            if nid == new_id:
                continue
            inp = n.get('inputs', {})
            for k, v in list(inp.items()):
                if isinstance(v, list) and len(v) >= 2 and [str(v[0]), v[1]] == model_ref and k == 'model':
                    inp[k] = [new_id, 0]


def apply_workflow(
    graph: dict,
    text: str,
    detail: str = '',
    checkpoint: str = '',
    lora: str = '',
    strength: float = 0.8,
    uploaded_image: str = '',
    options=None,
    choices: dict | None = None,
) -> dict:
    out = copy.deepcopy(graph)
    info = inspect_workflow(out)

    if not info['positive_slots'] and not info['image_nodes']:
        raise ValueError('未能定位工作流的正向提示词节点，请检查连线或在正向文本中写入 {{prompt}}。')
    for nid, field in info['positive_slots']:
        cur = out[nid]['inputs'].get(field, '')
        if isinstance(cur, str) and '{{prompt}}' in cur:
            out[nid]['inputs'][field] = cur.replace('{{prompt}}', text)
        else:
            out[nid]['inputs'][field] = text

    if detail and info['negative_slots']:
        for nid, field in info['negative_slots']:
            cur = out[nid]['inputs'].get(field, '')
            if isinstance(cur, str) and '{{negative}}' in cur:
                out[nid]['inputs'][field] = cur.replace('{{negative}}', detail)
            else:
                out[nid]['inputs'][field] = detail
    else:
        for nid, field in info['negative_slots']:
            cur = out[nid]['inputs'].get(field, '')
            if isinstance(cur, str) and '{{negative}}' in cur:
                out[nid]['inputs'][field] = cur.replace('{{negative}}', '').strip(', ')

    if uploaded_image:
        if not info['image_nodes']:
            raise ValueError('当前工作流不含 LoadImage 节点，不支持参考图输入。')
        for nid in info['image_nodes']:
            out[nid]['inputs']['image'] = uploaded_image

    if checkpoint:
        if choices is not None and checkpoint not in choices.get('checkpoints', []):
            raise ValueError('请选择已刷新列表中的模型。')
        nodes = [out[nid]['inputs'] for nid, _ in info['checkpoint_nodes'] if out[nid]['class_type'] in ('CheckpointLoaderSimple', 'CheckpointLoader')]
        if len(nodes) != 1:
            raise ValueError('模板需要且只能有一个可替换的 ckpt_name 节点。')
        nodes[0]['ckpt_name'] = checkpoint

    if lora:
        if choices is not None and choices.get('loras') and lora not in choices.get('loras', []):
            raise ValueError('请选择已刷新列表中的兼容 LoRA。')
        _append_extra_lora(out, info, lora, strength)

    if options and getattr(options, 'comfy_override', False):
        if len(info['sampler_nodes']) != 1:
            raise ValueError('仅可覆盖有一个标准 KSampler 的工作流。')
        node = out[info['sampler_nodes'][0]]['inputs']
        if any(isinstance(node.get(key), list) for key in ('steps', 'cfg', 'seed')):
            raise ValueError('采样参数由连线控制，请关闭覆盖或在原版界面修改。')
        node.update(
            steps=options.steps,
            cfg=options.cfg,
            seed=options.seed if options.seed >= 0 else secrets.randbits(31),
        )
    else:
        for sid in info['sampler_nodes']:
            inp = out[sid]['inputs']
            if isinstance(inp.get('seed'), int):
                inp['seed'] = secrets.randbits(31)
    return out
