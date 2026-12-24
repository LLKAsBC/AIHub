"""Non-destructive mono voice editor for AIHub. Times are stored as sample offsets."""
import os, math, subprocess, sys, wave
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from enginekit import binary,user_dir,external_env
from PySide6.QtCore import Qt, QTimer, QRectF, QBuffer, QIODevice, QByteArray
from PySide6.QtGui import QColor, QPainter, QPen, QShortcut, QKeySequence
from PySide6.QtWidgets import (QWidget, QPushButton, QLabel, QHBoxLayout, QVBoxLayout,
    QComboBox, QDoubleSpinBox, QCheckBox, QScrollBar, QFileDialog, QMessageBox, QApplication)

SR=48000
def ff(args, data=None):
    try:
        exe=binary(user_dir(),{},'ffmpeg') or 'ffmpeg'
        kw={'creationflags':subprocess.CREATE_NO_WINDOW} if sys.platform=='win32' else {}
        result=subprocess.run([exe,'-nostdin','-v','error',*args,'-ar',str(SR),'-ac','1','-f','f32le','pipe:1'],
                              input=data, env=external_env(exe),capture_output=True,timeout=100,**kw)
    except FileNotFoundError:
        raise ValueError('请在引擎库中安装或指定 FFmpeg。')
    if result.returncode:
        err=result.stderr.decode(errors='replace')
        if 'rubberband' in err:raise ValueError('此 FFmpeg 不支持当前调音参数。请在引擎库中切换到含 rubberband 滤镜的完整版。')
        raise ValueError('音频处理失败。'+err[-260:])
    return np.frombuffer(result.stdout,dtype='<f4')
def decode(path):
    a=ff(['-protocol_whitelist','file,pipe','-i',str(Path(path).resolve()),'-vn','-t','1201'])
    if len(a)>1200*SR:raise ValueError('单条配音上限为 20 分钟，请先分段。')
    if not len(a) or not np.all(np.isfinite(a)):raise ValueError('未读到有效音频。')
    return a
