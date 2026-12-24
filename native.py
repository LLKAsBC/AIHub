"""Schema-driven native parameter inspector, independent of the optional web UI."""
from PySide6.QtWidgets import *
from PySide6.QtCore import Qt,Signal
from enginekit import read,write
from params import Load,Inference
from library_ui import btn

# key -> localized label, help, step. Limits and defaults come from the service schema.
SPEC={
'ctx':('上下文容量','可用的总词元数（最高 256K）。长上下文建议开启快速注意力并设 K 缓存为 q8_0/q4_0。',1024),
'layers':('GPU 卸载层数','−1 自动分配（显存不足时自动将部分层卸载到内存补位），0 纯内存运行。',1),
'threads':('CPU 线程','0 交给引擎决定。线程过多可能影响桌面响应。',1),
'batch':('批处理大小','提示词评估的逻辑批量，较大的值可能增加峰值占用。',32),
'flash':('快速注意力','模型与设备需要支持 Flash Attention。',0),
'kv':('K 缓存精度','仅调整键缓存。量化为 q8_0 或 q4_0 可降低部分占用。',0),
'temperature':('温度','越低越保守，越高越多样。',.05),
'top_p':('累积概率','按累计概率保留候选词。1 表示不过滤。',.01),
'top_k':('候选词数量','每一步保留概率最高的 K 个词。0 表示不限制。',1),
'min_p':('相对概率下限','过滤相对最可能候选词概率过低的词。',.01),
'repeat_penalty':('重复惩罚','1 表示关闭，过高可能影响正常复述。',.05),
'max_tokens':('最大输出长度','本轮回答的词元上限。给输入和历史留足空间。',64),
'seed':('随机种子','−1 每次随机。复用种子有助于对比参数。',1),
'sampler':('采样器','采样算法会改变纹理与构图。',0),
'width':('宽度','输出像素，使用 8 的倍数。',64),
'height':('高度','输出像素，增加分辨率会提高显存峰值。',64),
'steps':('采样步数','增加步数通常会延长生成时间。',1),
'cfg':('提示词引导','提高数值通常更贴近提示词，过高可能失真。',.5),
'language':('台词语言','为模型提供语言提示，留空自动判断。',0),
'chunk':('文字分块','按字符划分长文本。0 沿用引擎默认值。',128),
'comfy_override':('覆盖采样设置','仅支持一个标准 KSampler。关闭时保留工作流原值。',0)}
SCOPE={'chat':('ctx layers threads batch flash kv','temperature top_p top_k min_p repeat_penalty max_tokens seed'),
       'sd':('','width height steps cfg sampler seed'),'image':('','comfy_override steps cfg seed'),
       'design':('','language chunk'),'base':('','language chunk')}
ORIGINAL={'ctx':'--ctx-size','layers':'--gpu-layers','threads':'--threads','batch':'--batch-size','kv':'--cache-type-k','flash':'--flash-attn','chunk':'--text-chunk-size','language':'--language','cfg':'--cfg-scale','sampler':'--sampling-method'}
TITLES={'':'自动','auto':'自动','on':'开启','off':'关闭','zh':'中文','en':'英语','ja':'日语','ko':'韩语','fr':'法语','de':'德语','es':'西班牙语'}
def val(w):
    if isinstance(w,QComboBox):return w.currentData()
    if isinstance(w,QCheckBox):return w.isChecked()
    return w.value()
def setval(w,value):
    if isinstance(w,QComboBox):w.setCurrentIndex(max(0,w.findData(value)))
    elif isinstance(w,QCheckBox):w.setChecked(value)
    else:w.setValue(value)
def tag(text,name='muted'):
    w=QLabel(text);w.setObjectName(name);w.setWordWrap(True);w.setTextFormat(Qt.PlainText);return w

