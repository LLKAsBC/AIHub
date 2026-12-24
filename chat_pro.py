"""Professional Chat Workbench tab — 3-column UI aligned with local GGUF/JSON files & SSE streaming."""
from pathlib import Path
import base64
import json
import secrets
import threading
import time
import urllib.error
import urllib.request

from PySide6.QtCore import Qt, QThread, Signal, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeyEvent
from PySide6.QtWidgets import *

from devices import chat_plan
from enginekit import installed, gguf_meta, read, write
from params import Load


DEFAULT_PERSONAS = {
    '通用助手': {
        'system': '你是一个专业、准确、回答简洁清晰的本地 AI 助手。',
        'temperature': 0.7, 'top_p': 0.95, 'top_k': 40, 'min_p': 0.05, 'repeat_penalty': 1.1, 'max_tokens': 4096,
    },
    '代码工程师': {
        'system': '你是一名资深软件工程师。直接给出可运行、结构清晰、无多余废话的代码和精准排查结论。',
        'temperature': 0.25, 'top_p': 0.9, 'top_k': 40, 'min_p': 0.05, 'repeat_penalty': 1.05, 'max_tokens': 4096,
    },
    '翻译与润色': {
        'system': '你是精通中英日三语的母语级译者，注重信达雅与上下文自然衔接，保留专有名词和排版格式。',
        'temperature': 0.35, 'top_p': 0.92, 'top_k': 40, 'min_p': 0.05, 'repeat_penalty': 1.05, 'max_tokens': 4096,
    },
    '创意写作': {
        'system': '你擅长富有画面感与张力的中文小说及剧本创作，文风自然细腻，避免套话和说教。',
        'temperature': 0.9, 'top_p': 0.96, 'top_k': 60, 'min_p': 0.04, 'repeat_penalty': 1.12, 'max_tokens': 6144,
    },
}

MD_CSS = """
body { color:#e6edf5; font-size:14px; }
h1,h2,h3,h4 { color:#8ae3cd; margin-top:8px; margin-bottom:4px; }
strong,b { color:#f4f8fc; }
code { background:#11171f; color:#8ae3cd; padding:1px 4px; font-family:monospace; }
pre { background:#11171f; color:#dce6f2; padding:8px; font-family:monospace; }
table { border-collapse:collapse; margin-top:6px; margin-bottom:6px; }
th,td { border:1px solid #384758; padding:5px 8px; }
th { background:#202c38; color:#8ae3cd; }
blockquote { border-left:3px solid #8ae3cd; padding-left:8px; color:#a8b8ca; }
hr { border:1px solid #2f3c4a; }
"""


class StreamWorker(QThread):
    chunk = Signal(str, int, float)
    finished_ok = Signal(int, float, str)
    failed = Signal(str)

    def __init__(self, root: Path, payload: dict):
        super().__init__()
        self.root = root
        self.payload = payload
        self._cancel = threading.Event()

    def stop(self):
        self._cancel.set()

    def run(self):
        try:
            key = (self.root / '.session').read_text().strip()
            req = urllib.request.Request(
                'http://127.0.0.1:8766/api/chat/stream',
                data=json.dumps(self.payload, ensure_ascii=False).encode('utf-8'),
                headers={'x-hub': key, 'Content-Type': 'application/json', 'Accept': 'text/event-stream'},
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            tokens, tps, finish_reason = 0, 0.0, ''
            with opener.open(req, timeout=300) as resp:
                for raw in resp:
                    if self._cancel.is_set():
                        finish_reason = 'cancelled'
                        break
                    line = raw.decode('utf-8', 'ignore').strip()
                    if not line.startswith('data:'):
                        continue
                    try:
                        evt = json.loads(line[5:].strip())
                    except ValueError:
                        continue
                    if evt.get('error'):
                        self.failed.emit(evt['error'])
                        return
                    if evt.get('delta'):
                        tokens = int(evt.get('tokens', tokens))
                        tps = float(evt.get('tps', tps))
                        self.chunk.emit(evt['delta'], tokens, tps)
                    if evt.get('done'):
                        tokens = int(evt.get('tokens', tokens))
                        tps = float(evt.get('tps', tps))
                        finish_reason = str(evt.get('finish_reason') or '')
                        break
            self.finished_ok.emit(tokens, tps, finish_reason)
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode('utf-8', 'ignore')).get('detail', str(e))
            except Exception:
                detail = str(e)
            self.failed.emit(str(detail)[:220])
        except Exception as e:
            if not self._cancel.is_set():
                self.failed.emit(str(e)[:220])
            else:
                self.finished_ok.emit(0, 0.0, 'cancelled')


class MarkdownView(QTextBrowser):
    """Frameless auto-height Markdown viewer (renders headings, bold, tables, code blocks)."""

    def __init__(self, text: str = '', render_md: bool = True):
        super().__init__()
        self.render_md = render_md
        self.setReadOnly(True)
        self.setOpenExternalLinks(False)
        self.setFrameShape(QFrame.NoFrame)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet('QTextBrowser {background:transparent;border:none;padding:0px;color:#e6edf5;font-size:14px}')
        self.document().setDocumentMargin(2)
        self.document().setDefaultStyleSheet(MD_CSS)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self._raw = ''
        self.set_text(text)

    def set_text(self, text: str):
        self._raw = text
        if self.render_md:
            self.document().setMarkdown(text)
        else:
            self.setPlainText(text)
        self._fit_height()

    def _fit_height(self):
        w = max(220, self.viewport().width() or self.width() or 540)
        self.document().setTextWidth(w)
        h = int(self.document().size().height()) + 8
        self.setFixedHeight(max(24, h))

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._fit_height()


class Composer(QPlainTextEdit):
    submit_requested = Signal()

    def keyPressEvent(self, e: QKeyEvent):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and (e.modifiers() & Qt.ControlModifier):
            self.submit_requested.emit()
            return
        super().keyPressEvent(e)


