"""Exercise the native VoiceDesign button through the local queue with a fake renderer."""
import json,os,sys,tempfile,shutil
from pathlib import Path
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
source=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(source))
import desktop as gui
from PySide6.QtTest import QTest

def main():
    with tempfile.TemporaryDirectory() as td:
        root=Path(td)
        for f in ('enginekit.py','params.py','hub.py','settings.toml','devices.py','profiles.py','providers.py'):
            shutil.copy(source/f,root/f)
        for d in ('output','voices','llms'):
            (root/d).mkdir()
        (root/'voices/private.wav').touch()
        model=root/'qwen3-tts-voicedesign.gguf'
        model.touch()
        exe=root/'audiocpp_cli'
        exe.write_text("""#!/usr/bin/env python3
import sys,json,wave
from pathlib import Path
a=sys.argv[1:]
Path('args.json').write_text(json.dumps(a))
with wave.open(a[a.index('--out')+1],'wb') as w:
    w.setnchannels(1)
    w.setsampwidth(2)
    w.setframerate(24000)
    w.writeframes(bytes(480))
""")
        exe.chmod(0o700)
        gui.ROOT=root
        gui.MACHINE=root/'machine.json'
        gui.MACHINE.write_text(json.dumps(dict(audio_cli=str(exe),design=str(model),require_gpu_stats=False,
                                             cards=[dict(id='design',kind='design',name='audio.cpp',tag='VoiceDesign')],
                                             ram_min=1,v_design=0,margin=0,tray=False,llms=str(root/'llms'))))
        gui.TOOLS=gui.prepare(gui.config())
        app=gui.QApplication([])
        w=gui.Main()
        w.show()
        def wait(cond):
            for _ in range(220):
                QTest.qWait(60)
                if cond():return
                if w.backend.poll() is not None:break
            raise AssertionError((w.message.text(),w.state.get('jobs'),(root/'output/service.log').read_text()[-600:]))
        try:
            wait(lambda:bool(w.state))
            assert w.state['voices']==[] and 'base' not in w.state['models']
            w.select('design')
            assert w.kind=='design' and 'design' not in w.state['enabled']
            _,detail,lines=w.pages['design']
            detail.setPlainText('低沉，语速慢')
            lines.setPlainText('我们开始吧。')
            w.switch.click()
            wait(lambda:'design' in w.state['enabled'] and w.submitbutton.isEnabled())
            w.submitbutton.click()
            wait(lambda:w.state['jobs'] and w.state['jobs'][0]['state'] in ('done','failed'))
            job=w.state['jobs'][0]
            assert job['state']=='done' and (root/'output'/job['file']).exists(),job
            wait(lambda:w.track.path is not None and not w.track.busy)
            assert w.track.path==root/'output'/job['file'] and len(w.track.x)==480
            assert w.lower.currentWidget() is w.track
            args=json.loads((root/'args.json').read_text())
            assert args[args.index('--task')+1]=='vdes' and '--voice-ref' not in args
            assert args[args.index('--instruct')+1]==detail.toPlainText()
            assert args[args.index('--text')+1]==lines.toPlainText()
            print('OK • activation to queued to WAV, reference library hidden')
        finally:
            if w.backend.poll() is None:
                w.backend.terminate()
                w.backend.wait(timeout=10)
            w.state.clear();w.busy=False;w.close()
if __name__=='__main__':main()
