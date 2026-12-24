"""Dynamic engine card dialogs & unified one-click engine scanner."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import os, secrets, shutil
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import *
from discover import scan
from enginekit import BINS, NAMES, WIN, read, write
from profiles import BUILTINS, KIND_COLORS, KIND_LABELS


def _btn(txt, fn, accent=False):
    b = QPushButton(txt)
    if accent:
        b.setObjectName('main')
    b.clicked.connect(lambda _=False: fn())
    b.setCursor(Qt.PointingHandCursor)
    return b


class CardDialog(QDialog):
    """Add or edit a sidebar engine card (built-in, adapter, or custom managed WebUI)."""

    def __init__(self, parent, existing=None, taken_builtins=()):
        super().__init__(parent)
        self.setWindowTitle('编辑引擎卡片' if existing else '添加引擎 / 托管服务')
        self.setMinimumWidth(520)
        self.existing = dict(existing) if existing else None
        self.result_card = None

        f = QFormLayout(self)
        f.setSpacing(12)
        f.setContentsMargins(20, 18, 20, 18)

        self.kind = QComboBox()
        for k, desc in KIND_LABELS.items():
            if not existing and k in BUILTINS and k in taken_builtins:
                continue
            self.kind.addItem(desc, k)
        if existing:
            idx = self.kind.findData(existing.get('kind', existing.get('id')))
            if idx >= 0:
                self.kind.setCurrentIndex(idx)
            self.kind.setEnabled(False)
        f.addRow('引擎 / 适配器类型', self.kind)

        self.preset = QComboBox()
        self.preset.addItems(['自定义', 'Ollama (11434)', 'LM Studio (1234)', 'SD WebUI Forge (7860)', 'Kokoro / OpenAI TTS (8880)', 'OpenWebUI / 本地 WebUI (3000)'])
        self.preset_row_lbl = QLabel('常用预设')
        f.addRow(self.preset_row_lbl, self.preset)

        self.name = QLineEdit((existing or {}).get('name', ''))
        self.name.setMaxLength(36)
        self.name.setPlaceholderText('默认使用引擎名称，例如 ComfyUI / KoboldCpp / Forge')
        f.addRow('显示名称', self.name)

        self.tag = QLineEdit((existing or {}).get('tag', ''))
        self.tag.setMaxLength(48)
        self.tag.setPlaceholderText('自定义一句话标记（例如：二次元生图主力 / 长文对话）')
        f.addRow('自定义标记', self.tag)

        self.port = QSpinBox()
        self.port.setRange(1024, 65535)
        self.port.setValue(int((existing or {}).get('port', 7860)))
        self.port_lbl = QLabel('本机端口 (127.0.0.1)')
        f.addRow(self.port_lbl, self.port)

        self.budget = QSpinBox()
        self.budget.setRange(0, 131072)
        self.budget.setValue(int((existing or {}).get('budget', 4096)))
        self.budget_lbl = QLabel('显存预算 (MiB)')
        f.addRow(self.budget_lbl, self.budget)

        self.cmd = QLineEdit((existing or {}).get('cmd', ''))
        self.cmd.setPlaceholderText('可选：自动启动命令，如 /path/to/venv/bin/python webui.py --api')
        self.cmd_lbl = QLabel('启动命令（可选）')
        f.addRow(self.cmd_lbl, self.cmd)

        cwd_row = QHBoxLayout()
        self.cwd = QLineEdit((existing or {}).get('cwd', ''))
        self.cwd.setPlaceholderText('可选：启动时的工作目录')
        cwd_row.addWidget(self.cwd, 1)
        cwd_row.addWidget(_btn('选择', self._pick_cwd))
        self.cwd_wrap = QWidget()
        self.cwd_wrap.setLayout(cwd_row)
        self.cwd_lbl = QLabel('工作目录（可选）')
        f.addRow(self.cwd_lbl, self.cwd_wrap)

        self.hint = QLabel('')
        self.hint.setWordWrap(True)
        self.hint.setObjectName('muted')
        f.addRow(self.hint)

        btns = QHBoxLayout()
        btns.addStretch()
        btns.addWidget(_btn('取消', self.reject))
        btns.addWidget(_btn('保存卡片', self._save, True))
        f.addRow(btns)

        self.kind.currentIndexChanged.connect(self._sync_kind)
        self.preset.currentIndexChanged.connect(self._apply_preset)
        self._sync_kind()

    def _pick_cwd(self):
        d = QFileDialog.getExistingDirectory(self, '选择工作目录', str(Path.home() / 'AI'))
        if d:
            self.cwd.setText(d)

    def _apply_preset(self, idx):
        presets = {
            1: ('openai', 'Ollama', '本地 OpenAI 对话', 11434, 4096),
            2: ('openai', 'LM Studio', '本地 OpenAI 对话', 1234, 4096),
            3: ('a1111', 'SD WebUI Forge', 'A1111 协议生图', 7860, 4608),
            4: ('openai_tts', 'Kokoro TTS', 'OpenAI 兼容配音', 8880, 1536),
            5: ('custom_web', 'OpenWebUI', '本地 WebUI 托管', 3000, 0),
        }
        if idx not in presets:
            return
        k, nm, tg, pt, bg = presets[idx]
        ki = self.kind.findData(k)
        if ki >= 0 and self.kind.isEnabled():
            self.kind.setCurrentIndex(ki)
        self.name.setText(nm)
        self.tag.setText(tg)
        self.port.setValue(pt)
        self.budget.setValue(bg)

    def _sync_kind(self):
        k = self.kind.currentData()
        is_custom = k not in BUILTINS
        for w in (self.preset_row_lbl, self.preset):
            w.setVisible(not self.existing)
        for w in (self.port_lbl, self.port, self.budget_lbl, self.budget, self.cmd_lbl, self.cmd, self.cwd_lbl, self.cwd_wrap):
            w.setVisible(is_custom)
        if not self.existing and not self.name.text().strip():
            default_names = {
                'chat': 'KoboldCpp', 'image': 'ComfyUI', 'invoke': 'InvokeAI',
                'sd': 'SD.cpp', 'design': 'audio.cpp', 'base': 'Qwen3-TTS Base',
                'dubbing': 'GPT-SoVITS', 'openai': 'Ollama', 'a1111': 'Forge / A1111',
                'openai_tts': 'OpenAI TTS', 'custom_web': '本地 WebUI',
            }
            self.name.setPlaceholderText(default_names.get(k, k))
        tips = {
            'a1111': '支持 Automatic1111 / Forge / reForge / SD.Next（启动时需带 --api 参数，默认端口 7860）。',
            'openai_tts': '支持提供 /v1/audio/speech 的本地配音服务（Kokoro / CosyVoice / IndexTTS / Fish-Speech）。',
            'custom_web': '可托管任意本地 WebUI（如 OpenWebUI / Fooocus），填写启动命令即可一键启停并纳入显存互斥。',
            'openai': '支持提供 /v1/models 与 /v1/chat/completions 的免登录本地对话服务。',
        }
        self.hint.setText(tips.get(k, '内置引擎路径可在“扫描引擎”或“设置”中统一配置。'))

    def _save(self):
        k = self.kind.currentData()
        default_name = BUILTINS.get(k, (k,))[0] if k in BUILTINS else k
        nm = self.name.text().strip() or self.name.placeholderText() or default_name
        tg = self.tag.text().strip() or BUILTINS.get(k, ('', KIND_LABELS.get(k, '')))[1]
        cid = self.existing['id'] if self.existing else (k if k in BUILTINS else 'ext_' + secrets.token_hex(4))
        card = {
            'id': cid,
            'kind': k,
            'name': nm[:36],
            'tag': tg[:48],
            'color': KIND_COLORS.get(k, '#8ae3cd'),
        }
        if k not in BUILTINS:
            card['port'] = self.port.value()
            card['budget'] = self.budget.value()
            card['cmd'] = self.cmd.text().strip()
            card['cwd'] = self.cwd.text().strip()
        self.result_card = card
        self.accept()


def scan_all_engines(folder: str):
    """Run layout-agnostic discover.scan + CLI engine binary discovery in one pass."""
    found, notes = scan(folder)
    cli_found = {k: [] for k in BINS}
    for k, bname in BINS.items():
        hit = shutil.which(bname)
        if hit:
            cli_found[k].append(hit)
    skip = {'models', 'voices', 'voicelibrary', 'voiceoutput', 'node_modules', '参考音频', 'site-packages', '__pycache__', '.git', 'venv', '.venv', 'env', 'outputs', 'output', 'cache'}
    for i, (base, dirs, files) in enumerate(os.walk(folder)):
        if i >= 6000:
            break
        dirs[:] = [v for v in dirs if not v.startswith('.') and v.lower() not in skip]
        for fn in files:
            fl = fn.lower()
            full = Path(base) / fn
            if not os.access(full, os.X_OK):
                continue
            for k, bname in BINS.items():
                target = (bname + ('.exe' if WIN else '')).lower()
                if fl == target or (k == 'kobold' and (fl.startswith('koboldcpp-linux') or fl == 'koboldcpp.exe') and '.' not in fl.removesuffix('.exe')):
                    s = str(full)
                    if s not in cli_found[k]:
                        cli_found[k].append(s)
    return found, cli_found, notes


class EngineScanDialog(QDialog):
    """Unified '扫描引擎' dialog: discovers engines, registers paths & auto-creates sidebar cards."""

    def __init__(self, parent, root: Path, machine_path: Path, start_dir: str, open_lib_cb):
        super().__init__(parent)
        self.setWindowTitle('扫描引擎并自动创建卡片')
        self.resize(840, 540)
        self.root = root
        self.machine_path = machine_path
        self.start_dir = start_dir
        self.open_lib_cb = open_lib_cb
        self.applied = False
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._poll)
        self.future = None
        self.rows = []
        self.raw_found = {}
        self.raw_cli = {}

        v = QVBoxLayout(self)
        v.setContentsMargins(20, 18, 20, 18)
        v.setSpacing(12)

        top = QHBoxLayout()
        self.dir_edit = QLineEdit(start_dir)
        top.addWidget(QLabel('扫描目录'))
        top.addWidget(self.dir_edit, 1)
        top.addWidget(_btn('更换目录', self._choose_dir))
        self.scan_btn = _btn('开始扫描', self._start_scan, True)
        top.addWidget(self.scan_btn)
        v.addLayout(top)

        self.status = QLabel('将一次性扫描所有本地 AI 引擎（ComfyUI、InvokeAI、KoboldCpp、llama.cpp、GPT-SoVITS、SD.cpp、audio.cpp、FFmpeg）及工作流/模型目录。')
        self.status.setWordWrap(True)
        self.status.setObjectName('muted')
        v.addWidget(self.status)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.hide()
        v.addWidget(self.bar)

        self.tree = QTreeWidget()
        self.tree.setColumnCount(4)
        self.tree.setHeaderLabels(['创建卡片 / 引擎', '卡片名称（双击可改）', '自定义标记（双击可改）', '发现的路径'])
        self.tree.setColumnWidth(0, 155)
        self.tree.setColumnWidth(1, 130)
        self.tree.setColumnWidth(2, 180)
        self.tree.setRootIsDecorated(False)
        v.addWidget(self.tree, 1)

        self.extra_note = QLabel('')
        self.extra_note.setWordWrap(True)
        self.extra_note.setObjectName('muted')
        v.addWidget(self.extra_note)

        foot = QHBoxLayout()
        foot.addWidget(_btn('打开引擎库（下载 llama/sd/audio/ffmpeg）', self._go_lib))
        foot.addStretch()
        foot.addWidget(_btn('取消', self.reject))
        self.apply_btn = _btn('导入路径并创建选中卡片', self._apply, True)
        self.apply_btn.setEnabled(False)
        foot.addWidget(self.apply_btn)
        v.addLayout(foot)

        QTimer.singleShot(80, self._start_scan)

    def _go_lib(self):
        self.reject()
        self.open_lib_cb()

    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, '选择扫描目录', self.dir_edit.text() or str(Path.home()))
        if d:
            self.dir_edit.setText(d)
            self._start_scan()

    def _start_scan(self):
        folder = self.dir_edit.text().strip()
        if not folder or not Path(folder).is_dir():
            self.status.setText('请选择有效的本地文件夹。')
            return
        self.scan_btn.setEnabled(False)
        self.apply_btn.setEnabled(False)
        self.bar.show()
        self.tree.clear()
        self.rows = []
        self.status.setText('正在扫描本机引擎与资源…')
        self.future = self.pool.submit(scan_all_engines, folder)
        self.timer.start(120)

    def _poll(self):
        if not self.future or not self.future.done():
            return
        self.timer.stop()
        self.bar.hide()
        self.scan_btn.setEnabled(True)
        try:
            found, cli_found, notes = self.future.result()
        except Exception as e:
            self.status.setText('扫描失败：' + str(e))
            return
        self.raw_found, self.raw_cli = found, cli_found

        # Build auto-discovered card candidates (default name = discovered engine name!)
        candidates = []
        if cli_found.get('llama') or cli_found.get('kobold') or found.get('kobold'):
            eng_name = 'llama.cpp' if cli_found.get('llama') else 'KoboldCpp'
            path = (cli_found.get('llama') or cli_found.get('kobold') or found.get('kobold'))[0]
            candidates.append(('chat', eng_name, 'GGUF · 本地对话', path))
        if found.get('comfy_main'):
            candidates.append(('image', 'ComfyUI', '图像工作流', found['comfy_main'][0]))
        if found.get('invoke_root') or found.get('invoke_exe'):
            candidates.append(('invoke', 'InvokeAI', '画布生图', (found.get('invoke_exe') or found.get('invoke_root'))[0]))
        if found.get('gsv_dir') or found.get('voice_studio_dir'):
            candidates.append(('dubbing', 'GPT-SoVITS', '角色配音工作室', (found.get('gsv_dir') or found.get('voice_studio_dir'))[0]))
        if cli_found.get('sd'):
            candidates.append(('sd', 'SD.cpp', '轻量命令行生图', cli_found['sd'][0]))
        if cli_found.get('audio') or found.get('audio_cli'):
            candidates.append(('design', 'audio.cpp', 'VoiceDesign 配音', (cli_found.get('audio') or found.get('audio_cli'))[0]))

        for kind, nm, tg, path in candidates:
            it = QTreeWidgetItem([KIND_LABELS.get(kind, kind), nm, tg, path])
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable | Qt.ItemIsEditable)
            it.setCheckState(0, Qt.Checked)
            it.setToolTip(3, path)
            self.tree.addTopLevelItem(it)
            self.rows.append((kind, it))

        extras = []
        if found.get('llms'):
            extras.append('语言模型目录：' + found['llms'][0])
        if found.get('workflows'):
            extras.append('API 工作流目录：' + found['workflows'][0])
        if found.get('design'):
            extras.append('VoiceDesign 权重：' + Path(found['design'][0]).name)
        if cli_found.get('ffmpeg'):
            extras.append('FFmpeg：' + cli_found['ffmpeg'][0])
        self.extra_note.setText('  |  '.join(extras) if extras else '')

        missing = [NAMES[k] for k in ('llama', 'sd', 'audio') if not cli_found.get(k)]
        msg = f'扫描完成：发现 {len(candidates)} 个可创建的引擎卡片。双击第 2/3 列可自定义名称和一句话标记。'
        if missing:
            msg += '（未装：' + '、'.join(missing) + '，可点左下角下载）'
        self.status.setText(msg)
        self.apply_btn.setEnabled(bool(candidates or extras))

    def _apply(self):
        # Save discovered paths to machine.json + library.json + auto-create cards!
        data = read(self.machine_path)
        for key in ('comfy_python', 'comfy_main', 'workflows', 'invoke_root', 'invoke_exe', 'kobold', 'llms', 'design', 'gsv_dir', 'voice_studio_dir', 'audio_cli'):
            if self.raw_found.get(key):
                data[key] = self.raw_found[key][0]
        data['ai_root'] = self.dir_edit.text().strip()

        lib_path = self.root / 'library.json'
        lib = read(lib_path)
        lib.setdefault('engines', {})
        for k, paths in self.raw_cli.items():
            if paths and not lib['engines'].get(k):
                lib['engines'][k] = paths[0]
        write(lib_path, lib)

        cards = list(data.get('cards', []))
        existing_ids = {c.get('id') for c in cards if isinstance(c, dict)}
        for kind, it in self.rows:
            if it.checkState(0) != Qt.Checked:
                continue
            nm = it.text(1).strip() or BUILTINS.get(kind, (kind,))[0]
            tg = it.text(2).strip() or BUILTINS.get(kind, ('', ''))[1]
            if kind in existing_ids:
                for c in cards:
                    if c.get('id') == kind:
                        c['name'] = nm[:36]
                        c['tag'] = tg[:48]
            else:
                cards.append({
                    'id': kind,
                    'kind': kind,
                    'name': nm[:36],
                    'tag': tg[:48],
                    'color': KIND_COLORS.get(kind, '#8ae3cd'),
                })
                existing_ids.add(kind)
        data['cards'] = cards
        write(self.machine_path, data)
        self.applied = True
        self.accept()

    def done(self, r):
        self.timer.stop()
        self.pool.shutdown(wait=False, cancel_futures=True)
        super().done(r)