class MessageCard(QFrame):
    copy_clicked = Signal(int)
    edit_clicked = Signal(int)
    regen_clicked = Signal(int)
    cont_clicked = Signal(int)
    delete_clicked = Signal(int)

    def __init__(self, idx: int, msg: dict):
        super().__init__()
        self.idx = idx
        role = msg.get('role', 'user')
        is_user = role == 'user'
        self.setObjectName('box')
        border = '#2c5458' if is_user else '#2a333f'
        bg = '#172329' if is_user else '#191f28'
        self.setStyleSheet(f'QFrame#box {{background:{bg};border:1px solid {border};border-radius:11px}}')

        v = QVBoxLayout(self)
        v.setContentsMargins(14, 10, 14, 10)
        v.setSpacing(6)

        hdr = QHBoxLayout()
        hdr.setSpacing(6)
        who = QLabel('你' if is_user else '模型')
        who.setStyleSheet(f"font-weight:bold;font-size:13px;color:{'#8ae3cd' if is_user else '#b8a4ff'}")
        ts = QLabel(msg.get('ts', ''))
        ts.setStyleSheet('color:#7d8ea3;font-size:11px')
        hdr.addWidget(who)
        hdr.addWidget(ts)
        if msg.get('images'):
            im = QLabel(f"📎 {len(msg['images'])} 张图片")
            im.setStyleSheet('color:#8ae3cd;font-size:11px')
            hdr.addWidget(im)
        hdr.addStretch()

        def small_btn(txt, fn):
            b = QPushButton(txt)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet('padding:2px 8px;font-size:12px;min-height:18px;border-radius:6px')
            b.clicked.connect(fn)
            return b

        hdr.addWidget(small_btn('复制', lambda: self.copy_clicked.emit(self.idx)))
        hdr.addWidget(small_btn('编辑', lambda: self.edit_clicked.emit(self.idx)))
        if not is_user:
            hdr.addWidget(small_btn('继续', lambda: self.cont_clicked.emit(self.idx)))
        hdr.addWidget(small_btn('重发' if is_user else '重生成', lambda: self.regen_clicked.emit(self.idx)))
        hdr.addWidget(small_btn('删', lambda: self.delete_clicked.emit(self.idx)))
        v.addLayout(hdr)

        self.body = MarkdownView(msg.get('content', ''), render_md=(not is_user))
        v.addWidget(self.body)

    def set_content(self, text: str):
        self.body.set_text(text)


