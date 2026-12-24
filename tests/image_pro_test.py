"""Unit & UI tests for ComfyUI Normal Mode presets, inline {{prompt}}, safetensors_meta, and 2K/4K preset graphs."""
import json
import os
import struct
import sys
import tempfile
from pathlib import Path

ROOT_SRC = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_SRC))

from enginekit import safetensors_meta, lora_compatible
from image_graph import build_pro_graph, parse_extra_model_paths
from workflows import inspect_workflow, apply_workflow


def _make_fake_safetensors(path: Path, header: dict):
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = json.dumps(header).encode('utf-8')
    with path.open('wb') as f:
        f.write(struct.pack('<Q', len(raw)))
        f.write(raw)


def test_safetensors_meta_and_compatibility():
    with tempfile.TemporaryDirectory() as td:
        d = Path(td)
        il_ckpt = d / 'Checkpoints' / 'NoobAI-XL-v1.1.safetensors'
        _make_fake_safetensors(il_ckpt, {
            '__metadata__': {'modelspec.architecture': 'stable-diffusion-xl-v1-base', 'modelspec.title': 'NoobAI-XL'},
            'conditioner.embedders.1.model.weight': {'dtype': 'F16', 'shape': [1], 'data_offsets': [0, 2]},
        })
        char_lora = d / 'Lora' / 'GI' / 'furina_illustrious.safetensors'
        _make_fake_safetensors(char_lora, {
            '__metadata__': {
                'ss_base_model_version': 'sdxl_base_v1-0',
                'ss_tag_frequency': json.dumps({'ds': {'1girl': 100, 'solo': 95, 'furina': 90, 'blue eyes': 70, 'long hair': 60}}),
            },
            'lora_te1_text_model.lora_down.weight': {'dtype': 'F16', 'shape': [1], 'data_offsets': [0, 2]},
        })
        sd15_prop = d / 'Lora' / 'Pixel' / 'pixel_sword.safetensors'
        _make_fake_safetensors(sd15_prop, {
            '__metadata__': {'ss_base_model_version': 'sd_v1-5'},
            'lora_te_text_model.lora_down.weight': {'dtype': 'F16', 'shape': [1], 'data_offsets': [0, 2]},
        })
        krea_base = d / 'DiffusionModels' / 'krea2_turbo_nvfp4.safetensors'
        _make_fake_safetensors(krea_base, {'blocks.0.attn.weight': {'dtype': 'F16', 'shape': [1], 'data_offsets': [0, 2]}})
        krea_lora = d / 'Lora' / 'Krea2' / 'krea2_retroanime.safetensors'
        _make_fake_safetensors(krea_lora, {'blocks.0.lora_A.weight': {'dtype': 'F16', 'shape': [1], 'data_offsets': [0, 2]}})

        m_il, m_char, m_prop, m_kbase, m_klora = map(safetensors_meta, (il_ckpt, char_lora, sd15_prop, krea_base, krea_lora))
        assert m_il['arch'] == 'sdxl' and m_char['category'] == '角色' and 'furina' in m_char['triggers']
        assert m_prop['arch'] == 'sd15' and m_prop['category'] == '内容/概念'
        assert m_kbase['arch'] == 'krea2' and m_klora['category'] == '画风'
        assert lora_compatible(m_il, m_char)[0] == 'ok'
        assert lora_compatible(m_il, m_prop)[0] == 'no'
        assert lora_compatible(m_kbase, m_klora)[0] == 'ok'


def test_presets_inline_prompt_and_4k():
    preset_dir = ROOT_SRC / 'presets' / 'comfyui'
    files = sorted(preset_dir.glob('*.json'))
    assert len(files) == 6
    for p in files:
        g = json.loads(p.read_text('utf-8'))
        info = inspect_workflow(g)
        assert info['has_prompt']
        patched = apply_workflow(g, text='1girl, silver hair, sunset')
        pos_id, pos_fld = info['positive_slots'][0]
        assert '1girl, silver hair, sunset' in patched[pos_id]['inputs'][pos_fld]
        assert '{{prompt}}' not in patched[pos_id]['inputs'][pos_fld]
    # Check 4K preset specifically + splicing an extra character LoRA WITHOUT overwriting built-in LoRAs!
    g4k = json.loads((preset_dir / '03_二次元_4K超清终稿.json').read_text('utf-8'))
    i4k = inspect_workflow(g4k)
    assert i4k['has_hires'] and i4k['has_upscale'] and i4k['lora_count'] == 2 and i4k['can_override_lora']
    g4k_char = apply_workflow(g4k, text='genshin lumine, sunset', lora='GI/GI_lumine-officialart-illustriousxl-lora-nochekaiser.safetensors', strength=0.85)
    i4k_char = inspect_workflow(g4k_char)
    assert i4k_char['lora_count'] == 3  # 2 built-in detail LoRAs PRESERVED + 1 character LoRA spliced!
    # Both base KSampler (5) and Hires.fix KSampler (22) must receive the spliced LoRA model output!
    spliced_id = next(nid for nid in i4k_char['lora_nodes'] if nid not in i4k['lora_nodes'])
    assert g4k_char['5']['inputs']['model'] == [spliced_id, 0]
    assert g4k_char['22']['inputs']['model'] == [spliced_id, 0]
    assert g4k_char['2']['inputs']['clip'] == [spliced_id, 1]

    # Also verify Krea 2 4K preset splicing uses LoraLoaderModelOnly!
    gk2 = json.loads((preset_dir / '04_Krea2_高精二次元_4K极速.json').read_text('utf-8'))
    gk2_extra = apply_workflow(gk2, text='girl at sunset', lora='Krea2/krea2_style_reference.safetensors', strength=0.5)
    ik2_extra = inspect_workflow(gk2_extra)
    assert ik2_extra['lora_count'] == 4
    spliced_k2 = next(nid for nid in ik2_extra['lora_nodes'] if nid not in inspect_workflow(gk2)['lora_nodes'])
    assert gk2_extra[spliced_k2]['class_type'] == 'LoraLoaderModelOnly'
    assert gk2_extra['7']['inputs']['model'] == [spliced_k2, 0]


def test_normal_mode_no_pro_button():
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PySide6.QtWidgets import QApplication
    import desktop

    app = QApplication.instance() or QApplication(sys.argv)
    w = desktop.Main(preview=True)
    if 'image' not in w.pages:
        return
    w.select('image')
    assert w.more.isHidden()        # NO Pro/Workbench button on ComfyUI!
    assert not w.orig_btn.isHidden() # Native WebUI button stays visible
    assert w.batch_count.minimum() == 1 and w.batch_count.maximum() == 20
    w.close()


if __name__ == '__main__':
    test_safetensors_meta_and_compatibility()
    test_presets_inline_prompt_and_4k()
    test_normal_mode_no_pro_button()
    print('ALL PRESET & NORMAL MODE TESTS PASSED!')