class Inspector(QFrame):
    edited=Signal()
    def __init__(self,path):
        super().__init__();self.setObjectName('box')
        self.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
        self.path=path;self.presets=read(path);self.fields={};self.rows={};self.sliders={};self.kind='';self.extra='';self.info={}
        layout=QVBoxLayout(self);layout.setContentsMargins(18,14,18,14);layout.setSpacing(10)
        head=QHBoxLayout();head.setSpacing(10)
        head.addWidget(tag('专业参数','bold'))
        self.scope=QLabel();self.scope.setObjectName('tag');head.addWidget(self.scope)
        head.addStretch()
        self.find=QLineEdit();self.find.setPlaceholderText('搜索中文名称或参数名');self.find.setClearButtonEnabled(True)
        self.find.setMaximumWidth(240);head.addWidget(self.find)
        self.names=QComboBox();self.names.setMinimumWidth(140);head.addWidget(self.names)
        for t,fn in [('保存',self.save),('套用',self.apply),('默认',self.reset)]:head.addWidget(btn(t,fn))
        layout.addLayout(head)
        self.inner=QWidget();self.col=QVBoxLayout(self.inner);self.col.setContentsMargins(0,4,0,4);self.col.setSpacing(10)
        for section,model in [('load',Load),('task',Inference)]:
            layout_label=tag('加载时生效' if section=='load' else '下一次生成生效','tag')
            self.col.addWidget(layout_label);self.rows[section]=layout_label
            grid=QGridLayout();grid.setContentsMargins(0,0,0,4);grid.setHorizontalSpacing(18);grid.setVerticalSpacing(10)
            grid.setColumnStretch(0,1);grid.setColumnStretch(1,1)
            idx=0
            for key,prop in model.model_json_schema()['properties'].items():
                if key not in SPEC:continue
                title,hint,step=SPEC[key];original=ORIGINAL.get(key,key)
                w=QWidget();v=QVBoxLayout(w);v.setContentsMargins(0,0,0,2);v.setSpacing(4)
                h=QHBoxLayout();v.addLayout(h);h.addWidget(tag(title,'bold'));h.addWidget(tag(' · '+original,'muted'));h.addStretch()
                if 'enum' in prop:
                    f=QComboBox()
                    for opt in prop['enum']:f.addItem(TITLES.get(opt,opt),opt)
                    sig=f.currentIndexChanged
                elif prop['type']=='boolean':
                    f=QCheckBox();sig=f.toggled
                else:
                    f=QSpinBox() if prop['type']=='integer' else QDoubleSpinBox()
                    f.setRange(prop['minimum'],prop['maximum']);f.setSingleStep(step)
                    if key=='seed':f.setSpecialValueText('随机')
                    if key in ('threads','layers','chunk'):f.setSpecialValueText('自动')
                    sig=f.valueChanged
                f.setMinimumWidth(116);setval(f,prop['default']);f.setToolTip(f"{hint}\n{original}   ·   默认 {prop['default']}")
                h.addWidget(f)
                if key in ('temperature','top_p','min_p','repeat_penalty','cfg','steps','top_k'):
                    bar=QSlider(Qt.Horizontal);self.sliders[key]=bar
                    factor=100 if isinstance(f,QDoubleSpinBox) else 1
                    bar.setRange(round(prop['minimum']*factor),round(prop['maximum']*factor))
                    bar.setValue(round(f.value()*factor))
                    sig.connect(lambda x,b=bar,m=factor:b.setValue(round(x*m)))
                    bar.valueChanged.connect(lambda x,editor=f,m=factor:editor.setValue(x/m if m>1 else x))
                    bar.setToolTip(hint);v.addWidget(bar)
                grid.addWidget(w,idx//2,idx%2);idx+=1
                self.fields[key]=f;self.rows[key]=w
            self.col.addLayout(grid)
        self.tip=tag('');self.col.addWidget(self.tip)
        layout.addWidget(self.inner)
        self.live=tag('');layout.addWidget(self.live)
        self.find.textChanged.connect(self.filter)
        for f in self.fields.values():
            signal=f.currentIndexChanged if isinstance(f,QComboBox) else f.toggled if isinstance(f,QCheckBox) else f.valueChanged
            signal.connect(self.update_options)
    def update_options(self,*_):
        self.filter();self.edited.emit()
    def sync(self,k,engine,current):
        if (self.kind,self.extra)!=(k,engine):
            if self.kind:self.info[self.kind]=self.values()
            self.kind=k;self.extra=engine;self.find.clear()
            self.reset(self.info.get(k,{}),silent=True);self.list_presets()
        self.scope.setText({'chat':'对话   /   '+('llama.cpp' if engine=='llama' else 'KoboldCpp'),'design':'声线设计   /   audio.cpp','base':'参考配音   /   audio.cpp','sd':'图像   /   SD.cpp','image':'工作流   /   ComfyUI'}.get(k,'服务参数'))
        self.filter()
        for name in self.keys()[0]:
            f=self.fields[name]
            f.setToolTip(SPEC[name][1]+'\n'+ORIGINAL[name]+'   ·   默认 '+str(getattr(Load(),name))+
                         ('   ·   生效值 '+str(current.get(name)) if current else ''))
        if k=='chat' and current:
            changed=[SPEC[key][0] for key in self.keys()[0] if self.values()[key]!=current.get(key)
                     and not (key=='layers' and current.get('backend')=='cpu')]
            self.live.setText(f"当前上下文 {current['ctx']}  ·  GPU 层数 {current['layers'] if current['layers']>=0 else '自动'}"+('\n待重载  '+'、'.join(changed) if changed else ''))
        else:self.live.setText('悬停查看说明和默认值。')
    def keys(self):
        load,task=SCOPE.get(self.kind,('',''))
        if self.kind=='chat' and self.extra=='kobold':load='ctx layers flash kv'
        return load.split(),task.split()
    def filter(self,*_):
        first,second=self.keys()
        term=self.find.text().strip().lower()
        for key,(title,hint,step) in SPEC.items():
            self.rows[key].setVisible(key in first+second and term in (title+key+ORIGINAL.get(key,'')).lower())
            self.fields[key].setEnabled(not (self.kind=='image' and key!='comfy_override' and not val(self.fields['comfy_override'])))
        self.rows['load'].setVisible(any(not self.rows[k].isHidden() for k in first))
        self.rows['task'].setVisible(any(not self.rows[k].isHidden() for k in second))
        self.tip.setText('请在工作区调节服务公开的参数。' if not second else ('开启覆盖后才会替换模板的步数、CFG 和种子。' if self.kind=='image' else ''))
        self.tip.setVisible(bool(self.tip.text()))
    def values(self):
        a,b=self.keys();return {k:val(self.fields[k]) for k in a+b}
    def pick(self,section):
        return {k:val(self.fields[k]) for k in self.keys()[section]}
    def reset(self,values=None,silent=False):
        values=values or {}
        defaults={**Load().model_dump(),**Inference().model_dump()}
        for k,f in self.fields.items():
            f.blockSignals(True);setval(f,values.get(k,defaults[k]));f.blockSignals(False)
        for k,b in self.sliders.items():
            b.blockSignals(True)
            b.setValue(round(self.fields[k].value()*(100 if isinstance(self.fields[k],QDoubleSpinBox) else 1)))
            b.blockSignals(False)
        self.filter()
        if not silent and not values:self.edited.emit()
    def group(self):return self.kind+'-'+self.extra
    def list_presets(self):
        self.names.clear();self.names.addItem('参数预设','')
        for name in self.presets.get(self.group(),{}):self.names.addItem(name,name)
    def save(self):
        name,ok=QInputDialog.getText(self,'保存当前参数','预设名称')
        if not ok or not name.strip():return
        name=name.strip()[:36];group=self.presets.setdefault(self.group(),{})
        if name in group and QMessageBox.question(self,'更新预设','覆盖同名预设？')!=QMessageBox.Yes:return
        group[name]=self.values();write(self.path,self.presets)
        self.list_presets();self.names.setCurrentIndex(self.names.findData(name))
    def apply(self):
        if self.names.currentData():
            self.reset(self.presets[self.group()][self.names.currentData()]);self.edited.emit()
