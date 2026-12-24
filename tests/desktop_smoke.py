"""Qt UI test in a temporary profile. No live inference required."""
import os,sys,json,time,tempfile
from pathlib import Path
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import desktop as gui
try:from PySide6.QtTest import QTest
except ImportError:from PyQt5.QtTest import QTest

def main():
    with tempfile.TemporaryDirectory() as d:
        gui.MACHINE=Path(d)/'machine.json'
        gui.MACHINE.write_text(json.dumps({'cards':[{'id':'chat','kind':'chat','name':'KoboldCpp','tag':'对话'},{'id':'invoke','kind':'invoke','name':'InvokeAI','tag':'画布生图'}]}))
        gui.TOOLS.clear();gui.TOOLS.update(gui.prepare(gui.config()))
        app=gui.QApplication([]);app.setStyleSheet(gui.STYLE)
        old=gui.Main(True)
        settings=gui.Settings(old)
        settings.extra.append(dict(id='ext_c0de1234',name='Ollama',protocol='openai',port=11434,budget=2048))
        settings.relist();settings.save()
        assert json.loads(gui.MACHINE.read_text())['extra'][0]['name']=='Ollama'
        gui.TOOLS.clear();gui.TOOLS.update(gui.prepare(gui.config()))
        w=gui.Main(True)
        w.show()
        w.select('ext_c0de1234')
        w.provider_data(w.kind,dict(models=[dict(id='abc',name='alpha',base='chat')],loras=[]))
        assert w.pages[w.kind][0].currentData()=='abc'
        w.select('invoke')
        opt=dict(models=[dict(id='one',name='one',base='sdxl'),dict(id='two',name='two',base='sd-1')],
                 loras=[dict(id='style',name='warm',base='sdxl')])
        w.provider_data('invoke',opt)
        models=w.pages['invoke'][0];models.setCurrentIndex(1)
        assert w.ivlor.count()==2
        w.ivlor.setCurrentIndex(1);models.setCurrentIndex(2)
        assert w.ivlor.count()==1 and w.ivlor.currentData()=='' and w.resolution.currentIndex()==4
        w.pages['invoke'][2].setPlainText('water')
        captured={}
        w.request=lambda route,data,cb:captured.update(data)
        w.submit();assert captured['width']==512 and captured['asset']=='two'
        p=w.plugs['invoke'];p.state(True,'测试')
        QTest.qWait(120);w.quiet=True;w.animations()
        assert p.timer.interval()==150
        w.hide();QTest.qWait(120);assert not p.timer.isActive()
        w.show();QTest.qWait(120);assert p.timer.isActive()
        w.close();old.close()
        print('OK · profile save, new slot, model selector, LoRA filter, text submission, animation pause and resume')
if __name__=='__main__':main()
