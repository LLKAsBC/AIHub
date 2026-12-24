"""E2E tests for A1111 adapter, OpenAI TTS adapter, custom_web lifecycle, and Position A dynamic cards UI."""
import base64
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import httpx

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

PNG_BYTES = b'\x89PNG\r\n\x1a\n' + b'\x00' * 40
WAV_BYTES = b'RIFF' + (40).to_bytes(4, 'little') + b'WAVEfmt ' + b'\x00' * 36


def free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


class FakeA1111(BaseHTTPRequestHandler):
    seen_payload = None

    def log_message(self, *args):
        pass

    def _send(self, obj, code=200):
        self.send_response(code)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        self.wfile.write(json.dumps(obj).encode())

    def do_GET(self):
        if self.path == '/sdapi/v1/sd-models':
            self._send([{'title': 'animagine-xl-4.safetensors', 'model_name': 'animagine-xl-4'}])
        elif self.path == '/sdapi/v1/loras':
            self._send([{'name': 'anime_style', 'alias': 'anime_style'}])
        elif self.path == '/sdapi/v1/progress':
            self._send({'state': {'job_count': 0}})
        else:
            self._send({}, 404)

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/sdapi/v1/txt2img':
            FakeA1111.seen_payload = body
            self._send({'images': [base64.b64encode(PNG_BYTES).decode()], 'info': json.dumps({'seed': 12345})})
        else:
            self._send({}, 404)


class FakeOpenAITTS(BaseHTTPRequestHandler):
    seen_payload = None

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.end_headers()
        if self.path == '/v1/models':
            self.wfile.write(json.dumps({'data': [{'id': 'kokoro-v1'}]}).encode())
        elif self.path == '/v1/audio/voices':
            self.wfile.write(json.dumps({'voices': ['af_heart', 'zf_xiaobei']}).encode())
        else:
            self.wfile.write(b'{}')

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/v1/audio/speech':
            FakeOpenAITTS.seen_payload = body
            self.send_response(200)
            self.send_header('Content-Type', 'audio/wav')
            self.end_headers()
            self.wfile.write(WAV_BYTES)
        else:
            self.send_response(404)
            self.end_headers()


def test_e2e_adapters_and_custom_web():
    ext_a1111 = 'ext_a1111001'
    ext_tts = 'ext_00007751'
    ext_web = 'ext_c0570001'
    web_port = free_port()

    with tempfile.TemporaryDirectory() as td, \
            ThreadingHTTPServer(('127.0.0.1', 0), FakeA1111) as s_a1111, \
            ThreadingHTTPServer(('127.0.0.1', 0), FakeOpenAITTS) as s_tts:
        tmp = Path(td)
        for f in ('devices.py', 'profiles.py', 'providers.py', 'enginekit.py', 'params.py', 'hub.py', 'workflows.py', 'image_graph.py', 'settings.toml'):
            shutil.copy(ROOT / f, tmp / f)
        threading.Thread(target=s_a1111.serve_forever, daemon=True).start()
        threading.Thread(target=s_tts.serve_forever, daemon=True).start()

        # Tiny python script that acts as a custom managed WebUI server on web_port
        dummy_web = tmp / 'dummy_webui.py'
        dummy_web.write_text(f"""import http.server, socketserver
class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'hello webui')
socketserver.TCPServer.allow_reuse_address = True
with socketserver.TCPServer(('127.0.0.1', {web_port}), H) as srv:
    srv.serve_forever()
""")

        cfg = {
            'cards': [
                {'id': ext_a1111, 'kind': 'a1111', 'name': 'Forge', 'tag': 'A1111生图', 'port': s_a1111.server_port, 'budget': 2},
                {'id': ext_tts, 'kind': 'openai_tts', 'name': 'Kokoro', 'tag': '语音合成', 'port': s_tts.server_port, 'budget': 2},
                {'id': ext_web, 'kind': 'custom_web', 'name': 'OpenWebUI', 'tag': '托管WebUI', 'port': web_port, 'budget': 2,
                 'cmd': f'"{sys.executable}" "{dummy_web}"', 'cwd': str(tmp)},
            ],
            'llms': str(tmp),
            'exclusive': False,
            'require_gpu_stats': False,
            'ram_min': 1,
            'margin': 1,
        }
        (tmp / 'machine.json').write_text(json.dumps(cfg))
        proc = subprocess.Popen([sys.executable, 'hub.py'], cwd=tmp)
        try:
            with httpx.Client(base_url='http://127.0.0.1:8766', trust_env=False) as client:
                for _ in range(120):
                    assert proc.poll() is None
                    try:
                        if (tmp / '.session').exists() and client.get('/').status_code == 404:
                            break
                    except httpx.HTTPError:
                        pass
                    time.sleep(0.1)
                else:
                    raise AssertionError('hub startup timeout')
                client.headers.update({'x-hub': (tmp / '.session').read_text().strip()})

                # 1. A1111 toggle + catalog + txt2img
                client.post('/api/toggle', json={'kind': ext_a1111, 'enable': True}).raise_for_status()
                prov = client.get('/api/providers/' + ext_a1111).json()
                assert prov['models'][0]['id'] == 'animagine-xl-4.safetensors'
                assert prov['loras'][0]['id'] == 'anime_style'
                r = client.post('/api/jobs', json={
                    'kind': ext_a1111, 'asset': 'animagine-xl-4.safetensors',
                    'text': '1girl, anime, sky', 'detail': 'blurry',
                    'lora': 'anime_style', 'strength': 0.75, 'width': 832, 'height': 1216, 'steps': 20, 'cfg_scale': 6.0, 'seed': 77,
                })
                assert r.status_code == 202, r.text
                jid = r.json()['id']
                for _ in range(80):
                    st = client.get('/api/jobs/' + jid).json()
                    if st['state'] in ('done', 'failed'):
                        break
                    time.sleep(0.1)
                assert st['state'] == 'done', st
                assert (tmp / 'output' / st['file']).read_bytes() == PNG_BYTES
                assert '<lora:anime_style:0.75>' in FakeA1111.seen_payload['prompt']

                # 2. OpenAI TTS toggle + catalog + speech synthesis
                client.post('/api/toggle', json={'kind': ext_tts, 'enable': True}).raise_for_status()
                tprov = client.get('/api/providers/' + ext_tts).json()
                assert tprov['models'][0]['id'] == 'kokoro-v1'
                assert [v['id'] for v in tprov['voices']] == ['af_heart', 'zf_xiaobei']
                r2 = client.post('/api/jobs', json={
                    'kind': ext_tts, 'asset': 'kokoro-v1', 'detail': 'zf_xiaobei', 'text': '你好，测试配音。',
                })
                assert r2.status_code == 202, r2.text
                jid2 = r2.json()['id']
                for _ in range(80):
                    st2 = client.get('/api/jobs/' + jid2).json()
                    if st2['state'] in ('done', 'failed'):
                        break
                    time.sleep(0.1)
                assert st2['state'] == 'done', st2
                assert (tmp / 'output' / st2['file']).read_bytes() == WAV_BYTES
                assert FakeOpenAITTS.seen_payload['voice'] == 'zf_xiaobei'

                # 3. custom_web auto-launch -> port reachable -> clean stop
                client.post('/api/toggle', json={'kind': ext_web, 'enable': True}).raise_for_status()
                status = client.get('/api/status').json()
                assert ext_web in status['enabled'] and ext_web in status['owned']
                assert httpx.get(f'http://127.0.0.1:{web_port}', trust_env=False).text == 'hello webui'
                client.post('/api/toggle', json={'kind': ext_web, 'enable': False, 'confirm': True}).raise_for_status()
                time.sleep(0.3)
                status2 = client.get('/api/status').json()
                assert ext_web not in status2['enabled'] and ext_web not in status2['owned']
                with socket.socket() as probe:
                    assert probe.connect_ex(('127.0.0.1', web_port)) != 0
        finally:
            proc.terminate()
            proc.wait(15)
            s_a1111.shutdown()
            s_tts.shutdown()
    print('OK · E2E A1111 txt2img + OpenAI TTS WAV + custom_web managed start/stop')


