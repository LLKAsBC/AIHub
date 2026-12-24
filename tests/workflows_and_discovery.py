"""Tests for layout-agnostic discovery, zero-proprietary-format ComfyUI API workflows
(image + video + I2V upload), and GPT-SoVITS / VoiceStudio managed lifecycle."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from discover import scan
from workflows import load_api_graph, inspect_workflow, apply_workflow


def test_discovery_multi_layout():
    # 1. Modular 5-folder layout (Engines / Models / Voices / Workflows / Outputs)
    with tempfile.TemporaryDirectory() as td:
        r = Path(td)
        for rel in [
            'Engines/ComfyUI/main.py',
            'Engines/ComfyUI/comfy/__init__.py',
            'Engines/ComfyUI/venv/bin/python',
            'Engines/InvokeAI/invokeai-root/invokeai.yaml',
            'Engines/InvokeAI/venv/bin/invokeai-web',
            'Engines/GPT-SoVITS/api_v2.py',
            'Engines/GPT-SoVITS/webui.py',
            'Engines/VoiceStudio/studio_server.py',
            'Engines/VoiceStudio/scripts/start_dubbing.sh',
            'Engines/bin/koboldcpp-linux-x64',
            'Models/LLM/Qwen2.5-7B-Q4_K_M.gguf',
            'Models/Video/TextEncoders/umt5-xxl-encoder-Q4_K_M.gguf',
            'Models/Video/DiffusionModels/Wan2_2-TI2V-5B-Turbo-Q4_K_M.gguf',
            'Models/Audio/Qwen3-TTS/qwen3-tts-voicedesign-q8.gguf',
            'Voices/private/qwen3-tts-voicedesign.gguf',
        ]:
            p = r / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()
            p.chmod(0o700)
        api_wf = r / 'Workflows/AIHub_API/demo.json'
        api_wf.parent.mkdir(parents=True, exist_ok=True)
        api_wf.write_text(json.dumps({'1': {'class_type': 'SaveImage', 'inputs': {}}}))

        found, _ = scan(r)
        for key in ('comfy_main', 'comfy_python', 'invoke_root', 'invoke_exe', 'kobold', 'llms', 'design', 'workflows', 'gsv_dir', 'voice_studio_dir'):
            assert key in found, f'missing {key} in {found}'
        # Ensure video/encoder GGUF dirs were NOT falsely flagged as LLM dirs
        assert found['llms'] == [str((r / 'Models/LLM').resolve())], found['llms']
        assert 'Voices' not in repr(found)

    # 2. Completely arbitrary third-party layout (D_drive / custom names)
    with tempfile.TemporaryDirectory() as td:
        r = Path(td)
        for rel in [
            'MyPortableComfy/main.py',
            'MyPortableComfy/comfy/model.py',
            'MyPortableComfy/.venv/bin/python3',
            'RandomChatWeights/llama3-8b-Q4.gguf',
            'Tools/koboldcpp-linux-x64',
        ]:
            p = r / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.touch()
            p.chmod(0o700)
        found, _ = scan(r)
        assert found['comfy_main'] == [str((r / 'MyPortableComfy/main.py').resolve())]
        assert found['comfy_python'] == [str((r / 'MyPortableComfy/.venv/bin/python3').resolve())]
        assert found['llms'] == [str((r / 'RandomChatWeights').resolve())]
        assert found['kobold'] == [str((r / 'Tools/koboldcpp-linux-x64').resolve())]
    print('OK · layout-agnostic discovery (5-folder, arbitrary third-party, privacy skipped)')


def test_workflow_topology():
    # Standard API JSON WITHOUT {{prompt}} (img2img)
    i2i_graph = {
        '1': {'class_type': 'CheckpointLoaderSimple', 'inputs': {'ckpt_name': 'sdxl.safetensors'}},
        '2': {'class_type': 'CLIPTextEncode', 'inputs': {'text': 'default positive', 'clip': ['1', 1]}},
        '3': {'class_type': 'CLIPTextEncode', 'inputs': {'text': 'default negative', 'clip': ['1', 1]}},
        '4': {'class_type': 'LoadImage', 'inputs': {'image': 'old.png'}},
        '5': {'class_type': 'KSampler', 'inputs': {'model': ['1', 0], 'positive': ['2', 0], 'negative': ['3', 0], 'steps': 20, 'cfg': 6.0, 'seed': 1}},
        '6': {'class_type': 'SaveImage', 'inputs': {'images': ['5', 0]}},
    }
    info = inspect_workflow(i2i_graph)
    assert info['mode'] == 'image'
    assert info['positive_slots'] == [('2', 'text')]
    assert info['negative_slots'] == [('3', 'text')]
    assert info['image_nodes'] == ['4']

    patched = apply_workflow(i2i_graph, text='anime girl smiling', detail='blurry', uploaded_image='hero.png')
    assert patched['2']['inputs']['text'] == 'anime girl smiling'
    assert patched['3']['inputs']['text'] == 'blurry'
    assert patched['4']['inputs']['image'] == 'hero.png'
    # Original graph untouched
    assert i2i_graph['2']['inputs']['text'] == 'default positive'

    # Video-only graph without SaveImage should be rejected cleanly
    vid_only = {'1': {'class_type': 'SaveVideo', 'inputs': {}}}
    try:
        inspect_workflow(vid_only)
    except ValueError as e:
        assert 'SaveImage' in str(e)
    else:
        raise AssertionError('video-only workflow was not rejected')

    # Canvas JSON should be rejected with friendly message
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / 'canvas.json'
        p.write_text(json.dumps({'nodes': [], 'links': []}))
        try:
            load_api_graph(p)
        except ValueError as e:
            assert '画布格式' in str(e)
        else:
            raise AssertionError('canvas JSON was not rejected')
    print('OK · zero-proprietary-format image workflow topology tracing & canvas/video rejection')


def test_e2e_img2img_and_dubbing():
    pid = str(uuid.uuid4())
    seen = {'uploaded': None, 'prompt': None}

    class MockComfy(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send_obj(self, obj, ctype='application/json'):
            self.send_response(200)
            self.send_header('Content-Type', ctype)
            self.end_headers()
            self.wfile.write(obj if isinstance(obj, bytes) else json.dumps(obj).encode())

        def do_GET(self):
            if self.path == '/queue':
                self.send_obj({'queue_pending': [], 'queue_running': []})
            elif self.path == '/history/' + pid:
                self.send_obj({pid: {'outputs': {'6': {'images': [{'type': 'output', 'filename': 'out.png', 'subfolder': ''}]}}}})
            elif self.path.startswith('/view?'):
                self.send_obj(b'FAKE-PNG-OUT', 'image/png')
            else:
                self.send_obj({}, 'application/json')

        def do_POST(self):
            length = int(self.headers['Content-Length'])
            body = self.rfile.read(length)
            if self.path == '/upload/image':
                assert b'FAKE-PNG' in body
                seen['uploaded'] = 'uploaded_ref.png'
                self.send_obj({'name': 'uploaded_ref.png', 'subfolder': ''})
            elif self.path == '/free':
                self.send_obj({'ok': True})
            elif self.path == '/prompt':
                data = json.loads(body)
                seen['prompt'] = data['prompt']
                self.send_obj({'prompt_id': pid})

    def free_port():
        with socket.socket() as s:
            s.bind(('127.0.0.1', 0))
            return s.getsockname()[1]

    gsv_port = free_port()
    studio_port = free_port()

    with tempfile.TemporaryDirectory() as td, ThreadingHTTPServer(('127.0.0.1', 0), MockComfy) as srv:
        tmp = Path(td)
        for f in ('bridge.py', 'enginekit.py', 'params.py', 'hub.py', 'devices.py', 'providers.py', 'profiles.py', 'workflows.py', 'image_graph.py'):
            shutil.copy(ROOT / f, tmp / f)
        for d in ('workflows', 'voices', 'models'):
            (tmp / d).mkdir()
        threading.Thread(target=srv.serve_forever, daemon=True).start()

        # Prepare mock GPT-SoVITS + VoiceStudio
        gsv_dir = tmp / 'Engines/GPT-SoVITS'
        (gsv_dir / '.venv/bin').mkdir(parents=True)
        try:
            os.symlink(sys.executable, gsv_dir / '.venv/bin/python')
        except OSError:
            print('SKIP · symlink E2E requires POSIX or Windows Developer Mode')
            return
        (gsv_dir / 'webui.py').touch()
        (gsv_dir / 'api_v2.py').write_text(
            "import sys\n"
            "from http.server import HTTPServer, BaseHTTPRequestHandler\n"
            "port = int(sys.argv[sys.argv.index('-p') + 1])\n"
            "class H(BaseHTTPRequestHandler):\n"
            "    def log_message(self, *a): pass\n"
            "    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b'{}')\n"
            "HTTPServer(('127.0.0.1', port), H).serve_forever()\n"
        )
        vs_dir = tmp / 'Engines/VoiceStudio'
        vs_dir.mkdir(parents=True)
        (vs_dir / 'studio_server.py').write_text(
            f"from http.server import HTTPServer, BaseHTTPRequestHandler\n"
            f"class H(BaseHTTPRequestHandler):\n"
            f"    def log_message(self, *a): pass\n"
            f"    def do_GET(self): self.send_response(200); self.end_headers(); self.wfile.write(b'{{\"ok\":true}}')\n"
            f"HTTPServer(('127.0.0.1', {studio_port}), H).serve_forever()\n"
        )

        # Standard img2img workflow without {{prompt}}
        i2i_wf = {
            '1': {'class_type': 'CheckpointLoaderSimple', 'inputs': {'ckpt_name': 'sdxl.safetensors'}},
            '2': {'class_type': 'CLIPTextEncode', 'inputs': {'text': 'default pos', 'clip': ['1', 1]}},
            '3': {'class_type': 'CLIPTextEncode', 'inputs': {'text': 'default neg', 'clip': ['1', 1]}},
            '4': {'class_type': 'LoadImage', 'inputs': {'image': 'old.png'}},
            '5': {'class_type': 'KSampler', 'inputs': {'model': ['1', 0], 'positive': ['2', 0], 'negative': ['3', 0]}},
            '6': {'class_type': 'SaveImage', 'inputs': {'images': ['5', 0]}},
        }
        (tmp / 'workflows/anime_i2i.json').write_text(json.dumps(i2i_wf))
        ref_img = tmp / 'ref.png'
        ref_img.write_bytes(b'FAKE-PNG-DATA')

        (tmp / 'settings.toml').write_text(
            f'comfy_port={srv.server_port}\naudio_cli=""\nbackend="cpu"\nbase=""\ndesign=""\n'
            f'models="models"\nvoices="voices"\nworkflows="workflows"\nmin_free_mib=0\nrequire_gpu_stats=false\n'
            f'kport={free_port()}\nctx=4096\nexclusive=true\nmargin=10\nram_min=1\nv_image=1\nv_base=1\nv_design=1\nv_chat=0\n'
            f'comfy_python=""\ncomfy_main=""\nllms="models"\nkobold=""\n'
        )
        (tmp / 'machine.json').write_text(json.dumps({
            'gsv_dir': str(gsv_dir),
            'voice_studio_dir': str(vs_dir),
            'gsv_port': gsv_port,
            'studio_port': studio_port,
            'v_dubbing': 1,
        }))

        proc = subprocess.Popen([sys.executable, 'hub.py'], cwd=tmp)
        try:
            with httpx.Client(base_url='http://127.0.0.1:8766', trust_env=False) as client:
                for _ in range(90):
                    assert proc.poll() is None
                    try:
                        if (tmp / '.session').exists() and client.get('/').status_code == 404:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.1)
                else:
                    raise AssertionError('hub startup timeout')
                client.headers.update({'x-hub': (tmp / '.session').read_text()})

                st = client.get('/api/status').json()
                assert st['workflow_meta']['anime_i2i.json']['mode'] == 'image'
                assert st['workflow_meta']['anime_i2i.json']['has_image'] is True

                # Enable ComfyUI and run img2img job
                client.post('/api/toggle', json={'kind': 'image', 'enable': True, 'confirm': True}).raise_for_status()
                uid = client.post('/api/jobs', json={
                    'kind': 'image', 'asset': 'anime_i2i.json',
                    'text': 'silver hair anime girl', 'detail': 'blurry',
                    'image_path': str(ref_img),
                }).json()['id']
                for _ in range(80):
                    r = client.get('/api/jobs/' + uid).json()
                    if r['state'] == 'done':
                        out = Path(r['output'])
                        assert out.suffix == '.png' and out.read_bytes() == b'FAKE-PNG-OUT'
                        break
                    assert r['state'] != 'failed', r
                    time.sleep(0.1)
                else:
                    raise AssertionError('img2img job timeout')
                assert seen['uploaded'] == 'uploaded_ref.png'
                assert seen['prompt']['2']['inputs']['text'] == 'silver hair anime girl'
                assert seen['prompt']['3']['inputs']['text'] == 'blurry'
                assert seen['prompt']['4']['inputs']['image'] == 'uploaded_ref.png'

                # Switch exclusively to dubbing (GPT-SoVITS + VoiceStudio), then stop both cleanly
                client.post('/api/toggle', json={'kind': 'dubbing', 'enable': True, 'confirm': True}).raise_for_status()
                st2 = client.get('/api/status').json()
                assert 'dubbing' in st2['enabled'] and 'image' not in st2['enabled']
                assert httpx.get(f'http://127.0.0.1:{gsv_port}/openapi.json', trust_env=False).status_code == 200
                assert httpx.get(f'http://127.0.0.1:{studio_port}/api/status', trust_env=False).status_code == 200

                client.post('/api/toggle', json={'kind': 'dubbing', 'enable': False, 'confirm': True}).raise_for_status()
                time.sleep(0.3)
                for p in (gsv_port, studio_port):
                    with socket.socket() as s:
                        assert s.connect_ex(('127.0.0.1', p)) != 0, f'port {p} still open after stop!'
                print('OK · E2E ComfyUI img2img upload/PNG + GPT-SoVITS/VoiceStudio mutex start/stop')
        finally:
            proc.terminate()
            proc.wait(10)
            srv.shutdown()


if __name__ == '__main__':
    test_discovery_multi_layout()
    test_workflow_topology()
    test_e2e_img2img_and_dubbing()
