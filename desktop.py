"""Native Qt workspace with optional on-demand local WebEngine."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from profiles import prepare
from discover import LABELS,scan
from studio import home
import secrets, json, os, sys, tomllib, math, time, subprocess, urllib.request, urllib.error, contextlib
try:
    from PySide6.QtCore import Qt,QRectF,QPointF,QTimer,QUrl
    from PySide6.QtGui import QIcon,QPixmap,QColor,QPainter,QPen,QFont,QLinearGradient,QDesktopServices
    from PySide6.QtWidgets import *
except ImportError:
    from PyQt5.QtCore import Qt,QRectF,QPointF,QTimer,QUrl
    from PyQt5.QtGui import QIcon,QPixmap,QColor,QPainter,QPen,QFont,QLinearGradient,QDesktopServices
    from PyQt5.QtWidgets import *
from enginekit import user_dir,read,write,binary,installed,SRC,external_env,WIN,lora_compatible
from devices import chat_plan
from library_ui import Library
from cards_ui import CardDialog,EngineScanDialog
from native import Inspector
from params import Load
ROOT=user_dir()
MACHINE=ROOT/'machine.json'
def _app_icon_path():
    roots=[]
    if getattr(sys,'frozen',False) and hasattr(sys,'_MEIPASS'):
        roots.append(Path(sys._MEIPASS))
    roots.append(Path(__file__).resolve().parent)
    roots.append(SRC)
    for base in roots:
        for rel in ('assets/icons/aihub.png','assets/icons/aihub-512.png','assets/icons/AIHub-1024.png'):
            p=base/rel
            if p.is_file():return p
    return None

def _app_icon():
    p=_app_icon_path()
    return QIcon(str(p)) if p is not None else QIcon()

def config():
    cfg=tomllib.loads((ROOT/'settings.toml').read_text('utf-8'))
    if MACHINE.exists():cfg.update(json.loads(MACHINE.read_text('utf-8')))
    prepare(cfg)
    return cfg

TOOLS=prepare(config())
STYLE="""
QSlider::groove:horizontal {height:4px;background:#303b4a;border-radius:2px}
QSlider::sub-page:horizontal {background:#75cab7;border-radius:2px}
QSlider::handle:horizontal {width:12px;margin:-4px 0;background:#94ead5;border-radius:6px}
QSlider:horizontal {min-height:17px}
QTreeWidget {border:1px solid #313f4a;outline:0;border-radius:8px}
QTreeWidget::item {padding:6px}
QTreeWidget::item:selected {background:#253e40;color:#abf3df}
QHeaderView::section {border:0;background:#232c37;padding:7px}
QWidget { background:#10151b; color:#e0e7ef; font-size:14px; font-family:'Noto Sans CJK SC','Microsoft Yahei',sans-serif; }
QFrame#side {background:#151b22;border-right:1px solid #27303a}
QWidget#side_holder {background:#151b22}
QFrame#sidebox {background:#19202a;border:1px solid #273240;border-radius:10px}
QFrame#box {background:#191f28;border:1px solid #2a333f;border-radius:14px}
QScrollArea#center_scroll,QWidget#center_host {border:none;background:#10151b}
QLabel {background:transparent;border:none}
QStackedWidget {background:transparent}
QLabel#large {font-size:25px;font-weight:bold;color:#f4f6fa}
QLabel#bold {font-weight:bold;font-size:16px}
QLabel#muted {color:#94a3b5;font-size:13px}
QLabel#tag {color:#8ae3cd;font-size:13px;font-weight:bold}
QPushButton,QComboBox,QLineEdit,QSpinBox,QDoubleSpinBox {background:#232c37;border:1px solid #354250;padding:7px 12px;border-radius:8px;min-height:21px}
QPushButton:hover {background:#303f4c;border-color:#658492}
QPushButton:pressed {background:#41505d}
QPushButton:disabled {color:#728090;background:#222932}
QPushButton#main {background:#87dfc7;color:#0c2922;font-weight:bold;border:none;padding:9px 24px}
QPushButton#main:hover {background:#abf3df}
QPushButton#main:disabled {background:#334941;color:#91a8a1}
QPlainTextEdit,QListWidget {padding:10px;background:#11171f;border:1px solid #323f4e;border-radius:9px;selection-background-color:#375854}
QListWidget::item {padding:5px}
QListWidget::item:selected {background:#2b4448}
QComboBox {background:#11171f}
QComboBox QAbstractItemView {selection-background-color:#315f59}
QCheckBox::indicator {width:16px;height:16px;border-radius:4px;border:1px solid #526478;background:#161d26}
QCheckBox::indicator:checked {background:#87dfc7;border-color:#87dfc7}
QToolTip{background:#23303a;color:#effafa;padding:6px}
QProgressBar {background:#28323f; border:0;border-radius:3px;max-height:6px}
QProgressBar::chunk {background:#80dfc6;border-radius:3px}
QTabWidget::pane {border:1px solid #2e3945;border-radius:10px}
QTabWidget#top_tabs::pane {border:none;border-top:1px solid #25303c;border-radius:0px;background:#10151b}
QTabWidget#top_tabs > QTabBar {background:#121820}
QTabWidget#top_tabs > QTabBar::tab {padding:8px 16px;margin-right:3px;border-top-left-radius:8px;border-top-right-radius:8px;background:#182029;color:#94a6ba;border:1px solid #232d38;border-bottom:none}
QTabWidget#top_tabs > QTabBar::tab:selected {background:#1f2b37;color:#8ae3cd;font-weight:bold;border-color:#2f4050}
QScrollArea {border:none;background:#151b22} QScrollBar:vertical {width:6px;background:#171e25} QScrollBar::handle:vertical {background:#47535e;border-radius:3px;min-height:30px}
QTabBar::tab {padding:8px 11px;color:#95a8ba}
QTabBar::tab:selected {color:#91edd4;background:#202e39}
"""
def label(text,kind=''):
    l=QLabel(text);l.setObjectName(kind);l.setTextFormat(Qt.PlainText);return l
def button(text,fn,style=''):
    b=QPushButton(text);b.setObjectName(style);b.clicked.connect(lambda _=False:fn());b.setCursor(Qt.PointingHandCursor);return b
def row(*args):
    r=QHBoxLayout();r.setSpacing(10)
    for a in args:
        if a is None:r.addStretch()
        elif isinstance(a,QLayout):r.addLayout(a)
        else:r.addWidget(a)
    return r
def panel(parent,stretch=0):
    f=QFrame();f.setObjectName('box')
    v=QVBoxLayout(f);v.setContentsMargins(19,15,19,16);v.setSpacing(10)
    parent.addWidget(f,stretch)
    return v
def open_local(p):
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))
def open_url(u):
    QDesktopServices.openUrl(QUrl(str(u)))
def fill(combo,names,placeholder,preferred=''):
    if combo.property('options')==repr((names,placeholder)):return
    old=combo.currentData() or preferred
    combo.clear();combo.addItem(placeholder,'')
    for x in names:combo.addItem(x,x)
    combo.setCurrentIndex(max(0,combo.findData(old)))
    combo.setProperty('options',repr((names,placeholder)))
def field(placeholder,height):
    f=QPlainTextEdit();f.setPlaceholderText(placeholder);f.setMinimumHeight(height)
    return f
def combo():
    f=QComboBox();f.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
    f.setMinimumContentsLength(8);f.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Fixed)
    return f

class Plug(QWidget):
    def __init__(self,kind,window):
        super().__init__();self.k=kind;self.win=window
        self.setFixedSize(263,84);self.setCursor(Qt.PointingHandCursor)
        self.setToolTip('左键切换工作区 · 右键可编辑名称/标记或移除卡片')
        self.live=False;self.posn=0.;self.drag=None;self.selected=False;self.status='未启用'
        self.timer=QTimer(self);self.timer.timeout.connect(self.tick)
    def tick(self):
        if self.drag is None:
            self.posn+=(int(self.live)-self.posn)*.24
            if abs(self.posn-int(self.live))<.008:
                self.posn=float(self.live)
                if not self.live:self.timer.stop()
        self.update()
    def state(self,on,txt):
        if self.live!=on:
            self.live=on;self.timer.start(33)
        self.status=txt;self.update()
    def contextMenuEvent(self,e):
        menu=QMenu(self)
        act_edit=menu.addAction('编辑名称与标记…')
        act_del=menu.addAction('从侧边栏移除此卡片')
        chosen=menu.exec(e.globalPos())
        if chosen==act_edit:self.win.edit_card(self.k)
        elif chosen==act_del:self.win.remove_card(self.k)
    def mouseReleaseEvent(self,e):
        if e.button()==Qt.LeftButton and self.rect().contains(e.position().toPoint()):self.win.select(self.k)
    def paintEvent(self,event):
        if self.k not in TOOLS:return
        p=QPainter(self);p.setRenderHint(QPainter.Antialiasing)
        title,sub,color=TOOLS[self.k];t=time.monotonic();x=round(30*self.posn)
        ink=QColor(color if self.live or self.selected else '#8c9aaa')
        p.setPen(Qt.NoPen)
        for y in (31,42,53):
            p.setBrush(QColor('#3a4959'));p.drawRect(0,y-2,x+9,4)
            if self.live:
                for a in range(4):
                    dot=QColor(color);dot.setAlpha(250-45*a)
                    p.setBrush(dot);p.drawEllipse(QPointF((t*37+y*5-a*4)%36,y),2,2)
        p.translate(x,0)
        bg=QLinearGradient(0,0,224,0)
        bg.setColorAt(0,QColor('#223039' if self.live or self.selected else '#202731'))
        bg.setColorAt(1,QColor('#24363c' if self.live else '#1b222b'))
        p.setPen(QPen(ink if self.live or self.selected else QColor('#2a343e'),1.1))
        p.setBrush(bg);p.drawRoundedRect(QRectF(-6,4,226,74),12,12)
        p.setPen(Qt.NoPen);p.setBrush(ink);p.drawRoundedRect(QRectF(10,20,3,42),1.5,1.5)
        p.setPen(QPen(ink,2));p.setBrush(Qt.NoBrush)
        proto=(self.win.cfg.get('_custom') or {}).get(self.k,{}).get('protocol','')
        if self.k=='chat' or proto=='openai':
            p.drawRoundedRect(QRectF(26,30,24,18),5,5);p.drawLine(32,48,32,53);p.drawLine(32,53,38,48)
            for a in (33,38,44):p.drawPoint(a,39)
        elif self.k in ('invoke','image','sd') or proto in ('a1111','custom_web'):
            p.drawRoundedRect(QRectF(26,29,24,23),5,5);p.drawEllipse(QPointF(42,36),2.3,2.3)
            p.drawLine(27,48,35,40);p.drawLine(35,40,47,51)
        else:
            for i,h in enumerate([4,9,14,7,10,4] if self.k=='base' else [9,4,8,12,8,3]):
                p.drawLine(26+5*i,41-h,26+5*i,41+h)
        def write(a,b,text,size,strong,pen):
            font=QFont(self.font());font.setPixelSize(size);font.setBold(strong);p.setFont(font);p.setPen(pen);p.drawText(a,b,text)
        write(62,34,self.fontMetrics().elidedText(title,Qt.ElideRight,125),15,True,QColor('#f1f5fa' if self.live or self.selected else '#a7b1c0'))
        write(62,56,self.fontMetrics().elidedText(sub,Qt.ElideRight,135),12,False,ink)
        p.setPen(QPen(ink,1.6))
        if self.live:
            p.setBrush(ink);p.drawEllipse(QPointF(202,31),3,3)
        elif self.selected:
            p.drawLine(199,33,204,38);p.drawLine(204,38,199,43)
        if self.live:
            for i in range(16):
                xx=(t*54+i*13)%196+10
                q=QColor(color);q.setAlpha(80+i*10)
                p.setBrush(q);p.setPen(Qt.NoPen);p.drawEllipse(QPointF(xx,71+math.sin(xx/15+t)*1.2),1.4,1.4)
        p.end()

class Settings(QDialog):
    def __init__(self,parent):
        super().__init__(parent);self.setWindowTitle('工具与资源设置');self.resize(800,600)
        self.c=config();self.inputs={};v=QVBoxLayout(self);v.setSpacing(14)
        tabs=QTabWidget();self.tabs=tabs;v.addWidget(tabs)
        def group(text):
            w=QWidget();tabs.addTab(w,text);form=QFormLayout(w);form.setSpacing(13);form.setContentsMargins(19,22,19,22)
            return form
        def path(form,k,title,isdir=False):
            value=QLineEdit(str(self.c[k]));self.inputs[k]=value
            def browse():
                start=str(Path.home()/'AI')
                f=QFileDialog.getExistingDirectory(self,title,start) if isdir else QFileDialog.getOpenFileName(self,title,start)[0]
                if f:value.setText(f)
            form.addRow(title,row(value,button('选择',browse)))
        def num(form,k,title,minimum=0,maximum=131072):
            f=QSpinBox();f.setRange(minimum,maximum);f.setValue(self.c[k]);form.addRow(title,f);self.inputs[k]=f
        def check(form,k,title):
            f=QCheckBox(title);f.setChecked(self.c[k]);form.addRow(f);self.inputs[k]=f
        def tip(form,txt):
            l=label(txt,'muted');l.setWordWrap(True);form.addRow(l)
        a=group('资源调度')
        check(a,'exclusive','互斥启用 · 切换时停用其他工具，外部服务只断开连接')
        check(a,'require_gpu_stats','无法读取显存时阻止启用和提交')
        for k,name in [('margin','显存安全余量'),('ram_min','可用内存下限'),('v_chat','KoboldCpp 预算（0 自动）'),('v_image','ComfyUI 预算'),('v_invoke','InvokeAI 预算'),('v_base','参考配音预算'),('v_design','声线设计预算'),('v_dubbing','角色配音预算')]:
            num(a,k,name+'  MiB')
        tip(a,'预算用于启动前检查。自动预算按 GGUF 文件大小加上上下文和运行余量粗估。关闭互斥后仍按队列逐个执行任务。')
        a=group('KoboldCpp')
        path(a,'kobold','程序路径');path(a,'llms','语言模型目录',True)
        num(a,'kport','本机端口',1024,65535);num(a,'ctx','上下文长度',1024,262144)
        tip(a,'这里可设置备用引擎。默认 llama.cpp 及手动指定的路径由引擎库管理。')
        a=group('ComfyUI')
        num(a,'comfy_port','本机端口',1024,65535);path(a,'workflows','API 工作流目录',True)
        check(a,'low_ram_comfy','16GB 内存优化 · 自动附加 --cache-none --fast-disk（保留 GPU 满载、NVMe 动态流式卸载）')
        tip(a,'优先连接已运行的 ComfyUI。可选填以下两项自行启动。支持标准 ComfyUI API 图像工作流 JSON，自动识别正负提示词与参考图。')
        path(a,'comfy_python','ComfyUI 的 Python');path(a,'comfy_main','ComfyUI 的 main.py')
        a=group('InvokeAI')
        num(a,'invoke_port','本机端口',1024,65535)
        tip(a,'优先连接已运行的 InvokeAI 服务。若希望 AIHub 自行启动，请指定已有环境中的程序和含 invokeai.yaml 的数据根目录。')
        path(a,'invoke_exe','invokeai-web 程序')
        path(a,'invoke_root','含 invokeai.yaml 的目录',True)
        tip(a,'支持本机免登录的 InvokeAI 服务。使用其模型库中的 SDXL 或 SD 1.5 底模和同系列 LoRA，无需复制权重或导出工作流。')
        a=group('语音')
        path(a,'audio_cli','audiocpp_cli');path(a,'design','VoiceDesign GGUF')
        check(a,'enable_ref','显示 Base 参考配音并允许读取指定 WAV 目录（默认关闭）')
        path(a,'base','Base GGUF')
        path(a,'models','自动识别目录',True);path(a,'voices','参考音频目录',True)
        path(a,'gsv_dir','GPT-SoVITS 引擎目录',True);path(a,'voice_studio_dir','VoiceStudio 配音界面目录',True)
        path(a,'audio_out','配音输出目录（可选）',True)
        num(a,'gsv_port','GPT-SoVITS API 端口',1024,65535);num(a,'studio_port','VoiceStudio 界面端口',1024,65535)
        tip(a,'填写 GPT-SoVITS / VoiceStudio 目录并重启后，左侧将显示“角色配音”入口并纳入统一显存互斥调度；留空则隐藏，不影响其他用户。')
        for key in ('base','voices'):
            self.inputs[key].setEnabled(self.c['enable_ref'])
            self.inputs['enable_ref'].toggled.connect(self.inputs[key].setEnabled)
        a=group('扩展工具')
        tip(a,'添加已经运行的本地对话服务。需提供 /v1/models 和 /v1/chat/completions 免登录接口。仅访问 127.0.0.1。')
        self.entries=QListWidget();self.entries.setMinimumHeight(120);a.addRow(self.entries)
        self.extra=list(self.c['extra'])
        self.relist()
        a.addRow(row(button('＋ 添加工具',lambda:self.edit_service(True)),button('编辑',lambda:self.edit_service(False)),button('移除入口',self.remove_service),None))
        tip(a,'移除仅删除 AIHub 里的入口。服务、配置文件和模型保持原样。其他接口类型需要新增适配器。')
        a=group('桌面')
        check(a,'economy','性能优先 · 生成期间降低粒子帧率与状态采样频率')
        check(a,'tray','显示系统托盘图标并提供收起按钮（需要桌面支持）')
        tip(a,'最小化或收起时暂停粒子动画，已提交的任务继续运行。点击窗口关闭键仍为退出。')
        self.ai_root=self.c.get('ai_root',str(Path.home()/'AI'))
        v.addLayout(row(button('查找本机程序',self.discover),label('保存后重启 AIHub 生效。','muted'),None,button('取消',self.reject),button('保存',self.save,'main')))
    def discover(self):
        start=Path(self.ai_root)
        folder=QFileDialog.getExistingDirectory(self,'选择 AI 软件根目录（可逐个文件夹补充）',str(start if start.is_dir() else Path.home()))
        if not folder:return
        self.ai_root=folder
        d=QDialog(self);d.setWindowTitle('发现本机工具');d.resize(775,520)
        v=QVBoxLayout(d);v.addWidget(label('选择要填入设置的候选项。请核对程序来源和路径。','bold'))
        note=label('正在识别安装目录…','muted');note.setWordWrap(True);v.addWidget(note)
        table=QTreeWidget();table.setColumnCount(2);table.setHeaderLabels(['设置项','本机路径']);table.setColumnWidth(0,212)
        table.header().setStretchLastSection(False);table.header().setSectionResizeMode(1,QHeaderView.ResizeToContents)
        v.addWidget(table)
        apply=button('填入选中项',d.accept,'main');apply.setEnabled(False)
        v.addLayout(row(label('仅填入设置，未执行任何程序。','muted'),None,button('取消',d.reject),apply))
        pool=ThreadPoolExecutor(max_workers=1);future=pool.submit(scan,folder)
        timer=QTimer(d);rows=[]
        def loaded():
            if not future.done():return
            timer.stop()
            try:found,notes=future.result()
            except Exception as e:note.setText(str(e));return
            note.setText('  /  '.join(notes) or '未找到已知项目，可改选其他目录，或直接手动设置。')
            for key,paths in found.items():
                if key not in self.inputs:continue
                old=self.inputs[key].text()
                for path in paths:
                    item=QTreeWidgetItem([LABELS[key],path]);item.setToolTip(1,path)
                    item.setCheckState(0,Qt.Checked if len(paths)==1 and (not old or old in ('audiocpp_cli','~/AI/koboldcpp','~/AI/Models/LLM','workflows')) else Qt.Unchecked)
                    table.addTopLevelItem(item);rows.append((key,item))
            apply.setEnabled(bool(rows))
        timer.timeout.connect(loaded);timer.start(100)
        try:
            if d.exec():
                updates={}
                for key,item in rows:
                    if item.checkState(0)==Qt.Checked:
                        if key in updates:
                            QMessageBox.warning(self,'重复选择','同一设置只能选一个路径，本次未填入。');return
                        updates[key]=item.text(1)
                for key,path in updates.items():self.inputs[key].setText(path)
        finally:
            timer.stop();pool.shutdown(wait=False,cancel_futures=True)
    def relist(self):
        self.entries.clear()
        for item in self.extra:
            self.entries.addItem(f"{item['name']}      127.0.0.1:{item['port']}      {item['budget']} MiB")
    def remove_service(self):
        index=self.entries.currentRow()
        if index>=0:
            self.extra.pop(index);self.relist()
    def edit_service(self,add):
        i=self.entries.currentRow()
        if not add and i<0:return
        d=QDialog(self);d.setWindowTitle('本机对话服务');d.setMinimumWidth(450)
        f=QFormLayout(d);f.setSpacing(14)
        old=dict(id='ext_'+secrets.token_hex(4),protocol='openai',name='Ollama',port=11434,budget=4096) if add else self.extra[i]
        preset=QComboBox();preset.addItems(['自定义','Ollama','LM Studio','llama-server'])
        name=QLineEdit(old['name']);name.setMaxLength(28)
        port=QSpinBox();port.setRange(1024,65535);port.setValue(old['port'])
        budget=QSpinBox();budget.setRange(0,131072);budget.setValue(old['budget'])
        def select(n):
            if n:name.setText(preset.itemText(n));port.setValue([0,11434,1234,8080][n])
        preset.currentIndexChanged.connect(select)
        f.addRow('端口预设',preset);f.addRow('显示名称',name);f.addRow('本机端口',port);f.addRow('额外显存预算 MiB',budget)
        f.addRow(label('请核对实际端口。模型已常驻时可适当调低额外预算。','muted'))
        f.addRow(row(None,button('取消',d.reject),button('确定',d.accept,'main')))
        if d.exec():
            item=dict(old,name=name.text().strip(),port=port.value(),budget=budget.value())
            if add:self.extra.append(item)
            else:self.extra[i]=item
            self.relist()
    def save(self):
        data=read(MACHINE)
        for k,f in self.inputs.items():
            data[k]=f.isChecked() if isinstance(f,QCheckBox) else f.value() if isinstance(f,QSpinBox) else f.text().strip()
        if len({data['kport'],data['comfy_port'],8766})<3:
            QMessageBox.warning(self,'端口冲突','端口不可重复，也不可使用 8766。');return
        if not data['llms'] or not data['voices'] or not data['workflows'] or not data['models']:
            QMessageBox.warning(self,'路径为空','目录不能为空。');return
        data['extra']=self.extra
        data['ai_root']=self.ai_root
        try:prepare(dict(self.c,**data))
        except ValueError as e:
            QMessageBox.warning(self,'配置有误',str(e));return
        tmp=MACHINE.with_suffix('.tmp')
        tmp.write_text(json.dumps(data,ensure_ascii=False,indent=2),'utf-8')
        tmp.replace(MACHINE);self.accept()

def api(route,data=None):
    key=(ROOT/'.session').read_text().strip()
    req=urllib.request.Request('http://127.0.0.1:8766/api/'+route,
        data=json.dumps(data).encode() if data is not None else None,
        headers={'x-hub':key,'Content-Type':'application/json'})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req,timeout=800 if route=='toggle' else 12) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try: detail=json.load(e)['detail']
        except Exception:detail=str(e)
        raise ValueError(detail if isinstance(detail,str) else '输入无效，请检查文本长度和路径。')

class Main(QWidget):
    def __init__(self,preview=False):
        super().__init__();self.setWindowTitle('AIHub  ·  本地工作站')
        self.resize(1440,925);self.setMinimumSize(935,665)
        self.web=None;self.web_port=None;self.web_name='';self.web_profile=None
        self.prefs=ROOT/'.panel.json'
        try:self.localpanels=json.loads(self.prefs.read_text('utf-8'))
        except (ValueError,OSError):self.localpanels={}
        if not isinstance(self.localpanels,dict):self.localpanels={}
        self.state={};self.kind='';self.busy=False;self.tasks=[];self.preview=preview
        self.cfg=config();self.executor=ThreadPoolExecutor(max_workers=4)
        self.lastjobs=None;self.backend=None;self.tray=None;self.provider_lists={};self.quiet=False
        self.a1111_ctrls={};self.tts_voices={}
        self.web_windows={};self.pro_tabs={};self.image_meta={'bases':[],'loras':[]}
        outer=QHBoxLayout(self);outer.setContentsMargins(0,0,0,0);outer.setSpacing(0)

        # ── Permanent Left Sidebar (visible across ALL top tabs, including GPU VRAM & RAM monitors) ──
        sidebar=QFrame();sidebar.setObjectName('side');sidebar.setFixedWidth(274)
        outer.addWidget(sidebar);s=QVBoxLayout(sidebar);s.setContentsMargins(0,20,0,16);s.setSpacing(10)

        # Right pane: Dolphin-style layered top tabs ([工作台] | [对话 · 专业工作台 ×] ...)
        self.top_tabs=QTabWidget();self.top_tabs.setObjectName('top_tabs')
        self.top_tabs.setTabsClosable(True);self.top_tabs.setDocumentMode(True)
        self.top_tabs.tabCloseRequested.connect(self._close_pro_tab)
        self.top_tabs.currentChanged.connect(lambda idx:self.controls() if idx==0 else None)
        outer.addWidget(self.top_tabs,1)
        self.modes=QStackedWidget()
        self.top_tabs.addTab(self.modes,'  工作台  ')
        self.top_tabs.tabBar().setTabButton(0,QTabBar.RightSide,None)
        self.top_tabs.tabBar().setTabButton(0,QTabBar.LeftSide,None)
        self.quick=QWidget();self.modes.addWidget(self.quick)
        layout=QVBoxLayout(self.quick);layout.setSpacing(0);layout.setContentsMargins(0,0,0,0)

        # Header: AIHub + v1.0 inline on the right (no second subtitle line)
        hdr=QHBoxLayout();hdr.setContentsMargins(20,0,20,2);hdr.setSpacing(8)
        logo=label('AIHub','large');logo.setStyleSheet('color:#8ae3cd;font-size:28px;font-weight:700')
        ver=label('1.0','muted');ver.setStyleSheet('color:#8b9bb0;font-size:13px;font-weight:600;padding-top:9px')
        hdr.addWidget(logo);hdr.addWidget(ver);hdr.addStretch()
        s.addLayout(hdr)

        # Top scanner buttons: 扫描模型 | 扫描引擎
        scanbar=row(button('扫描模型',lambda:self.models_dialog(0)),button('扫描引擎',self.scan_engines))
        scanbar.setContentsMargins(18,0,18,2);s.addLayout(scanbar)

        # Dynamic engine card rack
        self.plugs={}
        scroll=QScrollArea();scroll.setWidgetResizable(True);scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        holder=QWidget();holder.setObjectName('side_holder')
        rack=QVBoxLayout(holder);rack.setContentsMargins(0,2,0,4);rack.setSpacing(5)
        for k in TOOLS:
            self.plugs[k]=Plug(k,self);rack.addWidget(self.plugs[k])
        if not TOOLS:
            empty_hint=label('暂无引擎卡片\n点击上方“扫描引擎”或下方添加','muted')
            empty_hint.setAlignment(Qt.AlignCenter);empty_hint.setWordWrap(True)
            empty_hint.setStyleSheet('color:#6f8094;font-size:12px;padding:24px 16px')
            rack.addWidget(empty_hint)
        rack.addStretch();scroll.setWidget(holder);s.addWidget(scroll,1)

        add_wrap=QHBoxLayout();add_wrap.setContentsMargins(18,0,18,2)
        add_btn=button('＋ 添加引擎',self.add_card);add_wrap.addWidget(add_btn)
        s.addLayout(add_wrap)

        # Bottom resource monitors (显存占用 + 系统内存) moved into left sidebar bottom
        self.meters=[]
        meters_wrap=QVBoxLayout();meters_wrap.setContentsMargins(18,2,18,2);meters_wrap.setSpacing(7)
        for name in ['显存占用','系统内存']:
            box=QFrame();box.setObjectName('sidebox')
            mv=QVBoxLayout(box);mv.setContentsMargins(11,8,11,8);mv.setSpacing(4)
            value=label('等待检测','bold');value.setStyleSheet('font-size:12px;font-weight:bold;color:#e0e7ef')
            bar=QProgressBar();bar.setTextVisible(False);bar.setRange(0,100);bar.setValue(0)
            info=label('—','muted');info.setStyleSheet('font-size:11px;color:#8b9bb0')
            lbl=label(name,'muted');lbl.setStyleSheet('font-size:12px;color:#94a3b5')
            mv.addLayout(row(lbl,None,value));mv.addWidget(bar);mv.addWidget(info)
            meters_wrap.addWidget(box)
            self.meters.append((value,bar,info))
        s.addLayout(meters_wrap)

        # Single bottom button: 设置
        set_wrap=QHBoxLayout();set_wrap.setContentsMargins(18,4,18,0)
        set_wrap.addWidget(button('设置',self.settings))
        s.addLayout(set_wrap)

        # ── Center Workspace (Scrollable: Main Card -> Inline Inspector -> VoiceTrack/Queue) ──
        self.center_scroll=QScrollArea();self.center_scroll.setObjectName('center_scroll')
        self.center_scroll.setWidgetResizable(True);self.center_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        center_host=QWidget();center_host.setObjectName('center_host')
        v=QVBoxLayout(center_host);v.setContentsMargins(18,16,18,18);v.setSpacing(12)
        self.center_scroll.setWidget(center_host)
        layout.addWidget(self.center_scroll,1)

        self.drafts={};self.pending_chat={};self.dialogue=[];self.ffchecked=False
        self.engines={};self.devices={};self.setups={};self.stage={}
        self.editing=set();self.prof=False;self.booted=False;self.started_chat=''
        self.previous=read(ROOT/'last.json')

        # Empty-state welcome card when sidebar has 0 cards
        self.empty_box=QFrame();self.empty_box.setObjectName('box')
        ev=QVBoxLayout(self.empty_box);ev.setContentsMargins(32,36,32,36);ev.setSpacing(14)
        ev.addWidget(label('工作区为空 · 还没有添加 AI 引擎','large'))
        etip=label('左侧栏默认保持清爽空白。点击“一键扫描引擎”自动发现本机已安装的 ComfyUI、InvokeAI、KoboldCpp、GPT-SoVITS 等软件并生成卡片；或手动添加 Ollama、SD WebUI Forge、OpenAI TTS 及任意本地 WebUI。','muted')
        etip.setWordWrap(True);ev.addWidget(etip)
        ev.addLayout(row(button('一键扫描本机引擎',self.scan_engines,'main'),button('＋ 手动添加引擎 / WebUI',self.add_card),None))
        ev.addStretch()
        v.addWidget(self.empty_box)

        # Main workspace card (Position A title bar)
        self.main_box=QFrame();self.main_box.setObjectName('box')
        self.main_box.setMinimumHeight(450)
        main=QVBoxLayout(self.main_box);main.setContentsMargins(19,15,19,16);main.setSpacing(10)
        v.addWidget(self.main_box)

        self.title=label('','large');self.tag=label('','tag')
        self.orig_btn=button('原生界面',self.open_current_native)
        self.more=button('专业模式',self.advanced)
        self.modify=button('启动设置',self.edit_launch)
        self.refresh_btn=button('刷新',self.refresh_catalog)
        self.switch=button('启用',self.press,'main')
        main.addLayout(row(self.title,self.tag,None,self.orig_btn,self.more,self.modify,self.refresh_btn,self.switch))
        self.check=label('','muted');self.check.setWordWrap(True);main.addWidget(self.check)
        self.stack=QStackedWidget();main.addWidget(self.stack,1);self.pages={}
        for k in TOOLS:
            proto=self._proto(k)
            page=QWidget();page.setStyleSheet('QWidget#page {background:transparent}');page.setObjectName('page')
            form=QVBoxLayout(page);form.setContentsMargins(0,2,0,0);form.setSpacing(9)
            stages=QStackedWidget();self.stage[k]=stages;self.stack.addWidget(stages)
            setup=QWidget();v0=QVBoxLayout(setup);v0.setContentsMargins(0,6,0,3);v0.setSpacing(10)
            self.setups[k]=setup;stages.addWidget(setup);stages.addWidget(page)
            asset=combo();detail=None
            if k in ('chat','design','sd'):
                pick_btn=button('选择文件',lambda:self.models_dialog(add=True));pick_btn.setFixedWidth(96)
                modelbar=row(asset,pick_btn)
                v0.addWidget(label('模型文件','muted'));v0.addLayout(modelbar)
                fill(asset,[],'添加或扫描本地模型')
                asset.currentIndexChanged.connect(self.chat_changed)
            engine=combo();self.engines[k]=engine
            backend=combo();self.devices[k]=backend
            if k=='chat':
                engine.addItem('llama.cpp','llama');engine.addItem('KoboldCpp','kobold')
                engine.setCurrentIndex(1 if self.previous.get('engine')=='kobold' or (not self.previous.get('engine') and binary(ROOT,self.cfg,'kobold') and not binary(ROOT,self.cfg,'llama')) else 0)
            else:
                engine.addItem({'design':'audio.cpp','base':'audio.cpp','sd':'stable-diffusion.cpp','image':'ComfyUI','invoke':'InvokeAI','dubbing':'GPT-SoVITS / VoiceStudio'}.get(k,TOOLS[k][0]),{'design':'audio','base':'audio'}.get(k,k))
                engine.setEnabled(False)
            if k in ('chat','design','base','sd'):
                for name,code in [('CUDA  ·  NVIDIA','cuda'),('Vulkan  ·  GPU','vulkan'),('CPU  ·  纯内存','cpu')]:backend.addItem(name,code)
                grid=QGridLayout();grid.setContentsMargins(0,0,0,0);grid.setHorizontalSpacing(10);grid.setVerticalSpacing(6)
                grid.setColumnStretch(0,1);grid.setColumnStretch(1,1);grid.setColumnStretch(2,0)
                grid.addWidget(label('推理引擎','muted'),0,0)
                grid.addWidget(label('计算后端','muted'),0,1)
                mgr_btn=button('管理引擎',lambda:self.models_dialog(1));mgr_btn.setFixedWidth(96)
                grid.addWidget(engine,1,0);grid.addWidget(backend,1,1);grid.addWidget(mgr_btn,1,2)
                if k=='chat':
                    self.ctx_box=combo()
                    for c_val,c_lbl in [(4096,'4K  (4096 · 省显存)'),(8192,'8K  (8192 · 推荐)'),(16384,'16K  (16384 · 长文)'),(32768,'32K  (32768 · 超长文)'),(65536,'64K  (65536 · 建议开启 KV 量化)'),(131072,'128K  (128K · 需大内存/KV量化)')]:
                        self.ctx_box.addItem(c_lbl,c_val)
                    self.ctx_box.setCurrentIndex(max(0,self.ctx_box.findData(self.cfg.get('ctx',4096))))
                    self.ctx_box.currentIndexChanged.connect(self.ctx_quick_changed)
                    grid.addWidget(label('上下文长度（下方专业参数可微调与开启 KV 量化）','muted'),2,0,1,2)
                    grid.addWidget(self.ctx_box,3,0,1,2)
                v0.addLayout(grid)
                backend.setCurrentIndex(max(0,backend.findData(self.previous.get(k+'_backend',self.cfg['backend']))))
                engine.currentIndexChanged.connect(self.engine_changed);backend.currentIndexChanged.connect(self.chat_changed)
                guide={'chat':'显存不足时自动将部分层卸载到内存混合运行；也可直接切到“CPU · 纯内存”或展开下方专业参数微调层数与 KV 量化。','sd':'选择完整的 SD 1.5 或 SDXL 底模。计算后端取决于所选程序版本。','design':'文字设计声线，生成时按需加载。请先进入工作区，再输入台词。','base':'参考配音需要已配置的 Base 模型。'}[k]
            else:
                v0.addWidget(label('本地服务','muted'))
                cfg_btn=button('编辑卡片',lambda ck=k:self.edit_card(ck)) if k.startswith('ext_') else button('配置连接',self.settings)
                cfg_btn.setFixedWidth(96)
                v0.addLayout(row(engine,cfg_btn))
                guide='连接后读取原软件提供的模型列表。未配置自启命令时，请先启动对应服务。' if proto!='custom_web' else '已纳入 AIHub 显存互斥调度。配置启动命令后可一键启停，并通过“原版界面”内嵌使用。'
            tips=label(guide,'muted');tips.setWordWrap(True);v0.addWidget(tips);v0.addStretch()
            if k=='chat':
                self.transcript=QPlainTextEdit();self.transcript.setReadOnly(True)
                self.transcript.setMinimumHeight(88);self.transcript.setPlaceholderText('模型已就绪。回答会显示在这里。')
                self.system=QLineEdit();self.system.setPlaceholderText('系统提示词（可选）')
                form.addLayout(row(self.system,button('清空对话',self.clear_chat)))
                form.addWidget(self.transcript,2)
                tip='输入消息（支持长文粘贴与多轮历史，上限随上下文容量扩展）…'
            elif k=='sd':
                detail=QLineEdit();detail.setPlaceholderText('负面提示词（可选）');form.addWidget(detail)
                self.sdsummary=label('','muted');form.addWidget(self.sdsummary)
                tip='输入画面描述，展开下方专业参数可设置尺寸、步数和采样器…'
            elif k=='invoke':
                self.ivlor=combo();self.ivstr=QDoubleSpinBox();self.ivstr.setRange(-2,2);self.ivstr.setSingleStep(.05);self.ivstr.setValue(.8)
                self.ivlor.addItem('不使用 LoRA','')
                asset.addItem('连接后从 InvokeAI 读取模型','')
                form.addLayout(row(label('底模','muted'),asset,label('LoRA','muted'),self.ivlor,self.ivstr))
                self.resolution=QComboBox();self.resolution.addItems(['1024 × 1024','832 × 1216','1216 × 832','768 × 768','512 × 512','512 × 768','768 × 512'])
                self.steps=QSpinBox();self.steps.setRange(1,100);self.steps.setValue(25)
                self.scale=QDoubleSpinBox();self.scale.setRange(.1,30);self.scale.setSingleStep(.5);self.scale.setValue(6)
                self.seed=QSpinBox();self.seed.setRange(-1,2147483647);self.seed.setSpecialValueText('随机');self.seed.setValue(-1)
                form.addLayout(row(self.resolution,label('步数','muted'),self.steps,label('CFG','muted'),self.scale,label('种子','muted'),self.seed))
                detail=QLineEdit();detail.setPlaceholderText('负面提示词（可选）');form.addWidget(detail)
                asset.currentIndexChanged.connect(self.iv_changed)
                tip='描述要绘制的画面，直接交给 InvokeAI 生成…'
            elif proto=='a1111':
                alor=combo();alor.addItem('不使用 LoRA','')
                astr=QDoubleSpinBox();astr.setRange(-2,2);astr.setSingleStep(.05);astr.setValue(.8)
                asset.addItem('连接后从 A1111 / Forge 读取底模','')
                form.addLayout(row(label('底模','muted'),asset,label('LoRA','muted'),alor,astr))
                ares=QComboBox();ares.addItems(['1024 × 1024','832 × 1216','1216 × 832','768 × 768','512 × 512','512 × 768','768 × 512'])
                asteps=QSpinBox();asteps.setRange(1,100);asteps.setValue(24)
                acfg=QDoubleSpinBox();acfg.setRange(.1,30);acfg.setSingleStep(.5);acfg.setValue(6.5)
                aseed=QSpinBox();aseed.setRange(-1,2147483647);aseed.setSpecialValueText('随机');aseed.setValue(-1)
                form.addLayout(row(ares,label('步数','muted'),asteps,label('CFG','muted'),acfg,label('种子','muted'),aseed))
                detail=QLineEdit();detail.setPlaceholderText('负面提示词（可选）');form.addWidget(detail)
                self.a1111_ctrls[k]=(alor,astr,ares,asteps,acfg,aseed)
                tip='输入正向提示词，通过 /sdapi/v1/txt2img 调用 A1111 / Forge / SD.Next 生图…'
            elif proto=='openai_tts':
                asset.addItem('默认模型（或连接后读取）','')
                vcombo=combo();vcombo.setEditable(True);vcombo.addItem('alloy','alloy')
                vcombo.lineEdit().setPlaceholderText('声线名称（如 af_heart / alloy，或从服务读取）')
                self.tts_voices[k]=vcombo
                form.addLayout(row(label('模型','muted'),asset,label('声线','muted'),vcombo))
                detail=vcombo
                tip='输入要合成配音的台词（通过 /v1/audio/speech 生成音频并自动载入音轨）…'
            elif proto=='custom_web':
                cmeta=(self.cfg.get('_custom') or {}).get(k,{})
                cport=int(cmeta.get('port',7860))
                wtip=label(f'本地 WebUI 托管服务（127.0.0.1:{cport}）。由 AIHub 统一纳入显存互斥调度，支持内嵌原版界面或外部浏览器打开。','muted')
                wtip.setWordWrap(True);form.addWidget(wtip)
                form.addLayout(row(
                    button('在 AIHub 内置打开界面',lambda p=cport:self.open_panel_for(p),'main'),
                    button('在浏览器打开',lambda p=cport:open_url(f'http://127.0.0.1:{p}')),
                    None,
                ))
                form.addStretch()
                text=field('',40);text.hide()
                self.pages[k]=(asset,detail,text)
                continue
            elif k.startswith('ext_'):
                asset.addItem('等待本地服务模型列表','')
                form.addLayout(row(label('模型','muted'),asset))
                tip='输入本次提问，服务将按所选模型 ID 处理请求。'
            elif k=='image':
                self.wf_badge=label('选择内置预设或导入 ComfyUI WebUI 导出的 API 预设（直接写提示词即可生图）','muted')
                self.wf_badge.setWordWrap(True)
                form.addLayout(row(label('预设','muted'),asset,button('导入 WebUI 预设',self.import_wf_preset)))
                form.addWidget(self.wf_badge)
                self.wf_override_box=QWidget()
                self.ckpt=combo();self.lora=combo()
                self.strength=QDoubleSpinBox();self.strength.setRange(-2,2);self.strength.setSingleStep(.05);self.strength.setValue(.8)
                fill(self.ckpt,[],'沿用预设底模');fill(self.lora,[],'不额外挂载（仅用预设自带）')
                ov_lay=row(label('底模(可选)','muted'),self.ckpt,label('附加 LoRA','muted'),self.lora,self.strength)
                ov_lay.setContentsMargins(0,0,0,0)
                self.wf_override_box.setLayout(ov_lay);form.addWidget(self.wf_override_box)
                self.wf_trig_box=QWidget()
                self.wf_trig_lbl=label('','muted');self.wf_trig_lbl.setWordWrap(True)
                trig_lay=row(self.wf_trig_lbl,None,button('+ 插入触发词',self.insert_wf_lora_triggers))
                trig_lay.setContentsMargins(0,0,0,0)
                self.wf_trig_box.setLayout(trig_lay);self.wf_trig_box.hide();form.addWidget(self.wf_trig_box)
                self.wf_img_box=QWidget();img_lay=row(label('参考图','muted'));self.wf_img=QLineEdit()
                self.wf_img.setPlaceholderText('图生图预设：选择本地 PNG/JPG/WEBP 参考图')
                self.wf_img.setReadOnly(True)
                img_lay.setContentsMargins(0,0,0,0)
                img_lay.addWidget(self.wf_img,1);img_lay.addWidget(button('选择图片',self.pick_wf_image));img_lay.addWidget(button('清除',self.wf_img.clear))
                self.wf_img_box.setLayout(img_lay);self.wf_img_box.hide();form.addWidget(self.wf_img_box)
                detail=QLineEdit();detail.setPlaceholderText('负面提示词（可选，留空沿用预设内置设置）')
                self.wf_neg=detail;form.addWidget(detail)
                asset.currentIndexChanged.connect(self.wf_changed)
                self.ckpt.currentIndexChanged.connect(self._refresh_wf_loras)
                self.lora.currentIndexChanged.connect(self._wf_lora_changed)
                tip='直接输入画面提示词（其他模型、内置 LoRA、2K/4K 精修均由上方预设自动处理）…'
            elif k=='dubbing':
                dub_tip=label('GPT-SoVITS 推理引擎与 VoiceStudio 中文配音界面已由 AIHub 统一托管（关闭或切换其他 GPU 工具时自动释放显存）。','muted')
                dub_tip.setWordWrap(True);form.addWidget(dub_tip)
                studio_port=int(self.cfg.get('studio_port',9888))
                audio_out=Path(self.cfg['audio_out']).expanduser() if self.cfg.get('audio_out') else (Path.home()/'AI/Outputs/Audio')
                form.addLayout(row(
                    button('在 AIHub 内置打开配音界面',lambda p=studio_port:self.open_panel_for(p),'main'),
                    button('在浏览器打开',lambda p=studio_port:open_url(f'http://127.0.0.1:{p}')),
                    button('打开配音输出目录',lambda d=audio_out:open_local(d if d.exists() else ROOT/'output')),
                    None,
                ))
                form.addStretch()
                text=field('',40);text.hide()
                self.pages[k]=(asset,detail,text)
                continue
            else:
                if k=='base':form.addLayout(row(label('参考音频','muted'),asset))
                detail=field('参考音频逐字稿，留空时仅提取音色。' if k=='base' else '描述声音特征、情绪和语速…',52)
                detail.setMaximumHeight(80);form.addWidget(detail)
                tip='输入需要配音的台词…'
            text=field(tip,76);form.addWidget(text,1)
            self.pages[k]=(asset,detail,text)
        self.message=label('正在初始化…','muted');self.message.setWordWrap(True)
        self.batch_lbl=label('张数','muted')
        self.batch_count=QSpinBox();self.batch_count.setRange(1,20);self.batch_count.setValue(1);self.batch_count.setSuffix(' 张')
        self.batch_count.setFixedWidth(82)
        self.batch_count.setToolTip('连续逐张排队生成（自动换随机种子，不增加显存峰值，可随时在队列取消剩余任务）')
        self.batch_lbl.hide();self.batch_count.hide()
        self.submitbutton=button('加入队列',self.submit,'main')
        main.addLayout(row(self.message,None,self.batch_lbl,self.batch_count,self.submitbutton))

        # Inline Professional Inspector directly BELOW main workspace card (scroll wheel down to see!)
        self.inspect=Inspector(ROOT/'presets.json')
        self.inspect.hide()
        self.inspect.info['chat']={'ctx':self.cfg['ctx']}
        v.addWidget(self.inspect)

        # Preset details card right ABOVE Task Queue (visible on ComfyUI page to show models/LoRAs/compatible download guide)
        self.wf_info_box=QFrame();self.wf_info_box.setObjectName('box')
        wfv=QVBoxLayout(self.wf_info_box);wfv.setContentsMargins(18,12,18,12);wfv.setSpacing(6)
        self.wf_info_title=label('当前预设配置 · 模型与可用 LoRA 指南','bold')
        self.wf_info_arch=label('','tag')
        wfv.addLayout(row(self.wf_info_title,None,self.wf_info_arch))
        self.wf_info_body=label('选择预设后将自动展示所用底模、内置 LoRA、配套权重及可下载 LoRA 架构要求。','muted')
        self.wf_info_body.setWordWrap(True)
        self.wf_info_body.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.wf_info_body.setStyleSheet('color:#c7d4e2;font-size:13px;line-height:1.45')
        wfv.addWidget(self.wf_info_body)
        self.wf_info_box.hide()
        v.addWidget(self.wf_info_box)

        # Lower panel (VoiceTrack + Task Queue)
        self.lower=QTabWidget();self.lower.setMinimumHeight(230);v.addWidget(self.lower)
        self.track=None
        if 'PySide6' in sys.modules:
            from voice_track import VoiceTrack
            self.track=VoiceTrack(self);self.lower.addTab(self.track,'配音音轨')
        queue=QWidget();q=QVBoxLayout(queue)
        self.queue_index=self.lower.addTab(queue,'任务队列')
        self.count=label('','muted')
        self.cancel=button('取消排队',self.canceljob)
        q.addLayout(row(label('任务队列','bold'),self.count,None,self.cancel,button('打开输出目录',lambda:open_local(ROOT/'output'))))
        self.jobs=QListWidget();self.jobs.setMinimumHeight(110);self.jobs.itemDoubleClicked.connect(self.openjob)
        q.addWidget(self.jobs)
        v.addStretch()

        self.inspect.edited.connect(self.controls)
        self.booted=True
        if TOOLS:
            self.empty_box.hide();self.main_box.show()
            self.select(next(iter(TOOLS)))
        else:
            self.empty_box.show();self.main_box.hide()
            if self.track is not None:
                self.lower.setTabVisible(0,False);self.lower.setCurrentIndex(self.queue_index)
        self.build_professional()
        icon=_app_icon()
        if icon.isNull():icon=self.style().standardIcon(QStyle.SP_ComputerIcon)
        self.setWindowIcon(icon)
        if not preview:
            if self.cfg.get('tray') and QSystemTrayIcon.isSystemTrayAvailable():
                self.tray=QSystemTrayIcon(icon,self)
                self.menu=QMenu(self);self.menu.addAction('显示 AIHub',self.restore_window)
                self.menu.addAction('退出',self.close);self.tray.setContextMenu(self.menu)
                self.tray.setToolTip('AIHub · 本地工作站')
                self.tray.activated.connect(lambda r:self.restore_window() if r==QSystemTrayIcon.Trigger else None)
                self.tray.show()
            self.start()

    def _proto(self,k):
        return (self.cfg.get('_custom') or {}).get(k,{}).get('protocol','')

    def _port_of(self,k):
        if k=='image':return int(self.cfg['comfy_port'])
        if k=='invoke':return int(self.cfg['invoke_port'])
        if k=='chat':return int(self.cfg['kport'])
        if k=='dubbing':return int(self.cfg.get('studio_port',9888))
        cm=(self.cfg.get('_custom') or {}).get(k)
        return int(cm['port']) if cm and cm.get('port') else None

    def _cards_list(self):
        data=read(MACHINE)
        if isinstance(data.get('cards'),list):
            return list(data['cards'])
        # Migrate active legacy TOOLS into explicit cards list when user starts editing cards
        out=[]
        custom=self.cfg.get('_custom') or {}
        for k,(nm,tg,col) in TOOLS.items():
            if k in custom:
                c=dict(custom[k]);c['kind']=c.pop('protocol','openai');c['color']=col
                out.append(c)
            else:
                out.append({'id':k,'kind':k,'name':nm,'tag':tg,'color':col})
        return out

    def scan_engines(self):
        start_dir=self.cfg.get('ai_root') or (str(Path.home()/'AI') if (Path.home()/'AI').is_dir() else str(Path.home()))
        d=EngineScanDialog(self,ROOT,MACHINE,start_dir,lambda:self.models_dialog(1))
        if d.exec() and d.applied:
            self.message.setText('扫描完成并已写入引擎卡片！请关闭并重新打开 AIHub 加载新工作区。')
            QMessageBox.information(self,'引擎卡片已更新','已保存扫描到的引擎路径并自动创建侧边栏卡片。\n请关闭并重新打开 AIHub 以加载新卡片与后台服务。')

    def add_card(self):
        cards=self._cards_list()
        taken={c.get('kind',c.get('id')) for c in cards}
        d=CardDialog(self,existing=None,taken_builtins=taken)
        if d.exec() and d.result_card:
            cards.append(d.result_card)
            data=read(MACHINE);data['cards']=cards
            try:prepare(dict(self.cfg,**data))
            except ValueError as e:
                QMessageBox.warning(self,'配置冲突',str(e));return
            write(MACHINE,data)
            self.message.setText(f"已添加卡片「{d.result_card['name']}」，请重启 AIHub 加载。")
            QMessageBox.information(self,'卡片已添加',f"已添加「{d.result_card['name']}」。\n请关闭并重新打开 AIHub 以启用该引擎卡片。")

    def edit_card(self,k):
        cards=self._cards_list()
        idx=next((i for i,c in enumerate(cards) if c.get('id')==k),None)
        if idx is None:return
        old=cards[idx]
        d=CardDialog(self,existing=old)
        if d.exec() and d.result_card:
            new=d.result_card
            need_restart=(old.get('port')!=new.get('port') or old.get('cmd')!=new.get('cmd') or old.get('cwd')!=new.get('cwd') or old.get('budget')!=new.get('budget'))
            cards[idx]=new
            data=read(MACHINE);data['cards']=cards
            try:prepare(dict(self.cfg,**data))
            except ValueError as e:
                QMessageBox.warning(self,'配置冲突',str(e));return
            write(MACHINE,data)
            if k in TOOLS:
                TOOLS[k]=(new['name'],new['tag'],TOOLS[k][2])
            if k in self.plugs:self.plugs[k].update()
            if self.kind==k:self.title.setText(new['name'])
            if need_restart:
                self.message.setText(f"已更新「{new['name']}」的端口/启动配置，重启 AIHub 后生效。")
            else:
                self.message.setText(f"已更新卡片名称与标记：{new['name']} · {new['tag']}")

    def remove_card(self,k):
        if k not in TOOLS:return
        if QMessageBox.question(self,'移除引擎卡片',f"确定将「{TOOLS[k][0]}」从左侧栏移除吗？（不会删除本地软件或模型文件）",QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        cards=[c for c in self._cards_list() if c.get('id')!=k]
        data=read(MACHINE);data['cards']=cards
        if k.startswith('ext_') and isinstance(data.get('extra'),list):
            data['extra']=[e for e in data['extra'] if e.get('id')!=k]
        write(MACHINE,data)
        self.message.setText(f"已移除「{TOOLS[k][0]}」，请重启 AIHub 生效。")
        QMessageBox.information(self,'卡片已移除',f"已从侧边栏移除「{TOOLS[k][0]}」。\n请重新打开 AIHub 以刷新工作区。")

    def build_professional(self):
        self.pro=QWidget();self.modes.addWidget(self.pro)
        v=QVBoxLayout(self.pro);v.setContentsMargins(10,7,10,6);v.setSpacing(6)
        self.selector=combo();self.selector.setMaximumWidth(270)
        seen_ports=set()
        for key,label_name,port in [
            ('image','ComfyUI',int(self.cfg['comfy_port'])),
            ('invoke','InvokeAI',int(self.cfg['invoke_port'])),
            ('chat','对话服务',int(self.cfg['kport'])),
        ]:
            if port not in seen_ports:
                self.selector.addItem(label_name+'    ·    '+str(port),port)
                seen_ports.add(port)
        if 'dubbing' in TOOLS:
            sp=int(self.cfg.get('studio_port',9888))
            if sp not in seen_ports:
                self.selector.addItem(TOOLS['dubbing'][0]+'    ·    '+str(sp),sp)
                seen_ports.add(sp)
        for cid,cm in (self.cfg.get('_custom') or {}).items():
            cp=int(cm.get('port',0))
            if cp and cp not in seen_ports:
                self.selector.addItem(cm['name']+'    ·    '+str(cp),cp)
                seen_ports.add(cp)
        self.default_count=self.selector.count()
        for title,port in self.localpanels.items():
            if not isinstance(title,str):continue
            try:home(port)
            except ValueError:continue
            self.selector.addItem(title+'    ·    '+str(port),port)
        self.open_button=button('打开界面',self.open_panel,'main')
        self.refresh_button=button('刷新',self.refresh_panel)
        self.drop_button=button('卸载页面',self.drop_panel)
        self.level=QComboBox();self.level.addItems(['75%','85%','100%','110%','125%','150%']);self.level.setCurrentIndex(2)
        self.level.currentTextChanged.connect(self.zoom)
        self.drop_button.setEnabled(False);self.refresh_button.setEnabled(False)
        v.addLayout(row(button('‹  工作区',self.quick_mode),self.selector,self.open_button,button('管理入口',self.endpoint_dialog),None,self.level,self.refresh_button,self.drop_button))
        self.host=QStackedWidget();v.addWidget(self.host,1)
        splash=QWidget();self.host.addWidget(splash);center=QVBoxLayout(splash)
        center.addStretch()
        area=QHBoxLayout();area.addStretch();card=QWidget();card.setMaximumWidth(700)
        cardbox=QVBoxLayout(card);cardbox.setSpacing(18)
        cardbox.addWidget(label('原版界面    /    仅按需加载网页','tag'))
        cardbox.addWidget(label('在这里使用原软件的完整界面','large'))
        tip=label('选择已经启动的服务，点击“打开界面”。也可以回到工作区，先启用 ComfyUI、InvokeAI、Forge 或自定义 WebUI。','muted')
        tip.setWordWrap(True);cardbox.addWidget(tip)
        tip=label('其他软件可在“管理入口”填写本机端口。网页只在你打开时加载，不会接管参考音频，也不会执行桌面脚本。','muted')
        tip.setWordWrap(True);cardbox.addWidget(tip)
        self.pro_error=label('','tag');self.pro_error.setWordWrap(True);cardbox.addWidget(self.pro_error)
        area.addWidget(card);area.addStretch();center.addLayout(area);center.addStretch()
        self.pro_state=label('未加载页面','tag')
        v.addLayout(row(self.pro_state,None,label('原界面任务由原软件调度，绕过 AIHub 的排队与显存预检。','muted')))

    def professional(self):
        if not self.web and self.kind:
            p=self._port_of(self.kind)
            if p:
                idx=self.selector.findData(p)
                if idx>=0:self.selector.setCurrentIndex(idx)
        self.modes.setCurrentIndex(1);self.animations()

    def open_native_window(self,name,port):
        """Open native WebUI in a standalone secondary window (zero main-window flash)."""
        from studio import make_window
        win=self.web_windows.get(port)
        if win is not None:
            try:
                if win.isVisible():
                    win.raise_();win.activateWindow();return
            except RuntimeError:
                pass
        win=make_window(name,port,STYLE)
        self.web_windows[port]=win
        win.show();win.raise_();win.activateWindow()

    def open_current_native(self):
        if not self.kind:return
        p=self._port_of(self.kind)
        if p:
            nm=TOOLS[self.kind][0] if self.kind in TOOLS else self.kind
            self.open_native_window(nm,p)

    def open_panel_for(self,port):
        nm=TOOLS[self.kind][0] if self.kind in TOOLS else f'本地服务 {port}'
        self.open_native_window(nm,port)

    def open_dubbing_panel(self,port):
        self.open_native_window('VoiceStudio 配音',port)

    def _close_pro_tab(self,idx):
        if idx<=0:return
        w=self.top_tabs.widget(idx)
        for k,tab in list(self.pro_tabs.items()):
            if tab is w:
                self.pro_tabs.pop(k,None)
        if hasattr(w,'shutdown'):
            w.shutdown()
        self.top_tabs.removeTab(idx)
        w.deleteLater()
        self.top_tabs.setCurrentIndex(0)

    def open_chat_pro(self):
        """Open or focus the dedicated top-level Chat Pro Workbench tab without touching Simple Mode."""
        tab=self.pro_tabs.get('chat')
        if tab is not None:
            idx=self.top_tabs.indexOf(tab)
            if idx>=0:
                self.top_tabs.setCurrentIndex(idx);return
        from chat_pro import ChatProWidget
        tab=ChatProWidget(self)
        self.pro_tabs['chat']=tab
        idx=self.top_tabs.addTab(tab,'  对话 · 专业工作台  ')
        self.top_tabs.setCurrentIndex(idx)

    def import_wf_preset(self):
        """Import a standard ComfyUI WebUI exported API JSON into the presets folder."""
        start=str(Path(self.cfg['workflows']).expanduser()) if self.cfg.get('workflows') else str(Path.home())
        src=QFileDialog.getOpenFileName(self,'选择 ComfyUI WebUI 导出的 API 预设 JSON',start,'JSON (*.json)')[0]
        if not src:return
        from workflows import load_api_graph,inspect_workflow
        p=Path(src)
        try:
            g=load_api_graph(p)
            inspect_workflow(g)
        except ValueError as e:
            QMessageBox.warning(self,'预设格式无效',str(e));return
        wf_dir=(ROOT/Path(self.cfg['workflows']).expanduser()).resolve()
        wf_dir.mkdir(parents=True,exist_ok=True)
        dst=wf_dir/p.name
        if dst.resolve()!=p.resolve():
            import shutil
            shutil.copy2(p,dst)
        self._prefer_wf=dst.name
        self.next=0
        self.message.setText(f'已导入预设「{dst.name}」，直接填写提示词即可使用。')

    def toggle_chat_from_pro(self,enable,asset,load):
        if not self.state or self.busy or self.preview:return
        s=self.state
        if enable and not asset:
            self.message.setText('请先选择一个 GGUF 语言模型。');return
        if enable:
            key=load.get('engine','llama')
            if not binary(ROOT,self.cfg,key):
                self.message.setText('未找到推理程序，请在“扫描引擎”或引擎库中选择/安装。');self.models_dialog(1);return
        stop=[n for n in s['enabled'] if n=='chat' or (enable and s['exclusive'])]
        if stop:
            names='、'.join(TOOLS[x][0] for x in stop if x in TOOLS)
            if QMessageBox.question(self,'确认切换','将停用 '+names+' 并重新加载对话模型。继续吗？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                return
        self.busy=True;self.controls()
        if 'chat' in self.pro_tabs:self.pro_tabs['chat'].sync_from_main(self.state)
        def done(r):
            if enable:
                self.started_chat=asset
                self.previous['chat']=asset;self.previous['chat_backend']=load.get('backend','cuda');self.previous['engine']=load.get('engine','llama')
                write(ROOT/'last.json',self.previous)
            self.next=0
            self.message.setText('对话模型'+(' 已就绪' if enable else ' 已停止'))
        self.request('toggle',dict(kind='chat',enable=enable,asset=asset,confirm=bool(stop),load=load),done)

    def pick_wf_image(self):
        start=str(Path.home()/'AI/Outputs/Images') if (Path.home()/'AI/Outputs/Images').is_dir() else str(Path.home())
        f=QFileDialog.getOpenFileName(self,'选择参考图片',start,'图片 (*.png *.jpg *.jpeg *.webp)')[0]
        if f:self.wf_img.setText(f)
    def wf_changed(self,*args):
        if 'image' not in self.pages or not hasattr(self,'wf_badge'):return
        name=self.pages['image'][0].currentData() or ''
        meta=self.state.get('workflow_meta',{}).get(name) if self.state else None
        if not name or not meta:
            self.wf_badge.setText('选择内置预设或点击“导入 WebUI 预设”，直接写提示词即可生图')
            self.wf_img_box.hide();self.wf_neg.setVisible(True)
            if hasattr(self,'wf_override_box'):self.wf_override_box.hide()
            if hasattr(self,'wf_info_body'):
                self.wf_info_arch.setText('')
                self.wf_info_body.setText('选择预设后将自动展示所用底模、内置 LoRA、配套权重及可下载 LoRA 架构要求。')
            return
        if not meta.get('valid'):
            self.wf_badge.setText('预设不可用 · '+meta.get('error','')[:60])
            self.wf_img_box.hide()
            if hasattr(self,'wf_override_box'):self.wf_override_box.hide()
            if hasattr(self,'wf_info_body'):
                self.wf_info_arch.setText('预设异常')
                self.wf_info_body.setText(meta.get('error',''))
            return
        flags=[]
        if meta.get('base_model'):flags.append('底模: '+Path(meta['base_model']).stem)
        if meta.get('lora_count'):flags.append(f"内置 {meta['lora_count']} 个 LoRA")
        if meta.get('has_hires') and meta.get('has_upscale'):flags.append('2K 精修 + 4K 超分')
        elif meta.get('has_upscale'):flags.append('4K 超分')
        elif meta.get('has_hires'):flags.append('2K 高清精修')
        if meta.get('has_image'):flags.append('支持参考图')
        flags.append('直接写提示词即可')
        self.wf_badge.setText(' · '.join(flags))
        if hasattr(self,'wf_info_body'):
            self.wf_info_arch.setText(meta.get('arch_label',''))
            lines=[]
            lines.append(f"底模文件：{meta.get('base_model') or '未知'}    （下载 LoRA 请选：{meta.get('lora_guide') or '同架构 LoRA'}）")
            litems=meta.get('loras_detail') or []
            if litems:
                ltxt='  、  '.join(f"{x['name']} (权重 {x['strength']})" for x in litems)
            else:
                ltxt='无内置 LoRA（可在上方“附加 LoRA”自由叠加）'
            lines.append('内置 LoRA：'+ltxt)
            extras=[]
            if meta.get('text_encoders'):extras.append('编码器: '+', '.join(meta['text_encoders']))
            if meta.get('vaes'):extras.append('VAE: '+', '.join(meta['vaes']))
            if meta.get('upscalers'):extras.append('4K 超分: '+', '.join(meta['upscalers']))
            if extras:lines.append('配套组件：'+'   ·   '.join(extras))
            spec=[]
            if meta.get('base_size'):spec.append('基础画幅 '+meta['base_size'])
            if meta.get('steps'):spec.append(f"{meta['steps']} 步")
            if meta.get('cfg'):spec.append(f"CFG {meta['cfg']}")
            if meta.get('sampler'):spec.append(meta['sampler'])
            if meta.get('has_hires'):spec.append('2K 潜空间精修')
            if meta.get('has_upscale') and meta.get('target_size'):spec.append('4K 输出 '+meta['target_size'])
            if spec:lines.append('生成链路：'+'  ·  '.join(spec))
            self.wf_info_body.setText('\n'.join(lines))
        self.wf_img_box.setVisible(bool(meta.get('has_image')))
        self.wf_neg.setVisible(bool(meta.get('has_negative')))
        if hasattr(self,'wf_override_box'):
            can_ov=bool(meta.get('can_override_ckpt') or meta.get('can_override_lora'))
            self.wf_override_box.setVisible(can_ov)
            self.ckpt.setEnabled(bool(meta.get('can_override_ckpt')))
            self.lora.setEnabled(bool(meta.get('can_override_lora')))
            self.strength.setEnabled(bool(meta.get('can_override_lora')))
            if not meta.get('can_override_ckpt'):self.ckpt.setCurrentIndex(0)
            if not meta.get('can_override_lora'):self.lora.setCurrentIndex(0)
            self._refresh_wf_loras()

    def _active_wf_base_meta(self):
        chosen_ckpt=self.ckpt.currentData() if hasattr(self,'ckpt') else ''
        if not chosen_ckpt and 'image' in self.pages and self.state:
            wf=self.pages['image'][0].currentData() or ''
            chosen_ckpt=(self.state.get('workflow_meta',{}).get(wf) or {}).get('base_model','')
        for b in self.image_meta.get('bases',[]):
            if b.get('name')==chosen_ckpt or Path(b.get('name','')).name==Path(chosen_ckpt).name:
                return b
        return {}

    def _refresh_wf_loras(self,*_):
        if not hasattr(self,'lora'):return
        loras_meta=self.image_meta.get('loras',[])
        if not loras_meta:
            self._wf_lora_changed();return
        base_meta=self._active_wf_base_meta()
        cat_rank={'角色':0,'画风':1,'细节/光影':2,'内容/概念':3}
        cand=[]
        for lr in loras_meta:
            code,reason=lora_compatible(base_meta,lr) if base_meta else ('ok','')
            if base_meta and code=='no':
                continue
            cand.append((cat_rank.get(lr.get('category',''),9),lr.get('label','').lower(),lr,code,reason))
        cand.sort(key=lambda x:(x[0],x[1]))
        old=self.lora.currentData() or ''
        self.lora.blockSignals(True)
        self.lora.clear()
        self.lora.addItem('不额外挂载（仅用预设自带）','')
        for _,_,lr,code,reason in cand:
            cat=lr.get('category','内容/概念')
            prefix='⚠ ' if code=='warn' else ''
            self.lora.addItem(f"{prefix}[{cat}] {lr.get('label') or Path(lr['name']).stem}",lr['name'])
            self.lora.setItemData(self.lora.count()-1,f"{lr['name']}\n{lr.get('family','')} · {reason}",Qt.ToolTipRole)
        idx=self.lora.findData(old)
        self.lora.setCurrentIndex(idx if idx>=0 else 0)
        self.lora.blockSignals(False)
        self._wf_lora_changed()

    def _wf_lora_changed(self,*_):
        if not hasattr(self,'wf_trig_box'):return
        sel=self.lora.currentData() or ''
        info=next((x for x in self.image_meta.get('loras',[]) if x.get('name')==sel),None) if sel else None
        trigs=(info or {}).get('triggers') or []
        if trigs:
            self._current_wf_triggers=trigs
            self.wf_trig_lbl.setText('已选 LoRA 触发词：'+', '.join(trigs[:4]))
            self.wf_trig_box.show()
        else:
            self._current_wf_triggers=[]
            self.wf_trig_box.hide()

    def insert_wf_lora_triggers(self):
        trigs=getattr(self,'_current_wf_triggers',[])
        if not trigs or 'image' not in self.pages:return
        edit=self.pages['image'][2]
        cur=edit.toPlainText().strip()
        existing={p.strip().lower() for p in cur.split(',') if p.strip()}
        to_add=[t for t in trigs if t.lower() not in existing]
        if to_add:
            edit.setPlainText((cur+', '+', '.join(to_add)) if cur else ', '.join(to_add))
    def quick_mode(self):
        self.modes.setCurrentIndex(0);self.animations()
        if self.web:self.message.setText(self.web_name+' 界面仍保留，卸载页面可释放界面资源。')
    def endpoint_dialog(self):
        d=QDialog(self);d.setWindowTitle('管理本机网页入口');d.setMinimumWidth(470)
        form=QFormLayout(d);form.setSpacing(14)
        name=QLineEdit();name.setMaxLength(32);name.setPlaceholderText('例如 Fooocus 或 GPT-SoVITS')
        port=QSpinBox();port.setRange(1024,65535)
        if self.selector.currentIndex()>=self.default_count:
            port.setValue(self.selector.currentData())
            name.setText(self.selector.currentText().rsplit('    ·    ',1)[0])
        else:port.setValue(7860)
        form.addRow('名称',name);form.addRow('127.0.0.1 端口',port)
        hint=label('只连接你信任的本机服务。请核对程序实际端口。主界面使用 127.0.0.1 根路径。','muted')
        hint.setWordWrap(True);form.addRow(hint)
        def save(remove=False):
            title=name.text().strip();n=port.value()
            panels=dict(self.localpanels)
            try:
                home(n)
                if not title or not title.isprintable():raise ValueError('请填写入口名称。')
                if title in {v[0] for v in TOOLS.values()}:raise ValueError('此名称已被使用。')
                if remove:panels.pop(title,None)
                else:
                    if any(self.selector.itemData(i)==n for i in range(self.default_count)):raise ValueError('此端口已有内置入口。')
                    panels[title]=n
                temp=self.prefs.with_suffix('.tmp')
                temp.write_text(json.dumps(panels,ensure_ascii=False),'utf-8');temp.replace(self.prefs)
            except (OSError,ValueError) as e:
                hint.setText(str(e));return
            self.localpanels=panels
            while self.selector.count()>self.default_count:self.selector.removeItem(self.default_count)
            for t,p in panels.items():self.selector.addItem(t+'    ·    '+str(p),p)
            if not remove:self.selector.setCurrentIndex(self.selector.findData(n))
            d.accept()
        form.addRow(row(button('移除该名称',lambda:save(True)),None,button('取消',d.reject),button('保存入口',save,'main')))
        d.exec()
    def zoom(self):
        if self.web:self.web.setZoomFactor(int(self.level.currentText()[:-1])/100)
    def refresh_panel(self):
        if self.web:
            if QMessageBox.question(self,'刷新原界面','页面中未保存的编辑可能丢失，继续刷新？')==QMessageBox.Yes:
                self.web.reload()
    def drop_panel(self):
        if not self.web:return True
        if QMessageBox.question(self,'卸载本机页面','未保存的编辑和临时网页状态会丢失。卸载页面不会结束原软件正在执行的任务。继续？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return False
        old=self.web;self.web=None;self.web_port=None
        self.host.setCurrentIndex(0);old.stop();self.host.removeWidget(old);old.deleteLater()
        self.drop_button.setEnabled(False);self.refresh_button.setEnabled(False)
        self.pro_state.setText('页面已卸载');return True
    def open_panel(self):
        from studio import make_view
        port=self.selector.currentData()
        if self.web and self.web_port==port:
            self.host.setCurrentWidget(self.web);return
        if self.web and not self.drop_panel():return
        self.pro_error.setText('')
        self.web_name=self.selector.currentText()
        self.web_port=port
        def update(msg):
            if self.web_port==port:self.pro_state.setText(self.web_name+'    ·    '+msg)
        try:self.web=make_view(self.host,port,update)
        except (ImportError,OSError,RuntimeError,ValueError) as e:
            self.pro_error.setText('无法加载 Qt WebEngine。请用新版 start.sh 安装完整依赖。'+str(e)[:120]);return
        self.host.addWidget(self.web);self.host.setCurrentWidget(self.web);self.zoom()
        self.refresh_button.setEnabled(True);self.drop_button.setEnabled(True)

    def restore_window(self):
        self.showMaximized();self.raise_();self.activateWindow()
    def animations(self):
        hidden=self.isMinimized() or not self.isVisible() or self.modes.currentIndex()!=0
        interval=150 if self.quiet else 33
        for plug in self.plugs.values():
            if hidden:
                plug.timer.stop()
                plug.posn=float(plug.live)
            elif plug.live and (not plug.timer.isActive() or plug.timer.interval()!=interval):
                plug.timer.start(interval)
        if hasattr(self,'poll'):
            self.poll.setInterval(750 if hidden else 100)
    def showEvent(self,event):
        super().showEvent(event);QTimer.singleShot(0,self.animations)
    def hideEvent(self,event):
        super().hideEvent(event);self.animations()
    def iv_changed(self,*args):
        if 'invoke' not in self.pages:return
        data=self.provider_lists.get('invoke',{})
        key=self.pages['invoke'][0].currentData()
        base=next((v['base'] for v in data.get('models',[]) if v['id']==key),None)
        self.provider_options(self.ivlor,[v for v in data.get('loras',[]) if v['base']==base],'不使用 LoRA')
        if base and base!=getattr(self,'prev_base',None):
            self.resolution.setCurrentIndex(0 if base=='sdxl' else 4)
        self.prev_base=base
    def provider_options(self,combo,models,placeholder):
        old=combo.currentData()
        combo.blockSignals(True);combo.clear();combo.addItem(placeholder,'')
        for m in models:
            tag={'sdxl':'SDXL  ·  ','sd-1':'SD 1.5  ·  '}.get(m.get('base',''),'')
            combo.addItem(tag+m['name'],m['id'])
            combo.setItemData(combo.count()-1,m['id'],Qt.ToolTipRole)
        index=combo.findData(old)
        combo.setCurrentIndex(index if index>=0 else 0);combo.blockSignals(False)
    def provider_data(self,k,data):
        if k not in self.pages:return
        self.provider_lists[k]=data
        asset=self.pages[k][0]
        proto=self._proto(k)
        self.provider_options(asset,data.get('models',[]),'选择模型' if data.get('models') else '未发现支持的模型')
        if len(data.get('models',[]))==1:asset.setCurrentIndex(1)
        if k=='invoke':self.iv_changed()
        elif proto=='a1111' and k in self.a1111_ctrls:
            self.provider_options(self.a1111_ctrls[k][0],data.get('loras',[]),'不使用 LoRA')
        elif proto=='openai_tts' and k in self.tts_voices:
            vc=self.tts_voices[k]
            voices=data.get('voices',[])
            if voices:
                cur=vc.currentText().strip()
                vc.blockSignals(True);vc.clear()
                for vv in voices:vc.addItem(vv['name'],vv['id'])
                idx=vc.findData(cur)
                vc.setCurrentIndex(idx if idx>=0 else 0);vc.blockSignals(False)
        if k==self.kind:
            cnt=len(data.get('models',[]))
            self.message.setText('已从 '+TOOLS[k][0]+' 读取 '+str(cnt)+' 个可用模型。' if cnt else '此服务未返回模型列表，可直接填写参数提交。')
        self.controls()
    def reload_provider(self,k):
        if self._proto(k)=='custom_web':return
        route='providers/'+k
        if not any(r[0]==route for r in self.tasks):
            self.request(route,None,lambda data:self.provider_data(k,data))
    def start(self):
        exe=os.environ.get('AIHUB_PYTHON',sys.executable)
        args=[exe,'--service'] if getattr(sys,'frozen',False) else [exe,str(SRC/'launch.py'),'--service']
        env=dict(os.environ,AIHUB_HOME=str(ROOT),PYTHONUTF8='1')
        with (ROOT/'output'/'service.log').open('wb') as log:
            self.backend=subprocess.Popen(args,cwd=ROOT,stdout=log,stderr=log,env=env,creationflags=subprocess.CREATE_NO_WINDOW if WIN else 0)
        self.poll=QTimer(self);self.poll.timeout.connect(self.tick);self.poll.start(80)
        self.next=0;self.first=True
    def request(self,route,payload,callback):
        self.tasks.append((route,self.executor.submit(api,route,payload),callback))
    def tick(self):
        if self.backend.poll() is not None:
            self.poll.stop();self.message.setText('后台启动失败或已退出，请检查是否重复运行以及 output/service.log。')
            self.switch.setEnabled(False);self.submitbutton.setEnabled(False);return
        for record in self.tasks.copy():
            route,f,cb=record
            if f.done():
                self.tasks.remove(record)
                if route=='toggle':
                    self.busy=False
                    self.next=0
                    self.controls()
                try:result=f.result()
                except Exception as e:
                    if route!='status' or not self.first:self.message.setText(str(e)[:135])
                else:cb(result)
        if time.monotonic()>self.next and not any(r[0]=='status' for r in self.tasks):
            self.next=time.monotonic()+(.45 if self.first or self.busy or self.state.get('switching') else 8 if not self.isVisible() or self.isMinimized() else 3.6 if self.quiet else 1.8)
            if (ROOT/'.session').is_file():self.request('status',None,self.update_state)
    def refresh_catalog(self):
        if not self.preview and self.kind:
            if (self.kind=='invoke' or (self.kind.startswith('ext_') and self._proto(self.kind)!='custom_web')) and self.kind in self.state.get('enabled',[]):
                self.reload_provider(self.kind)
            else:
                self.request('catalog',{},self.catalog)
                if 'image' in self.pages:self.request('image/catalog',None,self.update_image_meta)
    def update_image_meta(self,data):
        if isinstance(data,dict):
            self.image_meta=data
            self._refresh_wf_loras()
    def catalog(self,c):
        if hasattr(self,'ckpt'):fill(self.ckpt,c['checkpoints'],'沿用预设底模')
        if hasattr(self,'lora') and not self.image_meta.get('loras'):fill(self.lora,c['loras'],'不额外挂载（仅用预设自带）')
        self.next=0
    def settings(self,add=False,find=False):
        d=Settings(self)
        if add:
            d.tabs.setCurrentIndex(5);QTimer.singleShot(0,lambda:d.edit_service(True))
        if find:QTimer.singleShot(0,d.discover)
        if d.exec():
            self.message.setText('设置已保存。请退出并重新打开 AIHub。')
    def advanced(self):
        if not self.kind or self.kind not in ('chat','sd','base','design'):return
        if self.kind=='chat':
            self.open_chat_pro();return
        self.prof=not self.prof
        self.inspect.setVisible(self.prof)
        self.more.setText('收起参数 ▴' if self.prof else '专业模式')
        if self.prof:
            QTimer.singleShot(20,lambda:self.center_scroll.ensureWidgetVisible(self.inspect,0,24))
        self.controls()
    def models_dialog(self,page=0,add=False):
        if self.busy:return
        engine=self.engines[self.kind].currentData() if self.kind in self.engines else None
        if engine not in ('llama','sd','ffmpeg','audio','kobold'):engine=None
        d=Library(self,ROOT,page,engine)
        if add:QTimer.singleShot(0,d.add)
        d.exec()
        for k in self.engines:self.auto_backend(k)
        if not self.preview:
            self.request('catalog',{},self.catalog);self.next=0
            if self.kind in ('chat','design','sd'):self.message.setText('已更新资源库，正在刷新模型。')
        if page==1:self.ffchecked=False
        self.controls()
    def engine_changed(self,*_):
        if getattr(self,'booted',False) and self.kind:
            self.auto_backend(self.kind);self.controls()
    def auto_backend(self,k):
        if k not in ('chat','design','base','sd') or k not in self.engines:return
        exe=binary(ROOT,self.cfg,self.engines[k].currentData())
        mode=''
        if exe:
            try:edition=Path(exe).relative_to(ROOT/'engines').parts[0].lower()
            except ValueError:edition=''
            mode=next((m for m in ('vulkan','cpu','cuda') if '-'+m in edition),'')
        f=self.devices[k];f.blockSignals(True)
        if mode:f.setCurrentIndex(f.findData(mode))
        elif not self.state.get('gpu') and self.state and k+'_backend' not in self.previous and k=='chat':
            f.setCurrentIndex(f.findData('cpu'))
        f.setEnabled(not bool(mode))
        f.setToolTip('与引擎库下载的版本绑定。切换后端请在引擎库选择对应程序。' if mode else '请确保本地程序与所选后端匹配。')
        f.blockSignals(False)
    def clear_chat(self):
        if self.pending_chat:self.message.setText('正在生成，请稍后清空。');return
        self.dialogue=[];self.transcript.clear()
    def collect(self,jobs):
        if 'chat' not in self.pages:return
        for j in jobs:
            key=j['id']
            if key not in self.pending_chat or j['state'] not in ('done','failed','cancelled'):continue
            question=self.pending_chat.pop(key)
            if j['state']=='done':
                try:answer=(ROOT/'output'/j['file']).read_text('utf-8')
                except OSError:answer='未找到结果文件。'
                self.dialogue=(self.dialogue+[question,answer])[-100:]
            else:
                answer=j['message'];self.pages['chat'][2].setPlaceholderText('任务未完成，可修改后重试。')
                if not self.pages['chat'][2].toPlainText():self.pages['chat'][2].setPlainText(question)
            self.transcript.appendPlainText('模型    '+answer+'\n')
            if self.kind=='chat':self.message.setText(j['message'])
    def load_options(self):
        k=self.kind
        load=self.inspect.pick(0) if k in ('chat','sd','base','design','image') else {}
        if k=='chat' and k in self.engines:load['engine']=self.engines[k].currentData()
        if k in ('chat','sd','base','design') and k in self.devices:load['backend']=self.devices[k].currentData()
        return load
    def edit_launch(self):
        k=self.kind
        if not k or k not in self.pages:return
        if k in self.editing:
            self.editing.discard(k)
            active=self.state.get('active',{}).get(k,{})
            if active:
                if k=='chat':self.engines[k].setCurrentIndex(self.engines[k].findData(active['engine']))
                self.devices[k].setCurrentIndex(self.devices[k].findData(active['backend']))
                for field in self.inspect.keys()[0]:
                    from native import setval
                    setval(self.inspect.fields[field],active[field])
                box=self.pages[k][0];box.setCurrentIndex(max(0,box.findData(self.state.get('loaded',{}).get(k,''))))
        else:self.editing.add(k)
        self.controls()
    def select(self,k):
        if k not in TOOLS:return
        self.kind=k
        if self.top_tabs.currentIndex()!=0:
            self.top_tabs.setCurrentIndex(0)
        for key,p in self.plugs.items():
            p.selected=key==k;p.update()
        self.title.setText(TOOLS[k][0]);self.stack.setCurrentIndex(list(TOOLS).index(k))
        proto=self._proto(k)
        default_msg={
            'invoke':'连接后读取本机模型，支持 SDXL 和 SD 1.5。',
            'base':'按任务加载和释放。',
            'design':'无需参考音频，按任务加载。',
            'image':'仅提交模板副本，不覆盖源文件（16GB 内存已开启防 OOM 保护）。',
            'sd':'使用完整底模，复杂工作流请切换至 ComfyUI。',
            'chat':'启动后可在下方“专业参数”调整采样与 KV 量化设置。',
            'dubbing':'启动后可点击“原版界面”或下方按钮进入 VoiceStudio 中文配音界面。',
        }.get(k,{'a1111':'连接后从 A1111 / Forge 读取底模与 LoRA。','openai_tts':'通过 /v1/audio/speech 合成语音并自动载入配音音轨。','custom_web':'点击“启动 / 连接”后通过“原版界面”内嵌访问。'}.get(proto,'请先启动本地服务，再连接。'))
        self.message.setText(default_msg)
        self.controls()
    def chat_changed(self,*args):
        if getattr(self,'booted',False):self.controls()
    def ctx_quick_changed(self,*args):
        if not getattr(self,'booted',False) or not hasattr(self,'ctx_box'):return
        v=self.ctx_box.currentData()
        if v and 'ctx' in self.inspect.fields:
            f=self.inspect.fields['ctx']
            if f.value()!=v:
                f.blockSignals(True);f.setValue(v);f.blockSignals(False)
        self.controls()
    def controls(self):
        if not getattr(self,'booted',False) or not self.kind or self.kind not in TOOLS:return
        k=self.kind;s=self.state;proto=self._proto(k)
        on=k in s.get('enabled',[]);busy=self.busy or s.get('switching',False)
        current=s.get('active',{}).get(k)
        engine=self.engines[k].currentData()
        local=k in ('chat','sd','base','design')
        has_pro=local
        has_native=(not local and self._port_of(k) is not None) or (k=='chat' and engine=='kobold')
        self.more.setVisible(has_pro)
        self.orig_btn.setVisible(has_native)
        if k=='chat':
            self.inspect.sync(k,engine,current)
            self.inspect.hide()
            self.more.setText('专业模式')
        elif k in ('sd','base','design'):
            self.inspect.sync(k,engine,current)
            self.inspect.setVisible(self.prof)
            self.more.setText('收起参数 ▴' if self.prof else '专业模式')
        else:
            self.inspect.hide()
        opt=self.load_options()
        if current and k=='chat' and current['backend']=='cpu' and opt.get('backend')=='cpu':opt['layers']=0
        if k=='chat':
            cpu=(current or opt).get('backend')=='cpu' if on and k not in self.editing else opt.get('backend')=='cpu'
            self.inspect.fields['layers'].setEnabled(not cpu)
        change=bool(on and current and any(current.get(key)!=v for key,v in opt.items()))
        edit=k in self.editing and on
        if not on:self.editing.discard(k)
        working=on and not edit
        local=k in ('chat','sd','base','design')
        self.modify.setVisible(on and local)
        self.modify.setText('取消更改' if edit else '启动设置')
        self.modify.setEnabled(not busy)
        for key,stage in self.stage.items():
            stage.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred if k==key else QSizePolicy.Ignored)
        stage=self.stage[k];stage.setCurrentIndex(int(working))
        for i in range(2):
            stage.widget(i).setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred if stage.currentIndex()==i else QSizePolicy.Ignored)
        if hasattr(self,'wf_info_box'):
            self.wf_info_box.setVisible(k=='image' and working)
        if self.track is not None:
            showtrack=(k in ('base','design') or proto=='openai_tts') and working
            if self.lower.isTabVisible(0)!=showtrack:
                self.lower.setTabVisible(0,showtrack);self.lower.setCurrentIndex(0 if showtrack else self.queue_index)
        self.switch.setEnabled(bool(s) and not busy)
        self.switch.setText('请稍候…' if busy else '应用并重载' if edit else ('停止' if k in s.get('owned',[]) or local else '断开') if on else ('启动模型' if k=='chat' else '进入工作区' if local else '启动 / 连接'))
        self.tag.setText('待重新加载' if change or edit else ('已就绪' if k in ('sd','base','design') else '运行中') if on else '启动设置')
        self.submitbutton.setVisible(working and k!='dubbing' and proto!='custom_web')
        show_batch=working and (k in ('image','invoke','sd') or proto=='a1111')
        self.batch_lbl.setVisible(show_batch);self.batch_count.setVisible(show_batch)
        self.batch_count.setEnabled(bool(s and working and not busy))
        self.submitbutton.setText({'chat':'发送','sd':'生成图片','image':'生成图片','design':'一键配音','base':'生成配音'}.get(k,'生成图片' if proto=='a1111' else '合成配音' if proto=='openai_tts' else '加入队列'))
        self.submitbutton.setEnabled(bool(s and working and not busy and not (k=='chat' and self.pending_chat)))
        if k=='chat' and self.pending_chat:self.submitbutton.setText('生成中…')
        self.refresh_btn.setVisible(not local and k!='dubbing' and proto!='custom_web')
        self.setups[k].setEnabled(not busy)
        if not s:return
        if k=='sd':
            o=self.inspect.pick(1)
            self.sdsummary.setText(f"{o['width']} × {o['height']}    /    {o['steps']} 步    /    CFG {o['cfg']}    /    {o['sampler']}")
        estimate=s['budgets'].get(k,0)
        chosen=self.pages[k][0].currentData() or ''
        msg=''
        if k=='chat' and hasattr(self,'ctx_box'):
            cval=(current if working and current else opt).get('ctx',4096)
            idx=self.ctx_box.findData(cval)
            if idx>=0 and self.ctx_box.currentIndex()!=idx:
                self.ctx_box.blockSignals(True);self.ctx_box.setCurrentIndex(idx);self.ctx_box.blockSignals(False)
        if local:
            if working:
                chosen=s.get('loaded',{}).get(k,chosen)
                if k=='chat' and current:engine=current['engine']
            cpu=(current or opt).get('backend')=='cpu' if working else opt.get('backend')=='cpu'
            cp=None
            if k=='chat' and chosen and not working:
                path=installed(ROOT,'chat').get(chosen,Path(self.cfg['llms']).expanduser()/chosen)
                try:
                    lobj=Load(**{fk:fv for fk,fv in opt.items() if fk in Load.model_fields})
                    gstat=dict(s['gpu']) if s.get('gpu') else None
                    # If chat (or an exclusive GPU engine) is already running, estimate post-unload free VRAM accurately
                    if gstat and (on or (s.get('exclusive') and s.get('enabled'))):
                        gstat['free']=max(gstat['free'],gstat['total']-1024)
                    cp=chat_plan(self.cfg,path,lobj,gstat)
                    estimate=cp['vram']
                except (OSError,ValueError):pass
            if not working and not binary(ROOT,self.cfg,engine):msg='引擎待安装，请打开扫描引擎'
            else:msg=chosen or s.get('models',{}).get(k) or '请选择模型'
            if k=='chat':
                msg=('llama.cpp' if engine=='llama' else 'KoboldCpp')+'   /   '+msg
            if working and k=='chat' and s.get('offload',{}).get('chat'):
                prefix=s['offload']['chat']
            elif cp and cp['mode']=='hybrid':
                prefix=f"{cp['note']} (约 {cp['vram']/1024:.1f} GiB 显存)"
            elif cp and cp['mode']=='cpu_fallback':
                prefix=cp['note']
            else:
                prefix='纯内存 CPU 模式' if cpu else f'预计额外显存 {estimate/1024:.1f} GiB' if estimate else '显存随模型变化'
                if not cpu and s.get('gpu') and not working and s['gpu']['free']<estimate+self.cfg['margin']:prefix+=' · 当前余量不足'
            if cp and cp.get('max_ctx'):
                msg+=f"  (支持至 {cp['max_ctx']//1024}K)"
            if cp and cp['mode'] in ('hybrid','cpu','cpu_fallback') and s.get('memory') and s['memory'][0]<cp['ram']:
                prefix+=' · 可用内存偏紧'
        else:
            prefix=f'显存预算 {estimate/1024:.1f} GiB'
            port=self._port_of(k) or s.get('services',{}).get(k,{}).get('port','—')
            msg='127.0.0.1:'+str(port)+'    ·    '+('AIHub 启动' if k in s['owned'] else '本机服务')
        if k=='chat':
            ctx=(current if working and current else opt).get('ctx',4096)
            prefix+=f'   ·   上下文 {ctx}'
        self.check.setText(prefix+'     /     '+msg[:78]);self.check.setToolTip(msg)
        if change and not edit:
            self.modify.setText('重载设置')
        if k=='chat' and not on and not self.inspect.isVisible():
            self.check.setToolTip(msg+' · 点击“专业参数 ▾”可调整上下文、GPU 层数与 KV 量化')
    def update_state(self,s):
        self.state=s
        if not self.preview and self.first:
            self.first=False;self.refresh_catalog()
        for k,p in self.plugs.items():
            txt='按需加载' if k in ('base','design') else '本机进程运行中' if k in s['owned'] else '外部连接'
            p.state(k in s['enabled'],txt)
        g=s['gpu']
        val,bar,info=self.meters[0]
        if g:
            val.setText("%.1f / %.1f GiB"%(g['used']/1024,g['total']/1024));bar.setValue(round(g['used']*100/g['total']))
            gname=g['name'].replace('NVIDIA ','').replace('GeForce ','').replace(' Laptop GPU',' Laptop')
            info.setText(gname[:22]+' · '+str(g['load'])+'%')
        else:
            val.setText('未检测');info.setText('请检查 nvidia-smi');bar.setValue(0)
        free,total=s['memory'];val,bar,info=self.meters[1]
        if total:
            val.setText("%.1f / %.1f GiB"%((total-free)/1024,total/1024));bar.setValue(round(100*(total-free)/total))
            info.setText('可用 %.1f GiB · 调度在线'%(free/1024))
        for k in ('chat','sd','design'):
            if k not in self.pages:continue
            names=s['gguf'] if k=='chat' else s.get('local',{}).get(k,[])
            box=self.pages[k][0];box.blockSignals(True)
            if k=='design' and s['models'].get(k):
                hint='默认 · '+s['models'][k]
            else:hint='请添加模型文件' if not names else '选择模型'
            preferred=s.get('loaded',{}).get(k) or (s['last'] if k=='chat' else self.previous.get(k))
            if not preferred and names and not hint.startswith('默认'):preferred=names[0]
            fill(box,names,hint,preferred)
            if box.currentIndex()==0 and not hint.startswith('默认') and names:box.setCurrentIndex(1)
            box.blockSignals(False)
        if not self.drafts:
            self.drafts['init']=True
            rec=s.get('recommended') or {}
            if rec:
                rc=rec.get('chat',{})
                if 'chat' in self.devices and 'chat_backend' not in self.previous and rc.get('backend'):
                    idx=self.devices['chat'].findData(rc['backend'])
                    if idx>=0:self.devices['chat'].setCurrentIndex(idx)
                if rc.get('ctx') and 'ctx' in self.inspect.fields:
                    self.inspect.fields['ctx'].setValue(int(rc['ctx']))
                    if hasattr(self,'ctx_box'):
                        ci=self.ctx_box.findData(int(rc['ctx']))
                        if ci>=0:self.ctx_box.setCurrentIndex(ci)
                for fk in ('kv','flash','batch','threads','max_tokens'):
                    if fk in rc and fk in self.inspect.fields:
                        from native import setval
                        setval(self.inspect.fields[fk],rc[fk])
                rs=rec.get('sd',{})
                if 'sd' in self.devices and 'sd_backend' not in self.previous and rs.get('backend'):
                    idx=self.devices['sd'].findData(rs['backend'])
                    if idx>=0:self.devices['sd'].setCurrentIndex(idx)
                for fk in ('width','height','steps'):
                    if fk in rs and fk in self.inspect.fields:
                        from native import setval
                        setval(self.inspect.fields[fk],rs[fk])
                ra=rec.get('audio',{})
                for ak in ('design','base'):
                    if ak in self.devices and ak+'_backend' not in self.previous and ra.get('backend'):
                        idx=self.devices[ak].findData(ra['backend'])
                        if idx>=0:self.devices[ak].setCurrentIndex(idx)
            for k in ('chat','sd','design','base'):
                if k in self.engines:self.auto_backend(k)
        if 'base' in self.pages:fill(self.pages['base'][0],s['voices'],'选择参考 WAV')
        if 'image' in self.pages:
            pref=getattr(self,'_prefer_wf','') or (s['workflows'][0] if s['workflows'] else '')
            fill(self.pages['image'][0],s['workflows'],'选择生图预设',pref)
            if getattr(self,'_prefer_wf','') and self.pages['image'][0].findData(self._prefer_wf)>=0:
                self.pages['image'][0].setCurrentIndex(self.pages['image'][0].findData(self._prefer_wf))
                self._prefer_wf=''
            elif self.pages['image'][0].currentIndex()==0 and s['workflows']:
                self.pages['image'][0].setCurrentIndex(1)
            self.wf_changed()
        self.quiet=self.cfg['economy'] and any(j['state']=='running' for j in s['jobs'])
        self.animations()
        if self.tray:self.tray.setToolTip('AIHub · 已启用 '+str(len(s['enabled']))+' 项')
        if s['note']:self.message.setText(s['note'])
        if self.top_tabs.currentIndex()==0:
            self.controls()
        for tab in list(self.pro_tabs.values()):
            if hasattr(tab,'sync_from_main'):tab.sync_from_main(s)
        if self.lastjobs!=s['jobs']:
            old=self.jobs.currentItem()
            prev=old.data(Qt.UserRole) if old else ''
            if self.track is not None:
                old_done={j['id'] for j in self.lastjobs or [] if j['state']=='done'}
                recent=next((j for j in s['jobs'] if j['state']=='done'
                             and (j['kind'] in ('base','design') or self._proto(j['kind'])=='openai_tts') and j.get('file')
                             and j['id'] not in old_done),None)
                if recent and (self.kind in ('design','base') or self._proto(self.kind)=='openai_tts'):
                    audio=ROOT/'output'/recent['file']
                    if audio.is_file():
                        if self.track.load(audio,auto=True):
                            self.lower.setCurrentIndex(0)
                        else:
                            self.message.setText('新配音已就绪，保留当前音轨。双击队列中的任务可切换。')
            self.collect(s['jobs']);self.controls()
            self.jobs.clear();self.lastjobs=s['jobs']
            self.lower.setTabText(self.queue_index,'任务队列  '+str(len(self.lastjobs)))
            if not s['jobs']:
                item=QListWidgetItem('队列空闲    ·    双击已完成的任务查看结果');item.setForeground(QColor('#91a1b4'));self.jobs.addItem(item)
            self.count.setText(str(len(s['jobs']))+' 项')
            for j in s['jobs']:
                jname=TOOLS[j['kind']][0] if j['kind'] in TOOLS else j['kind']
                item=QListWidgetItem('    '.join((j['time'],jname,j['id'][:6],j['message'])))
                if j.get('model'):item.setText(item.text()+'   ·   '+j['model'][:36])
                if 'seed' in j:item.setText(item.text()+'    #'+str(j['seed']))
                item.setToolTip(j['message']);item.setData(Qt.UserRole,j['id'])
                item.setForeground(QColor({'failed':'#ffad85','done':'#8ae3cd','running':'#bcaaff'}.get(j['state'],'#a5b2c4')))
                self.jobs.addItem(item)
                if j['id']==prev:self.jobs.setCurrentItem(item)
    def openjob(self,item):
        j=next((j for j in (self.lastjobs or []) if j['id']==item.data(Qt.UserRole)),None)
        if not j:return
        if 'file' not in j:
            self.message.setText(j['message']);return
        path=ROOT/'output'/j['file']
        if not path.is_file():
            self.message.setText('文件已移动，请检查 output 目录。');return
        if self.track is not None and path.suffix.lower()=='.wav':
            if self.track.busy:
                self.message.setText('请等待当前音轨处理完成后再切换。');return
            if self.track.load(path):
                if j['kind'] in self.pages:self.select(j['kind'])
            return
        jname=TOOLS[j['kind']][0] if j['kind'] in TOOLS else j['kind']
        if path.suffix in ('.png','.jpg','.jpeg','.webp'):
            original=QPixmap(str(path))
            if original.isNull():self.message.setText('无法预览，请检查输出图片。');return
            d=QDialog(self);d.setWindowTitle(jname+' · 成品预览')
            v=QVBoxLayout(d);preview=QLabel()
            preview.setAlignment(Qt.AlignCenter)
            preview.setPixmap(original.scaled(int(self.width()*.74),int(self.height()*.74),Qt.KeepAspectRatio,Qt.SmoothTransformation))
            v.addWidget(preview)
            info=f'{original.width()} × {original.height()}'+('    种子 '+str(j['seed']) if 'seed' in j else '')
            v.addLayout(row(label(info,'muted'),None,button('查看原图',lambda:open_local(path)),button('关闭',d.accept)))
            d.exec()
        elif path.suffix=='.txt':
            d=QDialog(self);d.resize(630,420);d.setWindowTitle(jname+' · 单轮答复')
            v=QVBoxLayout(d);out=QPlainTextEdit();out.setPlainText(path.read_text('utf-8',errors='replace'));out.setReadOnly(True);v.addWidget(out);d.exec()
        else:open_local(path)
    def canceljob(self):
        item=self.jobs.currentItem()
        if item and item.data(Qt.UserRole):self.request('jobs/'+item.data(Qt.UserRole)+'/cancel',{},lambda r:setattr(self,'next',0))
        else:self.message.setText('请先选择排队中的任务。')
    def press(self):
        if not self.kind:return
        if self.kind in self.editing and self.kind in self.state.get('enabled',[]):
            self.toggle(True);return
        self.toggle(self.kind not in self.state.get('enabled',[]))
    def toggle(self,enable,after=None):
        if not self.state or self.busy or self.preview or not self.kind:return
        k=self.kind;s=self.state;asset=self.pages[k][0].currentData() or ''
        if k not in ('chat','sd','design'):asset=''
        if enable and k in ('chat','sd') and not asset:
            self.message.setText('请先在“扫描模型”选择一个兼容的模型。');return
        load=self.load_options()
        if enable and k in ('design','base') and not self.ffchecked:
            self.ffchecked=True
            if not binary(ROOT,self.cfg,'ffmpeg'):
                if QMessageBox.question(self,'音轨组件','系统中没有找到 FFmpeg。音轨导入和编辑需要它，仍可单独生成 WAV。现在打开引擎库补装吗？')==QMessageBox.Yes:
                    Library(self,ROOT,1,'ffmpeg').exec()
        if enable and k in ('chat','sd','design','base'):
            key=self.engines[k].currentData()
            if not binary(ROOT,self.cfg,key):
                self.message.setText('未找到推理程序，请在“扫描引擎”或引擎库中选择/安装。');self.models_dialog(1);return
            if k=='chat' and load['backend']=='cpu':load['layers']=0
            if k=='chat' and load['engine']=='llama' and load['backend']!='cpu' and load['layers']==0:
                self.message.setText('GPU 层数为 0，请改用 CPU 或增加 GPU 层数。');return
        stop=[n for n in s['enabled'] if n==k or (enable and s['exclusive'])]
        if stop:
            names='、'.join(TOOLS[x][0] for x in stop if x in TOOLS)
            result=QMessageBox.question(self,'确认切换','将停用 '+names+'。自启进程将退出，外部服务仅断开。请确认已保存其他客户端的工作。继续吗？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)
            if result!=QMessageBox.Yes:return
        self.busy=True;self.controls();self.message.setText('正在核对资源并切换，请稍候…')
        def done(r):
            self.editing.discard(k)
            if k=='chat':
                if self.started_chat and self.started_chat!=asset and enable:self.clear_chat()
                if enable:self.started_chat=asset
            if enable and k in ('chat','sd','design','base'):
                self.previous[k]=asset;self.previous[k+'_backend']=load['backend']
                if k=='chat':self.previous['engine']=load['engine']
                write(ROOT/'last.json',self.previous)
            self.message.setText(TOOLS[k][0]+(' 已就绪' if enable else ' 已停止'))
            self.next=0
            if enable and (k=='invoke' or (k.startswith('ext_') and self._proto(k)!='custom_web')):self.reload_provider(k)
            elif k=='image' and enable:
                self.request('catalog',{},self.catalog)
                self.request('image/catalog',None,self.update_image_meta)
            if enable and after:after()
        self.request('toggle',dict(kind=k,enable=enable,asset=asset,confirm=bool(stop),load=load),done)
    def submit(self):
        if not self.kind or self.kind not in self.pages:return
        k=self.kind;proto=self._proto(k);a,d,t=self.pages[k]
        if not t.toPlainText().strip():self.message.setText('请填写要生成的内容。');return
        det_val=''
        if isinstance(d,QComboBox):det_val=d.currentData() or d.currentText().strip()
        elif isinstance(d,QLineEdit):det_val=d.text()
        elif d is not None:det_val=d.toPlainText()
        data=dict(kind=k,asset=a.currentData() or '',text=t.toPlainText(),detail=det_val)
        if k in ('chat','base','design','sd','image'):data['options']=self.inspect.pick(1)
        if k=='chat':
            if self.pending_chat:self.message.setText('请等待上一条消息完成。');return
            data.update(history=self.dialogue[-100:],system=self.system.text())
        if k=='invoke':
            width,height=map(int,self.resolution.currentText().split(' × '))
            data.update(width=width,height=height,steps=self.steps.value(),cfg_scale=self.scale.value(),seed=self.seed.value(),lora=self.ivlor.currentData() or '',strength=self.ivstr.value())
        if proto=='a1111' and k in self.a1111_ctrls:
            alor,astr,ares,asteps,acfg,aseed=self.a1111_ctrls[k]
            width,height=map(int,ares.currentText().split(' × '))
            data.update(width=width,height=height,steps=asteps.value(),cfg_scale=acfg.value(),seed=aseed.value(),lora=alor.currentData() or '',strength=astr.value())
        if k=='image':data.update(checkpoint=self.ckpt.currentData() or '',lora=self.lora.currentData() or '',strength=self.strength.value(),image_path=self.wf_img.text().strip())
        is_img_batch=(k in ('image','invoke','sd') or proto=='a1111')
        count=self.batch_count.value() if is_img_batch else 1
        submitted=[0]
        def done(r):
            if k=='chat':
                self.pending_chat[r['id']]=data['text']
                self.transcript.appendPlainText('你    '+data['text']+'\n')
                if t.toPlainText()==data['text']:t.clear()
                self.controls()
            submitted[0]+=1
            if count>1:
                self.message.setText(f'已提交 {submitted[0]} / {count} 张生图任务至队列（逐张自动换种子生成）')
            else:
                self.message.setText('已提交任务 '+r['id'][:6])
            self.next=0
        def enqueue():
            if count<=1:
                self.request('jobs',data,done);return
            for i in range(count):
                item=dict(data)
                if isinstance(item.get('seed'),int) and item['seed']>=0:
                    item['seed']=(item['seed']+i)%4294967295
                if isinstance(item.get('options'),dict) and isinstance(item['options'].get('seed'),int) and item['options']['seed']>=0:
                    item['options']=dict(item['options'],seed=(item['options']['seed']+i)%4294967295)
                self.request('jobs',item,done)
        if k=='design' and k not in self.state.get('enabled',[]):
            if not data['detail'].strip():
                self.message.setText('请先描述希望听到的声音。');return
            if not self.state.get('cli') or not (data['asset'] or self.state.get('models',{}).get('design')):
                self.message.setText('还需配置推理程序和权重。请点左上角“扫描引擎”，或在设置的语音页指定。');return
            self.toggle(True,enqueue)
        else:enqueue()
    def closeEvent(self,event):
        if self.busy or self.state.get('switching'):
            QMessageBox.information(self,'正在切换','请等待本次切换结束。');event.ignore();return
        if not self.preview and (self.state.get('owned') or any(j['state'] in ('running','queued') for j in self.state.get('jobs',[]))):
            if QMessageBox.question(self,'退出 AIHub','退出会停止由 AIHub 启动的进程并丢弃队列。确认退出？',QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
                event.ignore();return
        if self.track is not None and not self.track.confirm():
            event.ignore();return
        if self.web and not self.drop_panel():
            event.ignore();return
        for tab in list(self.pro_tabs.values()):
            if hasattr(tab,'shutdown'):tab.shutdown()
        for win in list(self.web_windows.values()):
            with contextlib.suppress(RuntimeError):win.close()
        self.web_windows.clear()
        if self.track is not None:self.track.shutdown()
        if self.backend and self.backend.poll() is None:
            if not self.first:
                with contextlib.suppress(Exception):api('shutdown',{})
            try:self.backend.wait(timeout=22 if not self.first else 1)
            except subprocess.TimeoutExpired:self.backend.terminate()
        self.executor.shutdown(wait=False,cancel_futures=True)
        event.accept()

def run():
    os.umask(0o077)
    (ROOT/'output').mkdir(exist_ok=True)
    QApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
    app=QApplication(sys.argv);app.setStyle('Fusion');app.setStyleSheet(STYLE)
    app.setDesktopFileName('AIHub')
    icon=_app_icon()
    if not icon.isNull():app.setWindowIcon(icon)
    main=Main();main.showMaximized()
    sys.exit(app.exec())

if __name__=='__main__':run()
