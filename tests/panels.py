"""Headless local browser smoke check. Does not need the actual AI software."""
import os,sys,tempfile,time,threading
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import desktop as gui
from studio import permitted,home
from discover import scan
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

def discovery():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        for name in ['StabilityMatrix/Packages/ComfyUI/main.py','StabilityMatrix/Packages/ComfyUI/venv/bin/python',
                     'StabilityMatrix/Packages/InvokeAI/invokeai-root/invokeai.yaml','StabilityMatrix/Packages/InvokeAI/.venv/bin/invokeai-web',
                     'KoboldTTS/Qwen3-TTS/qwen3-tts-12hz-1.7b-voicedesign-q8_0.gguf',
                     'VoiceLibrary/private/qwen3-tts-voicedesign.gguf','koboldcpp/q.gguf',
                     'VoiceStudio/scripts/start_dubbing.sh','VoiceStudio/studio_server.py','GPT-SoVITS/api_v2.py',
                     'GPT-SoVITS/webui.py','StabilityMatrix/Packages/Fooocus/webui.py']:
            p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.touch();p.chmod(0o700)
        found,seen=scan(root)
        assert all(k in found for k in ('llms','comfy_main','comfy_python','invoke_exe','invoke_root','design'))
        assert len(found['design'])==1 and 'VoiceLibrary' not in repr(found)
        assert len(seen)>=6
        shortcut=root/'alias'
        shortcut.symlink_to(root/'VoiceLibrary',target_is_directory=True)
        for path in (root/'VoiceLibrary/private',shortcut):
            try:scan(path)
            except ValueError:pass
            else:raise AssertionError('private folder selected')
        print('OK • program discovery skips reference library')
class Demo(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_GET(self):
        if self.path=='/health':
            payload=b'OK'
        else:
            payload=b"""<!doctype html><meta charset="UTF-8"><title>local</title><body>
            <input id="word" value="ready"><script>
            fetch('/health').then(r=>r.text()).then(t=>{document.title=t})
            </script>"""
        self.send_response(200)
        self.send_header('Content-type','text/html');self.end_headers();self.wfile.write(payload)
def wait_for(cond):
    for i in range(120):
        QTest.qWait(60)
        if cond():return
    raise AssertionError('timed out')
def main():
    discovery()
    assert permitted('ws://127.0.0.1:8188/ws',8188)
    assert not permitted('http://127.0.0.1:8766/',8188)
    assert not permitted('file:///test',8188)
    assert not permitted('https://example.com',8188)
    with tempfile.TemporaryDirectory() as td, ThreadingHTTPServer(('127.0.0.1',0),Demo) as srv:
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        gui.MACHINE=Path(td)/'machine.json'
        gui.MACHINE.write_text('{"cards":[{"id":"chat","kind":"chat","name":"KoboldCpp","tag":"对话"},{"id":"image","kind":"image","name":"ComfyUI","tag":"工作流"}]}')
        gui.TOOLS.clear();gui.TOOLS.update(gui.prepare(gui.config()))
        gui.QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        app=gui.QApplication([])
        app.setStyle('Fusion');app.setStyleSheet(gui.STYLE)
        w=gui.Main(True);w.show()
        assert 'base' not in w.plugs and w.kind=='chat' and w.web is None
        w.professional()
        w.selector.addItem('local test',srv.server_port);w.selector.setCurrentIndex(w.selector.count()-1)
        w.open_panel()
        wait_for(lambda:w.web.title()=='OK')
        w.web.page().runJavaScript("document.getElementById('word').value='draft'")
        w.quick_mode();QTest.qWait(200);w.professional()
        results=[]
        w.web.page().runJavaScript("document.getElementById('word').value",0,results.append)
        wait_for(lambda:len(results)>0)
        assert results==['draft'],results
        gui.QMessageBox.question=lambda *args:gui.QMessageBox.Yes
        assert w.drop_panel() and w.web is None
        QTest.qWait(200);w.close();srv.shutdown()
        print('OK • local HTTP, JavaScript, mode switch, page state and release')
if __name__=='__main__':main()