def test_position_a_ui_and_dynamic_cards():
    import desktop as gui
    with tempfile.TemporaryDirectory() as td:
        gui.MACHINE = Path(td) / 'machine.json'
        gui.MACHINE.write_text(json.dumps({
            'cards': [
                {'id': 'image', 'kind': 'image', 'name': 'ComfyUI', 'tag': '二次元生图主力'},
                {'id': 'ext_a1111001', 'kind': 'a1111', 'name': 'Forge', 'tag': 'A1111生图', 'port': 7860, 'budget': 4096},
                {'id': 'ext_00007751', 'kind': 'openai_tts', 'name': 'Kokoro', 'tag': '语音合成', 'port': 8880, 'budget': 1024},
                {'id': 'ext_c0570001', 'kind': 'custom_web', 'name': 'OpenWebUI', 'tag': '托管WebUI', 'port': 7861, 'budget': 4096},
            ]
        }))
        gui.TOOLS.clear()
        gui.TOOLS.update(gui.prepare(gui.config()))
        app = gui.QApplication.instance() or gui.QApplication([])
        w = gui.Main(True)
        w.show()
        assert len(w.plugs) == 4 and w.empty_box.isHidden() and not w.main_box.isHidden()
        assert w.title.text() == 'ComfyUI'
        assert not hasattr(w, 'mode')  # 互斥启用 line removed
        assert len(w.meters) == 2      # GPU VRAM & System RAM moved to left sidebar
        # External advanced tool (ComfyUI): Pro mode hidden, Native window button visible
        w.select('image')
        assert w.more.isHidden() and not w.orig_btn.isHidden()
        # Switch to custom_web: inspector button hidden, orig_btn visible
        w.select('ext_c0570001')
        assert w.more.isHidden() and not w.orig_btn.isHidden()
        # Switch to a1111 & openai_tts: provider_data populates models/loras/voices
        w.select('ext_a1111001')
        w.provider_data('ext_a1111001', {'models': [{'id': 'm1', 'name': 'XL', 'base': 'sd'}], 'loras': [{'id': 'l1', 'name': 'Style', 'base': 'sd'}]})
        assert w.pages['ext_a1111001'][0].currentData() == 'm1'
        w.select('ext_00007751')
        w.provider_data('ext_00007751', {'models': [{'id': 'k1', 'name': 'kokoro', 'base': 'tts'}], 'voices': [{'id': 'af_heart', 'name': 'af_heart'}]})
        assert w.tts_voices['ext_00007751'].currentData() == 'af_heart'
        w.close()
    print('OK · Position A UI, inline bottom inspector, left meters, A1111/TTS/custom_web pages')


if __name__ == '__main__':
    test_e2e_adapters_and_custom_web()
    test_position_a_ui_and_dynamic_cards()
