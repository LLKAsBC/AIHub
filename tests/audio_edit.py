"""Offscreen signal, editing, preview and file tests. Set AIH_AUDIO_TEST=1 with a test sink."""
import os,sys,tempfile
from pathlib import Path
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import desktop as gui
import voice_track as vt
from PySide6.QtTest import QTest
from PySide6.QtCore import QPoint, Qt
import numpy as np
if os.environ.get('AIH_AUDIO_TEST')=='mock':
    # Keep real QBuffer/Qt timers. Replace only the missing device and sink.
    from PySide6 import QtMultimedia as mm
    from PySide6.QtCore import QElapsedTimer
    class Device:
        def isNull(self):return False
        def isFormatSupported(self,fmt):return fmt.channelCount()==2 and fmt.sampleRate()==vt.SR
    class Devices:
        @staticmethod
        def defaultAudioOutput():return Device()
    class Sink:
        def __init__(self,*a):self.timer=QElapsedTimer();self.loops=0
        def start(self,buf):
            self.timer.start();self.buf=buf;assert buf.pos()==0
            self.data=buf.readAll();self.loops+=1
        def processedUSecs(self):return self.timer.elapsed()*1000
        def state(self):
            return mm.QAudio.IdleState if self.processedUSecs()*vt.SR*4>=len(self.data)*1000000 else mm.QAudio.ActiveState
        def stop(self):pass
        def deleteLater(self):pass
    mm.QMediaDevices=Devices;mm.QAudioSink=Sink
app=gui.QApplication([]);app.setStyle('Fusion');app.setStyleSheet(gui.STYLE)
_tmp_cfg=tempfile.TemporaryDirectory()
gui.MACHINE=Path(_tmp_cfg.name)/'machine.json'
gui.MACHINE.write_text('{"cards":[{"id":"design","kind":"design","name":"audio.cpp","tag":"VoiceDesign"}]}')
gui.TOOLS.clear();gui.TOOLS.update(gui.prepare(gui.config()))
w=gui.Main(True);w.resize(1280,935);w.show();e=w.track
def wait(cond):
    for _ in range(350):
        QTest.qWait(12)
        if cond():return
    raise AssertionError(e.note.text())
def freq(x):
    return np.argmax(abs(np.fft.rfft(x*np.hanning(len(x)))))*vt.SR/len(x)
with tempfile.TemporaryDirectory() as td:
    t=np.arange(vt.SR*5)/vt.SR
    amp=sum(np.exp(-((t-s)/d)**2)*vol for s,d,vol in [(.21,.1,.3),(.49,.12,.43),(.98,.08,.4),(1.24,.07,.5),(1.47,.1,.3),(1.74,.14,.58),(2.02,.12,.35),(2.71,.08,.34),(2.93,.09,.56),(3.21,.1,.28),(3.45,.08,.44),(3.88,.12,.46),(4.15,.09,.54),(4.4,.07,.35),(4.62,.12,.3)])
    x=(amp*np.sin(2*np.pi*250*t)).astype('f')
    if os.environ.get('AIH_PREVIEW'):
        x*=np.random.default_rng(7).uniform(.19,1.1,len(x)).astype('f')*(.89+.11*np.cos(t*83))
        x[vt.SR*2:vt.SR*2+3000]=0
    src=Path(td)/'配音 01.wav';vt.export(src,x);ref=src.read_bytes()
    assert e.load(src);wait(lambda:not e.busy)
    raw=e.x.copy();assert len(raw)==len(x)
    wave=e.wave
    def pt(sec):return QPoint(round(sec/5*wave.width()),wave.height()//2)
    QTest.mousePress(wave,Qt.LeftButton,pos=pt(1.51));QTest.mouseMove(wave,pt(2.22));QTest.mouseRelease(wave,Qt.LeftButton,pos=pt(2.22))
    a,b=e.a,e.b;assert abs(b-a-.71*vt.SR)<.02*vt.SR
    e.preset_change(1)
    w.pages['design'][1].setPlainText('年轻女声，语速自然，最后一句略带惊讶。')
    w.pages['design'][2].setPlainText('这一次，我以为，胜负已经定了。')
    w.message.setText('测试预览，波形使用合成的测试信号。')
    e.note.setText('拖动选择范围，试听后点应用。橙线标记当前播放位置。')
    if os.environ.get('AIH_PREVIEW'):
        QTest.qWait(100);w.grab().save('../AIHub-Voice-0.5.png');print(w.width(),w.minimumSizeHint(),wave.size())
    if os.environ.get('AIH_AUDIO_TEST'):
        e.demo.click();wait(lambda:not e.busy);assert e.sink is not None
        wait(lambda:e.sink is None);assert e.cursor==b and np.array_equal(e.x,raw)
        e.loop.setChecked(True);e.toggle();QTest.qWait(1050);assert e.sink and e.cursor<b
        if os.environ.get('AIH_AUDIO_TEST')=='mock':assert e.sink.loops>1
        e.stop()
    e.apply.click();wait(lambda:not e.busy)
    assert e.dirty and not e.load(src,auto=True)
    assert np.array_equal(e.x[:a],raw[:a]) and np.array_equal(e.x[e.b:],raw[b:])
    assert e.b-e.a==round((b-a)*1.1)
    assert abs(freq(e.x[a:e.b])-250*2**(.5/12))<4
    assert e.x[a:e.b].std()>raw[a:b].std()*1.1
    e.undo();assert np.array_equal(e.x,raw)
    for p in [3,4]:
        e.preset_change(p);e.render(True);wait(lambda:not e.busy);assert not np.array_equal(e.x,raw);e.undo()
    e.zoom(2);assert wave.zoom==2;wave.fit()
    try:vt.export(src,e.x)
    except FileExistsError:pass
    else:raise AssertionError('must not replace')
    assert ref==src.read_bytes()
    e.dirty=False;w.close();print('OK waveform drag, pitch, length, volume, curves, undo, source protection, playback =',os.environ.get('AIH_AUDIO_TEST','0'))