def tune(src,semi,db,percent,curve):
    n=len(src);m=round(n*percent/100)
    if n<SR*.045: raise ValueError('请至少选中 45 毫秒。建议选中一个完整音节。')
    def shift(st):
        if st==0 and n==m:return src.copy()
        pad=SR//4
        x=np.pad(src,(pad,pad))
        out=ff(['-f','f32le','-ar',str(SR),'-ac','1','-i','pipe:0','-af',
                f'rubberband=pitch={2**(st/12)}:tempo={n/m}:pitchq=quality:formant=preserved'],x.tobytes())
        p=round(pad*m/n)
        if len(out)<p+m:raise ValueError('处理后的音频长度异常，已保留原始选区。')
        return out[p:p+m].copy()
    y=shift(semi)
    if curve:
        rising=np.linspace(0,1,m,dtype='f')
        rising=np.clip((rising-.25)/.7,0,1)
        blend=rising*rising*(3-2*rising)
        y=y*(1-blend)+shift(semi+curve)*blend
    y*=10**(db/20)
    # Blend the first and last 9 ms back into the unmodified boundary samples.
    k=min(round(.009*SR),n//4,m//4)
    a=np.linspace(0,1,k,dtype='f')
    y[:k]=src[:k]*(1-a)+y[:k]*a
    y[-k:]=src[-k:]*a+y[-k:]*(1-a)
    if not np.all(np.isfinite(y)):raise ValueError('无效采样，已保留原始选区。')
    v=abs(y)>.88
    y[v]=np.sign(y[v])*(.88+.119*np.tanh((abs(y[v])-.88)/.119))
    return y
def pcm(x):
    return np.rint(np.clip(x,-1,1)*32767).astype('<i2')
def export(path,x):
    # Never truncate an existing file, including a symlink to the input.
    with open(path,'xb') as fd:
        with wave.open(fd,'wb') as w:
            w.setparams((1,2,SR,0,'NONE','NONE'));w.writeframes(pcm(x).tobytes())
def clock(s):
    ms=round(1000*s/SR)
    return f'{ms//60000:02}:{ms//1000%60:02}.{ms%1000:03}'

class Waveform(QWidget):
    def __init__(self,editor):
        super().__init__();self.e=editor;self.drag=None;self.zoom=1;self.left=0
        self.setMinimumHeight(80);self.setCursor(Qt.CrossCursor)
        self.setToolTip('单击定位，拖动选区，滚轮缩放。拖动下方滚动条平移。')
    def span(self):
        return max(1,int(len(self.e.x)/self.zoom))
    def fit(self):
        self.zoom=1;self.move_view(0)
    def move_view(self,left):
        bar=self.e.bar
        bar.setRange(0,max(0,len(self.e.x)-self.span()));bar.setPageStep(self.span())
        bar.setValue(int(left));self.left=bar.value();bar.setVisible(self.zoom>1);self.update()
    def change_zoom(self,scale,frac=.5):
        origin=self.left+self.span()*frac
        self.zoom=min(max(1,len(self.e.x)/(.12*SR)),max(1,self.zoom*scale))
        self.move_view(origin-self.span()*frac)
    def wheelEvent(self,event):
        self.change_zoom(1.6 if event.angleDelta().y()>0 else 1/1.6,event.position().x()/self.width())
        event.accept()
    def at(self,event):
        return int(self.left+self.span()*max(0,min(1,event.position().x()/self.width())))
    def mousePressEvent(self,event):
        e=self.e
        if e.busy or not len(e.x):return
        e.stop();p=self.at(event);self.drag=p
        tol=self.span()*5/self.width()
        if e.b>e.a:
            if abs(e.a-p)<tol:self.drag=e.b
            elif abs(e.b-p)<tol:self.drag=e.a
        self.mouseMoveEvent(event)
    def mouseMoveEvent(self,event):
        if self.drag is None or self.e.busy:return
        e=self.e;e.a,e.b=sorted((self.drag,self.at(event)));e.cursor=e.a;e.sync()
    def mouseReleaseEvent(self,event):self.drag=None
    def paintEvent(self,event):
        e=self.e;w,h=self.width(),self.height();q=QPainter(self)
        q.fillRect(self.rect(),QColor('#101923'))
        if not len(e.x):
            q.setPen(QColor('#93aab9'));q.drawText(self.rect(),Qt.AlignCenter,'生成配音后自动显示波形，或打开本地音频');q.end();return
        sp=self.span();l=self.left;mid=(h+19)//2
        pos=lambda t:round((t-l)*w/sp)
        left,right=pos(e.a),pos(e.b)
        q.fillRect(QRectF(left,0,right-left,h),QColor('#24464b'))
        f=q.font();f.setPixelSize(11);q.setFont(f)
        step=next(s for s in (.01,.02,.05,.1,.2,.5,1,2,5,10,15,30,60,120,300,600,1200) if s*SR*w/sp>65)
        for i in range(math.ceil(l/(step*SR)),math.ceil((l+sp)/(step*SR))):
            px=pos(i*step*SR);q.setPen(QColor('#273641'));q.drawLine(px,17,px,h)
            q.setPen(QColor('#91a8b9'));q.drawText(px+4,14,clock(i*step*SR)[:5 if step>=1 else 8])
        q.setPen(QColor('#41505d'));q.drawLine(0,mid,w,mid)
        cache=(id(e.x),l,sp,w)
        if getattr(self,'cache',None)!=cache:
            y=e.x[l:l+sp];d=min(w,len(y));bins=(np.arange(d)*len(y)//d)
            self.peaks=np.maximum.reduceat(np.abs(y),bins);self.cache=cache
        for i,peak in enumerate(self.peaks):
            xx=int(i*w/len(self.peaks));hh=round(float(peak)**.68*(h-24)/2)
            if hh:
                q.setPen(QColor('#a2ffda' if left<=xx<right else '#689fb9'));q.drawLine(xx,mid-hh,xx,mid+hh)
        if right>left:
            for xx in (left,right):
                q.setPen(QColor('#8ae3cd'));q.drawLine(xx,0,xx,h);q.fillRect(xx-2,0,5,6,QColor('#8ae3cd'))
        xx=pos(e.cursor);q.setPen(QPen(QColor('#ffbf76'),2));q.drawLine(xx,0,xx,h);q.end()

class VoiceTrack(QWidget):
    def __init__(self,parent=None):
        super().__init__(parent)
        self.x=np.zeros(0,'f');self.a=self.b=self.cursor=0;self.path=None
        self.history=[];self.dirty=False;self.busy=False;self.sink=None;self.future=None
        self.pool=ThreadPoolExecutor(max_workers=1);self.buffer=None
        self.setObjectName('voiceTrack')
        self.setStyleSheet('''QWidget#voiceTrack {background:#191f28;}
          QPushButton, QDoubleSpinBox, QComboBox {font-size:13px; min-height:19px; padding:3px 7px; border-radius:6px}
          QPushButton#apply {color:#142b29; background:#84dfc5;font-weight:600}
          QPushButton:disabled,QPushButton#apply:disabled {color:#83929e; background:#252f39}
          QLabel,QCheckBox {font-size:12px; color:#a4bbce;background:transparent}
          QScrollBar:horizontal {height:9px;background:#17212c}
          QScrollBar::handle:horizontal {background:#59788c;min-width:24px}''')
        lay=QVBoxLayout(self);lay.setContentsMargins(4,4,4,4);lay.setSpacing(6)
        def row():
            r=QHBoxLayout();r.setSpacing(6);lay.addLayout(r);return r
        def btn(name,fn):
            b=QPushButton(name);b.clicked.connect(lambda checked=False:fn())
            b.setCursor(Qt.PointingHandCursor);r.addWidget(b);return b
        r=row()
        self.load_btn=btn('导入',self.choose)
        self.play_btn=btn('播放',self.toggle)
        self.loop=QCheckBox('循环');r.addWidget(self.loop)
        self.clock=QLabel();r.addWidget(self.clock);r.addStretch()
        self.out=btn('−',lambda:self.zoom(.5));self.plus=btn('＋',lambda:self.zoom(2))
        self.fit_btn=btn('全览',lambda:self.wave.fit())
        self.undo_btn=btn('撤销',self.undo);self.save_btn=btn('另存 WAV',self.save)
        self.wave=Waveform(self);lay.addWidget(self.wave,1)
        self.bar=QScrollBar(Qt.Horizontal);self.bar.hide();lay.addWidget(self.bar)
        self.bar.valueChanged.connect(self.scroll)
        r=row()
        def spin(name,lo,hi,step,suf):
            r.addWidget(QLabel(name));s=QDoubleSpinBox();s.setDecimals(1 if step<1 else 0)
            s.setRange(lo,hi);s.setSingleStep(step);s.setSuffix(suf);r.addWidget(s);return s
        self.preset=QComboBox();self.preset.addItems(['手动','重读','轻读','尾音上扬','尾音下沉','还原参数'])
        self.preset.activated.connect(self.preset_change);r.addWidget(self.preset)
        self.pitch=spin('音高',-5,5,.5,' 半音');self.gain=spin('音量',-18,9,.5,' dB')
        self.length=spin('时长',65,155,1,'%');self.length.setValue(100)
        self.curve=QComboBox();self.curve.addItems(['平移','上扬','下沉']);r.addWidget(self.curve)
        self.curve.setToolTip('平移保持原有起伏。上扬和下沉在选区末尾额外变化两个半音。')
        for spinbox in (self.pitch,self.gain,self.length):
            spinbox.valueChanged.connect(lambda _:self.preset.setCurrentIndex(0))
        self.curve.activated.connect(lambda _:self.preset.setCurrentIndex(0))
        r.addStretch()
        self.demo=btn('试听',lambda:self.render(False));self.apply=btn('应用',lambda:self.render(True));self.apply.setObjectName('apply')
        self.note=QLabel();self.note.setMinimumWidth(10);self.note.setTextFormat(Qt.PlainText)
        lay.addWidget(self.note);self.note.setText('点击定位，拖选要调整的字，滚轮缩放。试听不会改写原音。')
        self.timer=QTimer(self);self.timer.timeout.connect(self.tick)
        self.poll=QTimer(self);self.poll.setInterval(30);self.poll.timeout.connect(self.complete)
        self.short=QShortcut(QKeySequence('Space'),self);self.short.setContext(Qt.WidgetWithChildrenShortcut)
        self.short.activated.connect(self.toggle);self.sync()
    def preset_change(self,i):
        v=[None,(.5,2.5,110,0),(-.5,-3,96,0),(0,0,105,1),(0,0,105,2),(0,0,100,0)][i]
        if not v:return
        self.pitch.setValue(v[0]);self.gain.setValue(v[1]);self.length.setValue(v[2])
        self.curve.setCurrentIndex(v[3]);self.preset.setCurrentIndex(i if i!=5 else 0)
    def scroll(self,n):
        self.wave.left=n;self.wave.update()
    def zoom(self,factor):
        w=self.wave;c=(self.a+self.b)//2 if self.b>self.a else self.cursor
        w.change_zoom(factor);w.move_view(c-w.span()/2)
    def sync(self):
        loaded=len(self.x)>0 and not self.busy
        self.clock.setText(clock(self.cursor)+'  /  '+clock(len(self.x))+('    选中 %.3f 秒'%((self.b-self.a)/SR) if self.b>self.a else ''))
        self.play_btn.setText('停止' if self.sink is not None else ('听选区' if self.b>self.a else '播放'))
        self.play_btn.setEnabled(loaded);self.load_btn.setEnabled(not self.busy)
        self.save_btn.setEnabled(loaded);self.undo_btn.setEnabled(bool(self.history) and loaded)
        for control in [self.demo,self.apply]:control.setEnabled(loaded and self.b-self.a>=.045*SR)
        for control in [self.preset,self.pitch,self.length,self.gain,self.curve]:control.setEnabled(not self.busy)
        self.wave.update()
    def later(self,task,done):
        self.stop();self.wave.drag=None;self.busy=True;self.sync()
        self.note.setText('正在处理音频…');self.future=self.pool.submit(task);self.done=done;self.poll.start()
    def complete(self):
        if not self.future.done():return
        self.poll.stop();self.busy=False
        try:self.done(self.future.result())
        except Exception as exc:self.note.setText('处理失败，原件已保留。');QMessageBox.warning(self,'配音音轨',str(exc))
        self.future=self.done=None;self.sync()
    def confirm(self):
        if not self.dirty and not self.busy:return True
        return QMessageBox.question(self,'尚未另存','放弃当前音轨未另存的调整？原文件不会改变。',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)==QMessageBox.Yes
    def choose(self):
        path,_=QFileDialog.getOpenFileName(self,'导入配音','','音频 (*.wav *.flac *.mp3 *.ogg *.m4a *.opus);;全部文件 (*)')
        if path:self.load(path)
    def load(self,path,auto=False):
        if self.busy or (auto and (self.dirty or self.sink is not None)):return False
        if not self.confirm():return False
        path=Path(path)
        def ready(data):
            self.wave.cache=None;self.x=data;self.path=path;self.a=self.b=self.cursor=0
            self.dirty=False;self.history.clear();self.wave.fit();self.preset_change(5)
            self.note.setToolTip(str(path))
            self.note.setText(path.name[:32]+'    拖选一个字，选“重读”或调参数，再试听和应用。')
        self.later(lambda:decode(path),ready);return True
    def render(self,apply):
        if self.busy or self.b-self.a<.045*SR:return
        a,b=self.a,self.b;raw=self.x[a:b].copy()
        args=(self.pitch.value(),self.gain.value(),self.length.value(),(0,2,-2)[self.curve.currentIndex()])
        if args==(0,0,100,0):
            if not apply:self.play(raw,a,b)
            else:self.note.setText('请先选择重读、轻读或调整参数。')
            return
        def finished(y):
            if not apply:
                self.note.setText('试听调音效果，点“听选区”对比。满意后点“应用”。')
                self.play(y,a,b);return
            self.history.append((a,len(y),raw))
            while len(self.history)>24 or (len(self.history)>1 and sum(r.nbytes for _,_,r in self.history)>64*1024*1024):
                self.history.pop(0)
            self.replace(a,b,y)
            self.note.setText('已应用。单击选区外可听整句，撤销可恢复。另存 WAV 后再交给达芬奇。')
            self.preset_change(5)
        self.later(lambda:tune(raw,*args),finished)
    def replace(self,a,b,y):
        self.x=np.concatenate([self.x[:a],y,self.x[b:]])
        self.a=self.cursor=a;self.b=a+len(y);self.dirty=True;self.wave.cache=None
        self.wave.move_view(min(a,self.wave.left));self.sync()
    def undo(self):
        if self.history and not self.busy:
            self.stop();a,n,old=self.history.pop();self.replace(a,a+n,old);self.note.setText('已撤销上一次调整。')
    def save(self):
        if not self.path or self.busy:return
        self.stop()
        default=self.path.with_name(self.path.stem+'_调音.wav')
        path,_=QFileDialog.getSaveFileName(self,'另存为新文件',str(default),'WAV (*.wav)',options=QFileDialog.DontConfirmOverwrite)
        if not path:return
        if not path.lower().endswith('.wav'):path+='.wav'
        try:export(path,self.x)
        except FileExistsError:QMessageBox.warning(self,'保留已有文件','已存在同名文件，请换一个文件名。');return
        except OSError as exc:QMessageBox.warning(self,'导出失败',str(exc));return
        self.dirty=False;self.note.setText('已另存 48 kHz 单声道 WAV    '+Path(path).name[:40])
    def toggle(self):
        if self.sink is not None:self.stop();return
        if self.busy or not len(self.x):return
        a,b=(self.a,self.b) if self.b>self.a else (self.cursor if self.cursor<len(self.x)-1 else 0,len(self.x))
        self.play(self.x[a:b],a,b)
    def play(self,x,a,b):
        try:
            from PySide6.QtMultimedia import QAudioSink,QAudioFormat,QMediaDevices
        except ImportError:
            self.note.setText('无法加载 Qt 音频组件，请检查 PySide6 与系统音频库。');return
        self.stop();device=QMediaDevices.defaultAudioOutput()
        if device.isNull():self.note.setText('没有检测到音频设备。请检查系统输出，仍可调音和另存。');return
        fmt=QAudioFormat();fmt.setSampleRate(SR);fmt.setSampleFormat(QAudioFormat.Int16);fmt.setChannelCount(2)
        if not device.isFormatSupported(fmt):
            self.note.setText('默认设备不支持 48 kHz 双声道播放，请切换设备。');return
        self.buffer=QBuffer(self);self.buffer.setData(QByteArray(pcm(x).repeat(2).tobytes()));self.buffer.open(QIODevice.ReadOnly)
        self.sink=QAudioSink(device,fmt,self);self.startpos=a;self.endpos=b;self.frames=len(x)
        self.cursor=a;self.sink.start(self.buffer);self.timer.start(18);self.sync()
    def tick(self):
        from PySide6.QtMultimedia import QAudio
        s=self.sink
        if s is None:return
        frac=min(1,s.processedUSecs()*SR/(1000000*self.frames))
        self.cursor=self.startpos+round(frac*(self.endpos-self.startpos))
        if s.state()==QAudio.StoppedState:self.stop();self.note.setText('播放中断，请检查输出设备。');return
        if s.state()==QAudio.IdleState and self.buffer.atEnd():
            if self.loop.isChecked():
                s.stop();self.buffer.seek(0);s.start(self.buffer);self.cursor=self.startpos
            else:self.cursor=self.endpos;self.stop()
        if self.cursor>self.wave.left+self.wave.span() or self.cursor<self.wave.left:self.wave.move_view(self.cursor)
        self.sync()
    def stop(self):
        self.timer.stop()
        if self.sink is not None:
            self.sink.stop();self.sink.deleteLater();self.sink=None
            self.buffer.close();self.buffer.deleteLater();self.buffer=None
        self.sync()
    def hideEvent(self,ev):
        self.stop();super().hideEvent(ev)
    def shutdown(self):
        self.stop();self.poll.stop();self.pool.shutdown(wait=False,cancel_futures=True)
