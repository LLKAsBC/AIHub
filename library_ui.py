"""Qt model and engine management. No JS or load of the web renderer."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os,subprocess,shutil
from PySide6.QtCore import Qt,QTimer
from PySide6.QtWidgets import *
from enginekit import (read,write,binary,inventory,packages,BINS,NAMES,WIN,
                       external_env,install,installed)

def btn(txt,fn,accent=False):
    b=QPushButton(txt)
    if accent:b.setObjectName('main')
    b.clicked.connect(lambda _=False:fn())
    return b

class Library(QDialog):
    def __init__(self,owner,root,page=0,engine=None):
        super().__init__(owner)
        self.setWindowTitle('AIHub   /   本地资源')
        self.root=root;self.cfg=owner.cfg;self.file=root/'library.json';self.info=read(self.file)
        self.info.setdefault('engines',{});self.info.setdefault('models',{})
        self.pool=ThreadPoolExecutor(max_workers=1)
        self.resize(888,604)
        v=QVBoxLayout(self);v.setContentsMargins(24,22,24,22);v.setSpacing(14)
        self.tabs=QTabWidget();v.addWidget(self.tabs)
        self.note=QLabel('只登记位置，不复制权重。不改动已有软件。');self.note.setWordWrap(True)
        self.note.setTextFormat(Qt.PlainText);self.note.setObjectName('tag')
        self.bar=QProgressBar();self.bar.hide()
        v.addWidget(self.note);v.addWidget(self.bar)
        controls=QHBoxLayout();v.addLayout(controls)
        controls.addWidget(QLabel('所有更改即时保存 · 关闭后刷新本地列表'));controls.addStretch()
        self.donebtn=btn('完成',self.accept,True);controls.addWidget(self.donebtn)
        self.timer=QTimer(self);self.timer.timeout.connect(self.check)
        self.roles={'chat':'对话 · GGUF','design':'配音 · VoiceDesign','sd':'图像 · 完整底模','part':'辅助权重','unknown':'待指定'}
        w=QWidget();self.tabs.addTab(w,'模型库');a=QVBoxLayout(w);a.setSpacing(12)
        self.roots=QComboBox();self.roots.setMinimumContentsLength(16)
        self.roots.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.roots.addItems(self.info.get('folders',[]))
        r=QHBoxLayout();a.addLayout(r);r.addWidget(self.roots,1);r.addWidget(btn('添加目录',self.folder));r.addWidget(btn('移除目录',self.remove));r.addWidget(btn('重新扫描',self.scan,True))
        self.tree=QTreeWidget();a.addWidget(self.tree)
        self.tree.setHeaderLabels(['文件名','用途','格式 / 架构','MiB']);self.tree.setRootIsDecorated(False)
        self.tree.setColumnWidth(0,380);self.tree.setColumnWidth(1,190);self.tree.setColumnWidth(2,125)
        self.tree.currentItemChanged.connect(self.showpath)
        self.where=QLabel('可添加多个目录，或直接选择本地模型文件。');self.where.setWordWrap(True);self.where.setTextFormat(Qt.PlainText);a.addWidget(self.where)
        r=QHBoxLayout();a.addLayout(r)
        self.role=QComboBox()
        for k,title in self.roles.items():self.role.addItem(title,k)
        r.addWidget(btn('添加模型文件',self.add));r.addWidget(btn('移除记录',self.forget));r.addStretch();r.addWidget(self.role);r.addWidget(btn('指定用途',self.assign))
        self.reload()
        w=QWidget();self.tabs.addTab(w,'引擎库');a=QVBoxLayout(w);a.setSpacing(12)
        self.eng=QComboBox()
        for k,n in NAMES.items():self.eng.addItem(n+'   /   '+BINS[k],k)
        a.addWidget(self.eng)
        self.location=QLabel();self.location.setWordWrap(True);self.location.setTextFormat(Qt.PlainText);a.addWidget(self.location)
        r=QHBoxLayout();a.addLayout(r)
        r.addWidget(btn('选择本地程序',self.choose));r.addWidget(btn('一键扫描全部引擎',self.search,True));r.addWidget(btn('恢复默认路径',lambda:self.assign_exe('')));r.addStretch()
        self.verify=btn('检测音频滤镜',self.probe);r.addWidget(self.verify)
        a.addWidget(QLabel('按需安装    /    官方发布包 · x86-64'))
        self.edition=QComboBox();a.addWidget(self.edition)
        self.source=QLabel();self.source.setWordWrap(True);self.source.setTextInteractionFlags(Qt.TextSelectableByMouse);a.addWidget(self.source)
        self.get=btn('下载并启用',self.fetch,True);a.addWidget(self.get)
        guide=QLabel('选用可信的本机程序。下载时核对固定版本和 SHA-256，安装在个人数据目录。切换版本可从引擎目录重新选择。已运行的模型需停止再启动。')
        guide.setWordWrap(True);guide.setObjectName('muted');a.addWidget(guide);a.addStretch()
        self.edition.currentIndexChanged.connect(self.describe);self.eng.currentIndexChanged.connect(self.details)
        if engine:self.eng.setCurrentIndex(max(0,self.eng.findData(engine)))
        self.details();self.tabs.setCurrentIndex(page)
        self.tabs.currentChanged.connect(lambda:self.note.setText('仅扫描所选目录，已存在的外部安装保持原样。'))
    def commit(self):write(self.file,self.info)
    def run(self,work,done):
        self.tabs.setEnabled(False);self.donebtn.setEnabled(False)
        self.donefn=done;self.bar.setRange(0,0);self.bar.show()
        self.note.setText('正在处理，请稍候…');self.future=self.pool.submit(work);self.timer.start(150)
    def reject(self):
        if self.timer.isActive():return
        super().reject()
    def done(self,r):
        if self.timer.isActive():return
        self.pool.shutdown(wait=False);super().done(r)
    def check(self):
        if not self.future.done():
            if getattr(self,'total',0):
                self.bar.setRange(0,100);self.bar.setValue(int(100*self.count/self.total))
                self.note.setText(f'下载与校验   {self.count/1048576:.1f} / {self.total/1048576:.1f} MiB')
            return
        self.timer.stop();self.total=0;self.bar.hide();self.tabs.setEnabled(True);self.donebtn.setEnabled(True)
        try:self.donefn(self.future.result())
        except Exception as ex:self.note.setText('操作失败，保留原配置。'+str(ex)[:210])
    def reload(self):
        self.tree.clear()
        for f,m in self.info['models'].items():
            item=QTreeWidgetItem([Path(f).name,self.roles[m['role']],m['type'],str(m['mb'])])
            item.setData(0,Qt.UserRole,f);item.setToolTip(0,f);self.tree.addTopLevelItem(item)
    def showpath(self,item):
        if item:
            f=item.data(0,Qt.UserRole);self.where.setText(f)
            self.role.setCurrentIndex(self.role.findData(self.info['models'][f]['role']))
        else:self.where.setText('只登记所选目录或文件。')
    def folder(self):
        d=QFileDialog.getExistingDirectory(self,'选择模型目录',str(Path.home()/'AI'))
        if d and self.roots.findText(d)<0:self.roots.addItem(d);self.roots.setCurrentIndex(self.roots.count()-1);self.scan()
    def remove(self):
        self.roots.removeItem(self.roots.currentIndex());self.scan()
    def add(self):
        files,_=QFileDialog.getOpenFileNames(self,'添加本地权重','','模型 (*.gguf *.safetensors)')
        if files:self.scan(files)
    def scan(self,more=()):
        dirs=[self.roots.itemText(i) for i in range(self.roots.count())]
        files=list(dict.fromkeys(self.info.get('files',[])+list(more)))
        def update(models):
            for f,m in models.items():
                if f in self.info.get('manual',{}):m['role']=self.info['manual'][f]
            self.info.update(folders=dirs,files=files,models=models);self.commit();self.reload()
            self.note.setText('已登记 '+str(len(models))+' 个文件。对识别有误的项目，可指定用途。')
        self.run(lambda:inventory(dirs,files),update)
    def assign(self):
        if not self.tree.currentItem():return
        f=self.tree.currentItem().data(0,Qt.UserRole)
        k=self.role.currentData()
        if k not in ('part','unknown') and Path(f).suffix.lower()!=('.safetensors' if k=='sd' else '.gguf'):
            self.note.setText('该扩展名与所选用途不匹配。');return
        self.info.setdefault('manual',{})[f]=k;self.info['models'][f]['role']=k
        self.commit();self.reload();self.note.setText('已更新用途。启动前仍需核对模型架构。')
    def forget(self):
        if not self.tree.currentItem():return
        f=self.tree.currentItem().data(0,Qt.UserRole)
        self.info['models'].pop(f);self.info.get('manual',{}).pop(f,None)
        self.info['files']=[p for p in self.info.get('files',[]) if p!=f]
        self.commit();self.reload();self.note.setText('原文件已保留。重新扫描所属目录时将再次登记。')
    def details(self):
        k=self.eng.currentData()
        self.verify.setVisible(k=='ffmpeg')
        path=binary(self.root,self.cfg,k)
        self.location.setText(('当前程序    '+str(path)) if path else '暂无可用程序，请选择已有安装或下载版本。')
        self.edition.clear()
        for p in packages():
            if p['engine']==k:
                mb=sum(a['size'] for a in p['assets'])/1048576
                self.edition.addItem(f"{p['backend']}     ·     {p['release']}     ·     {mb:.1f} MiB",p)
        preferred='CUDA 12' if k=='llama' and self.parent().state.get('gpu') else 'CPU' if not self.parent().state.get('gpu') else 'Vulkan'
        for i in range(self.edition.count()):
            if self.edition.itemData(i)['backend']==preferred:self.edition.setCurrentIndex(i)
        self.get.setEnabled(self.edition.count()>0);self.describe()
    def describe(self):
        p=self.edition.currentData()
        self.source.setText(p['source'] if p else '此程序请使用已有的本地安装。')
    def assign_exe(self,path):
        k=self.eng.currentData()
        if path and (not Path(path).is_file() or not os.access(path,os.X_OK)):
            self.note.setText('程序不存在或缺少执行权限。');return
        self.info['engines'][k]=str(path)
        self.commit();self.details();self.note.setText('已更新，下次启动此引擎时采用新路径。')
    def choose(self):
        f=QFileDialog.getOpenFileName(self,'选择可信的 '+BINS[self.eng.currentData()],str(self.root/'engines'))[0]
        if f:self.assign_exe(f)
    def search(self):
        d=QFileDialog.getExistingDirectory(self,'选择要扫描的目录（将一次自动发现全部可用引擎与系统 PATH）',str(Path.home()/'AI'))
        if not d:return
        def locate():
            found={k:[] for k in BINS}
            # 1. Check system PATH first (e.g. /usr/bin/ffmpeg, koboldcpp, llama-server)
            for k,bname in BINS.items():
                hit=shutil.which(bname)
                if hit and hit not in found[k]:found[k].append(hit)
            # 2. Walk selected folder once for ALL engines simultaneously
            skip={'models','voices','voicelibrary','voiceoutput','node_modules','参考音频','site-packages','__pycache__','.git','venv','.venv','env','outputs','output','cache'}
            for i,(base,dirs,files) in enumerate(os.walk(d)):
                if i>=8000:break
                dirs[:]=[v for v in dirs if not v.startswith('.') and v.lower() not in skip]
                for f in files:
                    fl=f.lower();full=Path(base)/f
                    if not os.access(full,os.X_OK):continue
                    for k,bname in BINS.items():
                        target=(bname+('.exe' if WIN else '')).lower()
                        if fl==target or (k=='kobold' and (fl.startswith('koboldcpp-linux') or fl=='koboldcpp.exe') and '.' not in fl.removesuffix('.exe')):
                            s=str(full)
                            if s not in found[k]:found[k].append(s)
            return found
        def finish(found):
            total=sum(len(v) for v in found.values())
            missing=[NAMES[k] for k,v in found.items() if not v]
            if not total:
                self.note.setText('未在所选目录或系统 PATH 中找到已知推理程序，可直接在下方点“下载并启用”。')
                return
            dlg=QDialog(self);dlg.setWindowTitle('一键扫描全部引擎');dlg.resize(760,440)
            vl=QVBoxLayout(dlg)
            tip=QLabel('已自动扫描所选目录及系统 PATH，勾选要启用的引擎（未找到的引擎可在下方直接下载）：')
            tip.setWordWrap(True);vl.addWidget(tip)
            tree=QTreeWidget();tree.setColumnCount(2);tree.setHeaderLabels(['引擎','发现的路径'])
            tree.setColumnWidth(0,220);tree.setRootIsDecorated(False)
            rows=[]
            for k,paths in found.items():
                for p in paths:
                    it=QTreeWidgetItem([f'{NAMES[k]} ({BINS[k]})',p])
                    it.setToolTip(1,p)
                    it.setCheckState(0,Qt.Checked if len(paths)==1 else Qt.Unchecked)
                    tree.addTopLevelItem(it);rows.append((k,p,it))
            vl.addWidget(tree,1)
            if missing:
                miss_lbl=QLabel('本机未找到：'+'、'.join(missing)+'（可在引擎库切换后点“下载并启用”）')
                miss_lbl.setWordWrap(True);miss_lbl.setObjectName('muted');vl.addWidget(miss_lbl)
            bl=QHBoxLayout();bl.addStretch()
            bl.addWidget(btn('取消',dlg.reject));bl.addWidget(btn('全部填入选中项',dlg.accept,True))
            vl.addLayout(bl)
            if dlg.exec():
                chosen={}
                for k,p,it in rows:
                    if it.checkState(0)==Qt.Checked and k not in chosen:
                        chosen[k]=p
                for k,p in chosen.items():
                    self.info['engines'][k]=p
                self.commit();self.details()
                self.note.setText(f'已一键登记 {len(chosen)} 个本地引擎：'+'、'.join(NAMES[k] for k in chosen)+'。')
        self.run(locate,finish)
    def fetch(self):
        p=self.edition.currentData()
        self.total=sum(a['size'] for a in p['assets']);self.count=0
        def progress(n):self.count+=n
        def finish(path):
            self.assign_exe(path)
            if self.eng.currentData()=='ffmpeg':self.probe()
        self.run(lambda:install(self.root,p,progress),finish)
    def probe(self):
        f=binary(self.root,self.cfg,'ffmpeg')
        if not f:self.note.setText('未找到 FFmpeg，可选择下载。');return
        def work():
            kw={'creationflags':subprocess.CREATE_NO_WINDOW} if WIN else {}
            r=subprocess.run([f,'-hide_banner','-filters'],capture_output=True,env=external_env(f),timeout=12,check=True,**kw)
            return '已检测到 rubberband，可进行音高与时长调整。' if b'rubberband' in r.stdout else '缺少 rubberband 滤镜，请换用完整版本。'
        self.run(work,self.note.setText)