class ChatProWidget(QWidget):
    """Full-width 3-column Professional Chat Workbench living inside a top-level tab."""

    def __init__(self, main_win):
        super().__init__()
        self.win = main_win
        self.root = main_win.cfg and Path(main_win.prefs).parent
        self.chats_dir = self.root / 'chats'
        self.personas_dir = self.root / 'personas'
        self.chats_dir.mkdir(exist_ok=True)
        self.personas_dir.mkdir(exist_ok=True)
        self._seed_personas()

        self.sessions = []
        self.cur_session = None
        self.attached_images = []  # list of (filename, data_uri)
        self.worker = None
        self.live_card = None
        self.model_meta_cache = {}
        self._last_sync_sig = None
        self._auto_scroll = True
        self._stream_dirty = False
        self._stream_tps = 0.0
        self._flush_timer = QTimer(self)
        self._flush_timer.setInterval(55)
        self._flush_timer.timeout.connect(self._flush_live_card)
        self._building = True

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(8)

        splitter = QSplitter(Qt.Horizontal)
        splitter.setHandleWidth(4)
        outer.addWidget(splitter, 1)

        # ── Left Column: Sessions & Personas (File-backed) ──
        left = QFrame()
        left.setObjectName('box')
        left.setMinimumWidth(195)
        left.setMaximumWidth(280)
        lv = QVBoxLayout(left)
        lv.setContentsMargins(12, 12, 12, 12)
        lv.setSpacing(8)

        new_btn = QPushButton('＋ 新建对话')
        new_btn.setObjectName('main')
        new_btn.setCursor(Qt.PointingHandCursor)
        new_btn.clicked.connect(self.new_session)
        lv.addWidget(new_btn)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText('搜索历史会话…')
        self.search_box.textChanged.connect(self._render_session_list)
        lv.addWidget(self.search_box)

        self.session_list = QListWidget()
        self.session_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.session_list.currentRowChanged.connect(self._on_session_selected)
        lv.addWidget(self.session_list, 3)

        sbar = QHBoxLayout()
        sbar.setSpacing(4)
        for txt, fn in [('改名', self.rename_session), ('导出', self.export_md), ('删除', self.delete_session), ('目录', lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.chats_dir))))]:
            b = QPushButton(txt)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet('padding:4px 4px;font-size:12px')
            b.clicked.connect(fn)
            sbar.addWidget(b)
        lv.addLayout(sbar)

        sep = QFrame()
        sep.setFrameShape(QFrame.HLine)
        sep.setStyleSheet('color:#2a333f')
        lv.addWidget(sep)

        plbl = QLabel('角色卡 / 系统提示词')
        plbl.setObjectName('bold')
        lv.addWidget(plbl)

        prow = QHBoxLayout()
        prow.setSpacing(6)
        self.persona_combo = QComboBox()
        self.persona_combo.currentIndexChanged.connect(self._apply_persona)
        p_save = QPushButton('存预设')
        p_save.setStyleSheet('padding:4px 8px;font-size:12px')
        p_save.clicked.connect(self.save_persona)
        prow.addWidget(self.persona_combo, 1)
        prow.addWidget(p_save)
        lv.addLayout(prow)

        self.sys_edit = QPlainTextEdit()
        self.sys_edit.setPlaceholderText('系统提示词（自动随当前会话保存到本地 JSON）…')
        self.sys_edit.setMaximumHeight(115)
        self.sys_edit.textChanged.connect(self._sys_changed)
        lv.addWidget(self.sys_edit, 1)

        splitter.addWidget(left)

        # ── Center Column: Streaming Chat Feed + Composer ──
        mid = QFrame()
        mid.setObjectName('box')
        mv = QVBoxLayout(mid)
        mv.setContentsMargins(14, 10, 14, 12)
        mv.setSpacing(8)

        # Top engine status bar
        top = QHBoxLayout()
        top.setSpacing(8)
        self.status_badge = QLabel('未启动模型')
        self.status_badge.setObjectName('tag')
        self.perf_lbl = QLabel('上下文 0 / 4096 · 0.0 tok/s')
        self.perf_lbl.setObjectName('muted')
        self.btn_toggle = QPushButton('启动模型')
        self.btn_toggle.setObjectName('main')
        self.btn_toggle.setCursor(Qt.PointingHandCursor)
        self.btn_toggle.clicked.connect(self._toggle_model)
        btn_clear = QPushButton('清空消息')
        btn_clear.setCursor(Qt.PointingHandCursor)
        btn_clear.clicked.connect(self.clear_messages)
        top.addWidget(self.status_badge)
        top.addWidget(self.perf_lbl)
        top.addStretch()
        top.addWidget(btn_clear)
        top.addWidget(self.btn_toggle)
        mv.addLayout(top)

        self.feed_scroll = QScrollArea()
        self.feed_scroll.setObjectName('center_scroll')
        self.feed_scroll.setWidgetResizable(True)
        self.feed_host = QWidget()
        self.feed_host.setObjectName('center_host')
        self.feed_lay = QVBoxLayout(self.feed_host)
        self.feed_lay.setContentsMargins(4, 4, 4, 4)
        self.feed_lay.setSpacing(10)
        self.feed_lay.addStretch()
        self.feed_scroll.setWidget(self.feed_host)
        self.feed_scroll.verticalScrollBar().valueChanged.connect(self._on_feed_scroll)
        mv.addWidget(self.feed_scroll, 1)

        # Attached images strip
        self.attach_bar = QWidget()
        self.attach_lay = QHBoxLayout(self.attach_bar)
        self.attach_lay.setContentsMargins(0, 0, 0, 0)
        self.attach_lay.setSpacing(6)
        self.attach_bar.hide()
        mv.addWidget(self.attach_bar)

        # Composer
        self.input_box = Composer()
        self.input_box.setPlaceholderText('输入消息…（Ctrl + Enter 快速发送，多轮历史自动持久化到本地 chats/ 目录）')
        self.input_box.setMinimumHeight(76)
        self.input_box.setMaximumHeight(160)
        self.input_box.submit_requested.connect(self.send_message)
        mv.addWidget(self.input_box)

        cbar = QHBoxLayout()
        cbar.setSpacing(8)
        self.btn_img = QPushButton('＋ 贴图 (mmproj)')
        self.btn_img.setCursor(Qt.PointingHandCursor)
        self.btn_img.clicked.connect(self.attach_image)
        self.hint_lbl = QLabel('专业模式与简单模式草稿完全独立，关闭标签页不丢失数据')
        self.hint_lbl.setObjectName('muted')
        self.btn_cont = QPushButton('继续生成')
        self.btn_cont.setCursor(Qt.PointingHandCursor)
        self.btn_cont.clicked.connect(self.continue_last)
        self.btn_cont.hide()
        self.btn_jump_bottom = QPushButton('↓ 回到底部')
        self.btn_jump_bottom.setCursor(Qt.PointingHandCursor)
        self.btn_jump_bottom.clicked.connect(self._resume_scroll)
        self.btn_jump_bottom.hide()
        self.btn_send = QPushButton('流式发送')
        self.btn_send.setObjectName('main')
        self.btn_send.setCursor(Qt.PointingHandCursor)
        self.btn_send.clicked.connect(self._send_or_stop)
        cbar.addWidget(self.btn_img)
        cbar.addWidget(self.hint_lbl, 1)
        cbar.addWidget(self.btn_jump_bottom)
        cbar.addWidget(self.btn_cont)
        cbar.addWidget(self.btn_send)
        mv.addLayout(cbar)

        splitter.addWidget(mid)

        # ── Right Column: Full Underlying Model, Hardware & Sampling Inspector ──
        right = QFrame()
        right.setObjectName('box')
        right.setMinimumWidth(320)
        right.setMaximumWidth(420)
        rv = QVBoxLayout(right)
        rv.setContentsMargins(10, 10, 10, 10)
        rv.setSpacing(8)

        rtabs = QTabWidget()
        rv.addWidget(rtabs, 1)

        # Tab 1: Model & Hardware (llama.cpp / KoboldCpp load params)
        hw_scroll = QScrollArea()
        hw_scroll.setWidgetResizable(True)
        hw_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        hw_scroll.setFrameShape(QFrame.NoFrame)
        hw = QWidget()
        hf = QVBoxLayout(hw)
        hf.setContentsMargins(8, 10, 10, 10)
        hf.setSpacing(8)
        hw_scroll.setWidget(hw)
        rtabs.addTab(hw_scroll, '模型与显存')

        hw_top = QHBoxLayout()
        hw_top.setSpacing(6)
        self.tier_lbl = QLabel('硬件自动检测中…')
        self.tier_lbl.setObjectName('muted')
        self.tier_lbl.setWordWrap(True)
        btn_rec = QPushButton('按本机推荐')
        btn_rec.setCursor(Qt.PointingHandCursor)
        btn_rec.setFixedWidth(86)
        btn_rec.setStyleSheet('padding:3px 6px;font-size:12px')
        btn_rec.clicked.connect(self.apply_recommended)
        hw_top.addWidget(self.tier_lbl, 1)
        hw_top.addWidget(btn_rec)
        hf.addLayout(hw_top)

        hf.addWidget(QLabel('GGUF 语言模型'))
        self.model_combo = QComboBox()
        self.model_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.model_combo.setMinimumContentsLength(10)
        self.model_combo.currentIndexChanged.connect(self._update_hw_preview)
        hf.addWidget(self.model_combo)

        self.gguf_info = QLabel('读取 GGUF 元信息…')
        self.gguf_info.setWordWrap(True)
        self.gguf_info.setObjectName('muted')
        hf.addWidget(self.gguf_info)

        hf.addWidget(QLabel('多模态视觉文件 (mmproj，可选)'))
        mrow = QHBoxLayout()
        self.mmproj_combo = QComboBox()
        self.mmproj_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.mmproj_combo.setMinimumContentsLength(8)
        self.mmproj_combo.addItem('不使用视觉投影', '')
        self.mmproj_combo.currentIndexChanged.connect(self._update_hw_preview)
        mpick = QPushButton('选文件')
        mpick.setFixedWidth(68)
        mpick.setStyleSheet('padding:4px 6px;font-size:12px')
        mpick.clicked.connect(self._pick_mmproj)
        mrow.addWidget(self.mmproj_combo, 1)
        mrow.addWidget(mpick)
        hf.addLayout(mrow)

        grid = QGridLayout()
        grid.setSpacing(8)
        self.eng_combo = QComboBox()
        self.eng_combo.addItem('llama.cpp', 'llama')
        self.eng_combo.addItem('KoboldCpp', 'kobold')
        self.eng_combo.currentIndexChanged.connect(self._update_hw_preview)
        self.back_combo = QComboBox()
        self.back_combo.addItem('CUDA · GPU', 'cuda')
        self.back_combo.addItem('Vulkan · GPU', 'vulkan')
        self.back_combo.addItem('CPU · 纯内存', 'cpu')
        self.back_combo.currentIndexChanged.connect(self._update_hw_preview)
        grid.addWidget(QLabel('底层引擎'), 0, 0)
        grid.addWidget(QLabel('计算后端'), 0, 1)
        grid.addWidget(self.eng_combo, 1, 0)
        grid.addWidget(self.back_combo, 1, 1)
        hf.addLayout(grid)

        hf.addWidget(QLabel('上下文长度 (--ctx-size)'))
        qctx = QHBoxLayout()
        qctx.setSpacing(4)
        self.ctx_spin = QSpinBox()
        self.ctx_spin.setRange(256, 262144)
        self.ctx_spin.setSingleStep(1024)
        self.ctx_spin.setValue(int(self.win.cfg.get('ctx', 16384)))
        self.ctx_spin.valueChanged.connect(self._update_hw_preview)
        for lbl, val in [('8K', 8192), ('16K', 16384), ('32K', 32768), ('64K', 65536), ('128K', 131072)]:
            b = QPushButton(lbl)
            b.setStyleSheet('padding:2px 4px;font-size:11px;min-height:18px')
            b.clicked.connect(lambda _=False, v=val: self.ctx_spin.setValue(v))
            qctx.addWidget(b)
        hf.addWidget(self.ctx_spin)
        hf.addLayout(qctx)

        hf.addWidget(QLabel('GPU 卸载层数 (-ngl，-1 自动混合)'))
        self.layers_spin = QSpinBox()
        self.layers_spin.setRange(-1, 256)
        self.layers_spin.setSpecialValueText('自动混合 (-1)')
        self.layers_spin.setValue(-1)
        self.layers_spin.valueChanged.connect(self._update_hw_preview)
        hf.addWidget(self.layers_spin)

        grid2 = QGridLayout()
        grid2.setSpacing(8)
        self.kv_combo = QComboBox()
        for t, d in [('q8_0 (省一半显存·推荐)', 'q8_0'), ('f16 (原精度)', 'f16'), ('q4_0 (极限长文)', 'q4_0')]:
            self.kv_combo.addItem(t, d)
        self.kv_combo.currentIndexChanged.connect(self._update_hw_preview)
        self.fa_combo = QComboBox()
        for t, d in [('开启 (推荐)', 'on'), ('自动', 'auto'), ('关闭', 'off')]:
            self.fa_combo.addItem(t, d)
        self.fa_combo.currentIndexChanged.connect(self._update_hw_preview)
        grid2.addWidget(QLabel('KV 缓存量化'), 0, 0)
        grid2.addWidget(QLabel('FlashAttention'), 0, 1)
        grid2.addWidget(self.kv_combo, 1, 0)
        grid2.addWidget(self.fa_combo, 1, 1)

        self.batch_spin = QSpinBox()
        self.batch_spin.setRange(32, 4096)
        self.batch_spin.setValue(512)
        self.batch_spin.valueChanged.connect(self._update_hw_preview)
        self.threads_spin = QSpinBox()
        self.threads_spin.setRange(0, 256)
        self.threads_spin.setSpecialValueText('自动')
        self.threads_spin.setValue(0)
        self.threads_spin.valueChanged.connect(self._update_hw_preview)
        grid2.addWidget(QLabel('批处理 (--batch-size)'), 2, 0)
        grid2.addWidget(QLabel('CPU 线程'), 2, 1)
        grid2.addWidget(self.batch_spin, 3, 0)
        grid2.addWidget(self.threads_spin, 3, 1)
        hf.addLayout(grid2)

        self.plan_lbl = QLabel('')
        self.plan_lbl.setWordWrap(True)
        self.plan_lbl.setObjectName('tag')
        hf.addWidget(self.plan_lbl)

        self.btn_apply_hw = QPushButton('应用并启动 / 重载模型')
        self.btn_apply_hw.setObjectName('main')
        self.btn_apply_hw.setCursor(Qt.PointingHandCursor)
        self.btn_apply_hw.clicked.connect(self.apply_and_reload)
        hf.addWidget(self.btn_apply_hw)

        hf.addWidget(QLabel('底层实际启动参数预览（对齐 CLI）'))
        self.cmd_preview = QPlainTextEdit()
        self.cmd_preview.setReadOnly(True)
        self.cmd_preview.setMaximumHeight(92)
        self.cmd_preview.setStyleSheet('font-family:monospace;font-size:11px;color:#9bb0c7')
        hf.addWidget(self.cmd_preview)
        hf.addStretch()

        # Tab 2: Sampling parameters
        sp_scroll = QScrollArea()
        sp_scroll.setWidgetResizable(True)
        sp_scroll.setFrameShape(QFrame.NoFrame)
        sp = QWidget()
        sf = QFormLayout(sp)
        sf.setContentsMargins(8, 12, 8, 12)
        sf.setSpacing(10)
        sp_scroll.setWidget(sp)
        rtabs.addTab(sp_scroll, '采样参数')

        def dspin(lo, hi, step, val):
            w = QDoubleSpinBox()
            w.setRange(lo, hi)
            w.setSingleStep(step)
            w.setValue(val)
            return w

        def ispin(lo, hi, val, spec=''):
            w = QSpinBox()
            w.setRange(lo, hi)
            w.setValue(val)
            if spec:
                w.setSpecialValueText(spec)
            return w

        self.p_temp = dspin(0.0, 2.0, 0.05, 0.7)
        self.p_top_p = dspin(0.01, 1.0, 0.02, 0.95)
        self.p_top_k = ispin(0, 500, 40)
        self.p_min_p = dspin(0.0, 1.0, 0.01, 0.05)
        self.p_rep = dspin(0.5, 2.0, 0.05, 1.1)
        self.p_max = ispin(64, 65536, 4096)
        self.p_seed = ispin(-1, 2147483647, -1, '随机 (-1)')
        self.p_stop = QLineEdit()
        self.p_stop.setPlaceholderText('逗号分隔，如 <|im_end|>, </s>')

        sf.addRow('温度 (temperature)', self.p_temp)
        sf.addRow('核采样 (top_p)', self.p_top_p)
        sf.addRow('候选上限 (top_k)', self.p_top_k)
        sf.addRow('最小概率 (min_p)', self.p_min_p)
        sf.addRow('重复惩罚 (repeat_penalty)', self.p_rep)
        sf.addRow('最大回复 (max_tokens)', self.p_max)
        sf.addRow('随机种子 (seed)', self.p_seed)
        sf.addRow('停止词 (stop)', self.p_stop)

        rst_btn = QPushButton('恢复默认采样参数')
        rst_btn.clicked.connect(self._reset_sampling)
        sf.addRow(rst_btn)

        splitter.addWidget(right)
        splitter.setSizes([205, 615, 340])

        self._load_personas()
        self._load_sessions()
        self._building = False
        self.sync_from_main(self.win.state)

    # ── Personas & Sessions (Local File Persistence) ──
    def _seed_personas(self):
        if any(self.personas_dir.glob('*.json')):
            return
        for name, cfg in DEFAULT_PERSONAS.items():
            write(self.personas_dir / f'{name}.json', dict(name=name, **cfg))

    def _load_personas(self):
        self.persona_combo.blockSignals(True)
        self.persona_combo.clear()
        self.persona_combo.addItem('自定义角色', None)
        for p in sorted(self.personas_dir.glob('*.json')):
            data = read(p)
            if data.get('name'):
                self.persona_combo.addItem(data['name'], data)
        self.persona_combo.blockSignals(False)

    def _apply_persona(self, idx):
        data = self.persona_combo.itemData(idx)
        if not data:
            return
        self.sys_edit.setPlainText(data.get('system', ''))
        self.p_temp.setValue(float(data.get('temperature', 0.7)))
        self.p_top_p.setValue(float(data.get('top_p', 0.95)))
        self.p_top_k.setValue(int(data.get('top_k', 40)))
        self.p_min_p.setValue(float(data.get('min_p', 0.05)))
        self.p_rep.setValue(float(data.get('repeat_penalty', 1.1)))
        self.p_max.setValue(int(data.get('max_tokens', 2048)))

    def save_persona(self):
        name, ok = QInputDialog.getText(self, '保存角色预设', '输入预设名称（保存至 personas/ 目录）：')
        name = name.strip()
        if not ok or not name:
            return
        safe = ''.join(c for c in name if c not in '/\\:*?"<>|')[:32] or 'custom'
        payload = {
            'name': name,
            'system': self.sys_edit.toPlainText().strip(),
            'temperature': self.p_temp.value(),
            'top_p': self.p_top_p.value(),
            'top_k': self.p_top_k.value(),
            'min_p': self.p_min_p.value(),
            'repeat_penalty': self.p_rep.value(),
            'max_tokens': self.p_max.value(),
        }
        write(self.personas_dir / f'{safe}.json', payload)
        self._load_personas()
        self.hint_lbl.setText(f'已保存角色预设「{name}」到本地 personas/{safe}.json')

    def _load_sessions(self):
        self.sessions = []
        for p in sorted(self.chats_dir.glob('*.json'), key=lambda f: f.stat().st_mtime, reverse=True):
            d = read(p)
            if d.get('id'):
                self.sessions.append(d)
        if not self.sessions:
            self.new_session()
            return
        self._render_session_list()
        self.session_list.setCurrentRow(0)

    def _save_current_session(self):
        if not self.cur_session:
            return
        self.cur_session['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
        write(self.chats_dir / f"{self.cur_session['id']}.json", self.cur_session)

    def _render_session_list(self):
        q = self.search_box.text().strip().lower()
        cur_id = self.cur_session['id'] if self.cur_session else None
        self.session_list.blockSignals(True)
        self.session_list.clear()
        sel_row = -1
        for s in self.sessions:
            title = s.get('title') or '未命名对话'
            if q and q not in title.lower() and not any(q in m.get('content', '').lower() for m in s.get('messages', [])):
                continue
            item = QListWidgetItem(f"{title}\n{s.get('updated', '')[5:16]} · {len(s.get('messages', []))} 条")
            item.setData(Qt.UserRole, s['id'])
            self.session_list.addItem(item)
            if s['id'] == cur_id:
                sel_row = self.session_list.count() - 1
        if sel_row >= 0:
            self.session_list.setCurrentRow(sel_row)
        self.session_list.blockSignals(False)

    def _on_session_selected(self, row):
        if row < 0:
            return
        item = self.session_list.item(row)
        if not item:
            return
        sid = item.data(Qt.UserRole)
        found = next((s for s in self.sessions if s['id'] == sid), None)
        if not found:
            return
        self.cur_session = found
        self.sys_edit.blockSignals(True)
        self.sys_edit.setPlainText(found.get('system', ''))
        self.sys_edit.blockSignals(False)
        self._render_messages()

    def new_session(self):
        s = {
            'id': 'chat_' + time.strftime('%Y%m%d_%H%M%S') + '_' + secrets.token_hex(2),
            'title': '新对话',
            'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
            'system': self.sys_edit.toPlainText().strip() if hasattr(self, 'sys_edit') else DEFAULT_PERSONAS['通用助手']['system'],
            'messages': [],
        }
        self.sessions.insert(0, s)
        self.cur_session = s
        self._save_current_session()
        self._render_session_list()
        self.session_list.setCurrentRow(0)
        self._render_messages()

    def rename_session(self):
        if not self.cur_session:
            return
        t, ok = QInputDialog.getText(self, '重命名会话', '会话名称：', text=self.cur_session.get('title', ''))
        if ok and t.strip():
            self.cur_session['title'] = t.strip()[:48]
            self._save_current_session()
            self._render_session_list()

    def delete_session(self):
        if not self.cur_session:
            return
        if QMessageBox.question(self, '删除会话', f"确定删除「{self.cur_session.get('title')}」？本地 JSON 文件也会一并移除。", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
            return
        (self.chats_dir / f"{self.cur_session['id']}.json").unlink(missing_ok=True)
        self.sessions = [s for s in self.sessions if s['id'] != self.cur_session['id']]
        self.cur_session = None
        if not self.sessions:
            self.new_session()
        else:
            self._render_session_list()
            self.session_list.setCurrentRow(0)

    def export_md(self):
        if not self.cur_session:
            return
        default = str(Path.home() / f"{self.cur_session.get('title', 'chat')}.md")
        dst, _ = QFileDialog.getSaveFileName(self, '导出对话为 Markdown', default, 'Markdown (*.md)')
        if not dst:
            return
        lines = [f"# {self.cur_session.get('title', 'AIHub 对话')}\n"]
        if self.cur_session.get('system'):
            lines.append(f"> 系统提示词：{self.cur_session['system']}\n")
        for m in self.cur_session.get('messages', []):
            who = '用户' if m['role'] == 'user' else '模型'
            lines.append(f"## {who} ({m.get('ts', '')})\n\n{m.get('content', '')}\n")
        Path(dst).write_text('\n'.join(lines), encoding='utf-8')
        self.hint_lbl.setText('已导出 Markdown：' + Path(dst).name)

    def _sys_changed(self):
        if self.cur_session and not self._building:
            self.cur_session['system'] = self.sys_edit.toPlainText().strip()
            self._save_current_session()

    # ── Message Feed Rendering & Actions ──
    def _render_messages(self):
        while self.feed_lay.count() > 1:
            it = self.feed_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        if not self.cur_session:
            return
        for idx, msg in enumerate(self.cur_session.get('messages', [])):
            card = self._make_card(idx, msg)
            self.feed_lay.insertWidget(self.feed_lay.count() - 1, card)
        self._update_token_estimate()
        QTimer.singleShot(20, self._scroll_bottom)

    def _make_card(self, idx, msg):
        card = MessageCard(idx, msg)
        card.copy_clicked.connect(self._copy_msg)
        card.edit_clicked.connect(self._edit_msg)
        card.regen_clicked.connect(self._regen_msg)
        card.cont_clicked.connect(self._continue_msg)
        card.delete_clicked.connect(self._delete_msg)
        return card

    def _on_feed_scroll(self, val):
        sb = self.feed_scroll.verticalScrollBar()
        gap = sb.maximum() - val
        if gap > 45:
            self._auto_scroll = False
            self.btn_jump_bottom.setText('↓ 回到底部 (生成中)' if (self.worker and self.worker.isRunning()) else '↓ 回到底部')
            self.btn_jump_bottom.show()
        elif gap <= 20:
            self._auto_scroll = True
            self.btn_jump_bottom.hide()

    def _resume_scroll(self):
        self._auto_scroll = True
        self.btn_jump_bottom.hide()
        self._scroll_bottom(force=True)

    def _scroll_bottom(self, force: bool = False):
        if not force and not self._auto_scroll:
            return
        sb = self.feed_scroll.verticalScrollBar()
        sb.setValue(sb.maximum())

    def _copy_msg(self, idx):
        msgs = self.cur_session.get('messages', [])
        if 0 <= idx < len(msgs):
            QApplication.clipboard().setText(msgs[idx].get('content', ''))
            self.hint_lbl.setText('已复制消息到剪贴板')

    def _edit_msg(self, idx):
        msgs = self.cur_session.get('messages', [])
        if not (0 <= idx < len(msgs)):
            return
        d = QDialog(self)
        d.setWindowTitle('编辑消息内容')
        d.resize(620, 340)
        v = QVBoxLayout(d)
        ed = QPlainTextEdit(msgs[idx].get('content', ''))
        v.addWidget(ed, 1)
        hb = QHBoxLayout()
        hb.addStretch()
        b_cancel = QPushButton('取消'); b_cancel.clicked.connect(d.reject)
        b_ok = QPushButton('保存修改'); b_ok.setObjectName('main'); b_ok.clicked.connect(d.accept)
        hb.addWidget(b_cancel); hb.addWidget(b_ok)
        v.addLayout(hb)
        if d.exec():
            msgs[idx]['content'] = ed.toPlainText()
            self._save_current_session()
            self._render_messages()

    def _delete_msg(self, idx):
        msgs = self.cur_session.get('messages', [])
        if 0 <= idx < len(msgs):
            msgs.pop(idx)
            self._save_current_session()
            self._render_messages()
            self._render_session_list()

    def _regen_msg(self, idx):
        if self.worker and self.worker.isRunning():
            return
        msgs = self.cur_session.get('messages', [])
        if not (0 <= idx < len(msgs)):
            return
        if msgs[idx]['role'] == 'user':
            del msgs[idx + 1:]
        else:
            del msgs[idx:]
        self._save_current_session()
        self._render_messages()
        self._start_stream()

    def _continue_msg(self, idx):
        if self.worker and self.worker.isRunning():
            return
        msgs = self.cur_session.get('messages', [])
        if not (0 <= idx < len(msgs)) or msgs[idx]['role'] != 'assistant':
            return
        del msgs[idx + 1:]
        self._save_current_session()
        self._render_messages()
        self.continue_last()

    def continue_last(self):
        if self.worker and self.worker.isRunning() or not self.cur_session:
            return
        msgs = self.cur_session.get('messages', [])
        if not msgs or msgs[-1]['role'] != 'assistant':
            return
        if 'chat' not in (self.win.state or {}).get('enabled', []):
            self.hint_lbl.setText('请先启动对话模型后再继续生成。')
            return
        # Find the last card in feed_lay (index count - 2, right before stretch)
        item = self.feed_lay.itemAt(self.feed_lay.count() - 2)
        self.live_card = item.widget() if item else None
        self._start_stream(continue_existing=True)

    def clear_messages(self):
        if not self.cur_session or (self.worker and self.worker.isRunning()):
            return
        self.cur_session['messages'] = []
        self._save_current_session()
        self._render_messages()
        self._render_session_list()

    # ── Multimodal Image Attachments ──
    def attach_image(self):
        f, _ = QFileDialog.getOpenFileName(self, '选择要发给多模态模型的图片', str(Path.home()), '图片 (*.png *.jpg *.jpeg *.webp)')
        if not f:
            return
        p = Path(f)
        mime = {'jpg': 'image/jpeg', 'jpeg': 'image/jpeg', 'webp': 'image/webp'}.get(p.suffix.lower().lstrip('.'), 'image/png')
        b64 = base64.b64encode(p.read_bytes()).decode('ascii')
        self.attached_images.append((p.name, f'data:{mime};base64,{b64}'))
        self._render_attachments()

    def _render_attachments(self):
        while self.attach_lay.count():
            it = self.attach_lay.takeAt(0)
            if it.widget():
                it.widget().deleteLater()
        for i, (nm, _) in enumerate(self.attached_images):
            b = QPushButton(f'📎 {nm[:24]}  ×')
            b.setStyleSheet('padding:2px 8px;font-size:12px')
            b.clicked.connect(lambda _=False, idx=i: self._remove_attach(idx))
            self.attach_lay.addWidget(b)
        self.attach_lay.addStretch()
        self.attach_bar.setVisible(bool(self.attached_images))

    def _remove_attach(self, idx):
        if 0 <= idx < len(self.attached_images):
            self.attached_images.pop(idx)
            self._render_attachments()

    # ── Streaming Send / Stop ──
    def _send_or_stop(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.hint_lbl.setText('正在停止生成…')
            return
        self.send_message()

    def send_message(self):
        if self.worker and self.worker.isRunning():
            return
        text = self.input_box.toPlainText().strip()
        if not text and not self.attached_images:
            return
        if not self.cur_session:
            self.new_session()
        if 'chat' not in (self.win.state or {}).get('enabled', []):
            self.hint_lbl.setText('请先在右上角或右侧点击“应用并启动模型”，等待就绪后再发送。')
            return
        msg = {
            'role': 'user',
            'content': text,
            'ts': time.strftime('%H:%M:%S'),
        }
        if self.attached_images:
            msg['images'] = [uri for _, uri in self.attached_images]
            self.attached_images = []
            self._render_attachments()
        if not self.cur_session['messages']:
            self.cur_session['title'] = (text or '多模态对话')[:24]
        self.cur_session['messages'].append(msg)
        self.input_box.clear()
        self._save_current_session()
        self._render_messages()
        self._render_session_list()
        self._start_stream()

    def _start_stream(self, continue_existing: bool = False):
        if not self.cur_session:
            return
        self.btn_cont.hide()
        self._auto_scroll = True
        self.btn_jump_bottom.hide()
        if continue_existing:
            req_msgs = list(self.cur_session['messages']) + [
                {'role': 'user', 'content': '请从上一条回答中断的位置紧接着继续写完，不要重复已写内容。'}
            ]
        else:
            assistant_msg = {'role': 'assistant', 'content': '', 'ts': time.strftime('%H:%M:%S')}
            self.cur_session['messages'].append(assistant_msg)
            idx = len(self.cur_session['messages']) - 1
            self.live_card = self._make_card(idx, assistant_msg)
            self.feed_lay.insertWidget(self.feed_lay.count() - 1, self.live_card)
            req_msgs = self.cur_session['messages'][:-1]
            QTimer.singleShot(20, self._scroll_bottom)

        stops = [s.strip() for s in self.p_stop.text().split(',') if s.strip()]
        payload = {
            'messages': req_msgs,
            'system': self.sys_edit.toPlainText().strip(),
            'options': {
                'temperature': self.p_temp.value(),
                'top_p': self.p_top_p.value(),
                'top_k': self.p_top_k.value(),
                'min_p': self.p_min_p.value(),
                'repeat_penalty': self.p_rep.value(),
                'max_tokens': self.p_max.value(),
                'seed': self.p_seed.value(),
            },
            'stop': stops,
        }
        self._stream_dirty = False
        self._stream_tps = 0.0
        self._flush_timer.start()
        self.btn_send.setText('停止生成')
        self.hint_lbl.setText('正在继续生成…' if continue_existing else '正在流式生成…')
        self.worker = StreamWorker(self.root, payload)
        self.worker.chunk.connect(self._on_chunk)
        self.worker.finished_ok.connect(self._on_stream_done)
        self.worker.failed.connect(self._on_stream_error)
        self.worker.start()

    def _flush_live_card(self):
        if not self._stream_dirty or not self.cur_session or not self.cur_session['messages']:
            return
        self._stream_dirty = False
        sb = self.feed_scroll.verticalScrollBar()
        saved_pos = sb.value()
        if self.live_card:
            self.live_card.set_content(self.cur_session['messages'][-1]['content'])
        self._update_token_estimate(self._stream_tps)
        if self._auto_scroll:
            sb.setValue(sb.maximum())
        else:
            sb.setValue(saved_pos)
            self.btn_jump_bottom.setText('↓ 回到底部 (生成中)')
            self.btn_jump_bottom.show()

    def _on_chunk(self, delta: str, tokens: int, tps: float):
        if not self.cur_session or not self.cur_session['messages']:
            return
        self.cur_session['messages'][-1]['content'] += delta
        self._stream_tps = tps
        self._stream_dirty = True

    def _on_stream_done(self, tokens: int, tps: float, finish_reason: str):
        self._flush_timer.stop()
        self._stream_dirty = True
        self._flush_live_card()
        self.btn_send.setText('流式发送')
        self.live_card = None
        self._save_current_session()
        self._render_session_list()
        self._update_token_estimate(tps)
        if finish_reason == 'length':
            self.btn_cont.show()
            cur_ctx = ((self.win.state or {}).get('active', {}).get('chat') or {}).get('ctx', self.ctx_spin.value())
            chars = len(self.sys_edit.toPlainText()) + sum(len(m.get('content', '')) for m in (self.cur_session or {}).get('messages', []))
            if int(chars * 0.65) >= int(cur_ctx * 0.85):
                self.hint_lbl.setText(f'上下文窗口 (ctx={cur_ctx}) 已满截断 · 请在右侧改 16K/32K 并点“应用并重载模型”')
            else:
                self.hint_lbl.setText(f'已达单次回复上限 (max_tokens={self.p_max.value()}) 截断 · 点“继续生成”可续写 ({tps:.1f} t/s)')
        elif finish_reason == 'cancelled':
            self.btn_cont.show()
            self.hint_lbl.setText(f'已手动停止 · {tokens} 片段 · {tps:.1f} tok/s')
        else:
            self.hint_lbl.setText(f'生成完成 · {tokens} 片段 · {tps:.1f} tok/s')

    def _on_stream_error(self, err: str):
        self._flush_timer.stop()
        self.btn_send.setText('流式发送')
        if self.cur_session and self.cur_session['messages'] and not self.cur_session['messages'][-1]['content']:
            self.cur_session['messages'][-1]['content'] = f'[错误] {err}'
            if self.live_card:
                self.live_card.set_content(self.cur_session['messages'][-1]['content'])
        self.live_card = None
        self._save_current_session()
        self.hint_lbl.setText('生成失败：' + err[:100])

    # ── Hardware & Underlying Alignment ──
    def _reset_sampling(self):
        self.p_temp.setValue(0.7)
        self.p_top_p.setValue(0.95)
        self.p_top_k.setValue(40)
        self.p_min_p.setValue(0.05)
        self.p_rep.setValue(1.1)
        self.p_max.setValue(4096)
        self.p_seed.setValue(-1)
        self.p_stop.clear()

    def _pick_mmproj(self):
        start = str(Path(self.win.cfg.get('llms', str(Path.home()))).expanduser())
        f, _ = QFileDialog.getOpenFileName(self, '选择 mmproj 视觉投影 GGUF', start, 'GGUF (*.gguf)')
        if f:
            p = Path(f)
            if self.mmproj_combo.findData(str(p)) < 0:
                self.mmproj_combo.addItem(p.name, str(p))
            self.mmproj_combo.setCurrentIndex(self.mmproj_combo.findData(str(p)))

    def apply_recommended(self):
        rec = (self.win.state or {}).get('recommended') or {}
        rc = rec.get('chat') or {}
        if not rc:
            return
        self.back_combo.setCurrentIndex(max(0, self.back_combo.findData(rc.get('backend', 'cuda'))))
        self.ctx_spin.setValue(int(rc.get('ctx', 16384)))
        self.layers_spin.setValue(int(rc.get('layers', -1)))
        self.kv_combo.setCurrentIndex(max(0, self.kv_combo.findData(rc.get('kv', 'q8_0'))))
        self.fa_combo.setCurrentIndex(max(0, self.fa_combo.findData(rc.get('flash', 'on'))))
        self.batch_spin.setValue(int(rc.get('batch', 512)))
        self.threads_spin.setValue(int(rc.get('threads', 0)))
        self.p_max.setValue(int(rc.get('max_tokens', 4096)))
        self.hint_lbl.setText(f"已按本机档位「{rec.get('label', '')}」自动填入推荐参数，点“应用并启动/重载模型”生效")

    def sync_from_main(self, state: dict):
        if not state:
            return
        rec = state.get('recommended') or {}
        if rec.get('label'):
            self.tier_lbl.setText('本机：' + rec['label'])
        on = 'chat' in state.get('enabled', [])
        busy = self.win.busy or state.get('switching', False)
        loaded = state.get('loaded', {}).get('chat', '')
        offload = state.get('offload', {}).get('chat', '')
        ggufs = tuple(state.get('gguf', []))
        active = state.get('active', {}).get('chat')
        cmd_sig = tuple((state.get('last_cmd') or {}).get('chat', []))
        sig = (on, busy, loaded, offload, ggufs, bool(state.get('gpu')), cmd_sig, rec.get('tier'))
        if sig == self._last_sync_sig:
            return
        self._last_sync_sig = sig

        if rec and not active and not hasattr(self, '_applied_initial_rec'):
            self._applied_initial_rec = True
            self.apply_recommended()

        self.status_badge.setText(f'运行中 · {loaded[:18]}' if on else '对话模型未启动')
        self.status_badge.setToolTip(f'{loaded}\n{offload}' if on else '')
        self.btn_toggle.setEnabled(not busy)
        self.btn_apply_hw.setEnabled(not busy)
        self.btn_toggle.setText('请稍候…' if busy else ('停止模型' if on else '启动模型'))

        # Populate model list without losing current choice
        cur = self.model_combo.currentData() or loaded or (ggufs[0] if ggufs else '')
        if tuple(self.model_combo.itemData(i) for i in range(self.model_combo.count())) != ggufs:
            self.model_combo.blockSignals(True)
            self.model_combo.clear()
            for g in ggufs:
                self.model_combo.addItem(g, g)
            idx = self.model_combo.findData(cur)
            if idx >= 0:
                self.model_combo.setCurrentIndex(idx)
            self.model_combo.blockSignals(False)

        # Discover mmproj files once per llms dir
        if not hasattr(self, '_mmproj_scanned'):
            self._mmproj_scanned = True
            llms_dir = Path(self.win.cfg.get('llms', '')).expanduser()
            if llms_dir.is_dir():
                for mp in sorted(llms_dir.rglob('*.gguf')):
                    if 'mmproj' in mp.name.lower() and self.mmproj_combo.findData(str(mp)) < 0:
                        self.mmproj_combo.addItem(mp.name, str(mp))

        # Sync active running load params once when model starts
        if active and not hasattr(self, '_synced_active'):
            self._synced_active = True
            self.eng_combo.setCurrentIndex(max(0, self.eng_combo.findData(active.get('engine', 'llama'))))
            self.back_combo.setCurrentIndex(max(0, self.back_combo.findData(active.get('backend', 'cuda'))))
            self.ctx_spin.setValue(int(active.get('ctx', 8192)))
            self.layers_spin.setValue(int(active.get('layers', -1)))
            self.kv_combo.setCurrentIndex(max(0, self.kv_combo.findData(active.get('kv', 'f16'))))
            self.fa_combo.setCurrentIndex(max(0, self.fa_combo.findData(active.get('flash', 'auto'))))
            self.batch_spin.setValue(int(active.get('batch', 512)))
            self.threads_spin.setValue(int(active.get('threads', 0)))

        self._update_hw_preview()
        self._update_token_estimate()

    def _current_load_dict(self):
        return {
            'engine': self.eng_combo.currentData() or 'llama',
            'backend': self.back_combo.currentData() or 'cuda',
            'ctx': self.ctx_spin.value(),
            'layers': 0 if self.back_combo.currentData() == 'cpu' else self.layers_spin.value(),
            'kv': self.kv_combo.currentData() or 'f16',
            'flash': self.fa_combo.currentData() or 'auto',
            'batch': self.batch_spin.value(),
            'threads': self.threads_spin.value(),
            'mmproj': self.mmproj_combo.currentData() or '',
        }

    def _update_hw_preview(self):
        if self._building:
            return
        name = self.model_combo.currentData() or ''
        load_d = self._current_load_dict()
        path = installed(self.root, 'chat').get(name, Path(self.win.cfg.get('llms', '')).expanduser() / name) if name else None
        if path and path.is_file():
            if str(path) not in self.model_meta_cache:
                meta = gguf_meta(path)
                meta['size_mib'] = round(path.stat().st_size / (1024 * 1024))
                self.model_meta_cache[str(path)] = meta
            m = self.model_meta_cache[str(path)]
            c_raw = m.get('ctx', 0)
            c_txt = f'{c_raw//1024}K' if c_raw >= 1024 else '?'
            self.gguf_info.setText(f"架构 {m.get('arch') or '未知'} · {m.get('layers', 0)} 层 · 原生上下文 {c_txt} · {m['size_mib']/1024:.2f} GiB")
            self.gguf_info.setToolTip(str(path))
            try:
                st = self.win.state or {}
                gstat = dict(st['gpu']) if st.get('gpu') else None
                # When reloading over an already-running GPU model, add back the VRAM it will release on stop
                if gstat and ('chat' in st.get('enabled', []) or (st.get('exclusive') and st.get('enabled'))):
                    gstat['free'] = max(gstat['free'], gstat['total'] - 1024)
                cp = chat_plan(self.win.cfg, path, Load(**load_d), gstat)
                self.plan_lbl.setText(f"显存调度：{cp['note']}（约占 {cp['vram']/1024:.1f} GiB 显存）")
            except Exception:
                self.plan_lbl.setText('')
        else:
            self.gguf_info.setText('请先在“扫描模型”或语言模型目录放入 GGUF 文件')
            self.plan_lbl.setText('')

        # Show exact CLI preview (active running cmd if running, else planned cmd)
        real_cmd = (self.win.state or {}).get('last_cmd', {}).get('chat')
        if real_cmd and 'chat' in (self.win.state or {}).get('enabled', []):
            self.cmd_preview.setPlainText(' '.join(real_cmd))
        else:
            if load_d['engine'] == 'llama':
                parts = ['llama-server', '--model', name or '<model.gguf>', '--ctx-size', str(load_d['ctx']),
                         '--batch-size', str(load_d['batch']), '--flash-attn', load_d['flash'], '--cache-type-k', load_d['kv'],
                         '--gpu-layers', str(load_d['layers'])]
                if load_d['threads']:
                    parts += ['--threads', str(load_d['threads'])]
            else:
                parts = ['koboldcpp', '--model', name or '<model.gguf>', '--contextsize', str(load_d['ctx']),
                         '--gpulayers', str(load_d['layers'])]
                if load_d['flash'] == 'on':
                    parts.append('--flashattention')
                if load_d['kv'] == 'q8_0':
                    parts += ['--quantkv', '1']
                elif load_d['kv'] == 'q4_0':
                    parts += ['--quantkv', '2']
            if load_d['mmproj']:
                parts += ['--mmproj', Path(load_d['mmproj']).name]
            self.cmd_preview.setPlainText(' '.join(parts))

    def _update_token_estimate(self, tps: float = 0.0):
        chars = len(self.sys_edit.toPlainText()) if hasattr(self, 'sys_edit') else 0
        if self.cur_session:
            chars += sum(len(m.get('content', '')) for m in self.cur_session.get('messages', []))
        est_tok = max(0, int(chars * 0.65))
        ctx = ((self.win.state or {}).get('active', {}).get('chat') or {}).get('ctx', self.ctx_spin.value())
        self.perf_lbl.setText(f'{est_tok} / {ctx} tok · {tps:.1f} t/s')

    def _toggle_model(self):
        on = 'chat' in (self.win.state or {}).get('enabled', [])
        if on:
            self.win.toggle_chat_from_pro(enable=False, asset='', load={})
        else:
            self.apply_and_reload()

    def apply_and_reload(self):
        asset = self.model_combo.currentData() or ''
        if not asset:
            self.hint_lbl.setText('请先选择一个 GGUF 语言模型')
            return
        self.win.toggle_chat_from_pro(enable=True, asset=asset, load=self._current_load_dict())

    def shutdown(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.worker.wait(2000)
