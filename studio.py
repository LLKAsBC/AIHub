"""Isolated, on-demand Qt WebEngine panel for a single chosen loopback service."""
from pathlib import Path
from urllib.parse import urlsplit
import re

def home(port):
    if type(port)!=int or port==8766 or not 1024<=port<=65535:raise ValueError('请填写 1024 至 65535 的本机服务端口，8766 为 AIHub 保留。')
    return f'http://127.0.0.1:{port}/'

def permitted(url,port,top=False):
    try:
        parts=urlsplit(url)
        if not top and parts.scheme in ('blob','data','about'):return True
        if parts.scheme not in (('http',) if top else ('http','ws')):return False
        return parts.hostname in ('127.0.0.1','localhost') and parts.port==port and parts.username is None and parts.password is None
    except ValueError:return False

def make_view(parent,port,status):
    from PySide6.QtCore import QUrl
    from PySide6.QtWebEngineCore import (QWebEngineProfile,QWebEnginePage,QWebEngineSettings,
                                         QWebEngineUrlRequestInterceptor)
    from PySide6.QtWebEngineWidgets import QWebEngineView
    from PySide6.QtWidgets import QFileDialog
    class Guard(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self,info):
            if not permitted(info.requestUrl().toString(),port):
                info.block(True)
    class Page(QWebEnginePage):
        def acceptNavigationRequest(self,url,nav_type,main):
            if main and url.toString()=='about:blank':return True
            return permitted(url.toString(),port,top=main)
        def createWindow(self,kind):
            return None
    view=QWebEngineView(parent)
    profile=QWebEngineProfile(parent)
    guard=Guard(profile)
    profile.setUrlRequestInterceptor(guard)
    page=Page(profile,view)
    view.setPage(page)
    view.profile_ref=profile
    view.guard_ref=guard
    view.page_ref=page
    view.destroyed.connect(profile.deleteLater)
    def download(req):
        suggested=Path(req.suggestedFileName()).name or 'result'
        target=QFileDialog.getSaveFileName(view,'保存原界面导出的文件',str(Path.home()/suggested))[0]
        if not target:
            req.cancel();return
        path=Path(target)
        req.setDownloadDirectory(str(path.parent));req.setDownloadFileName(path.name);req.accept()
    profile.downloadRequested.connect(download)
    attrs=QWebEngineSettings.WebAttribute
    for name in ('JavascriptCanOpenWindows','LocalContentCanAccessFileUrls','LocalContentCanAccessRemoteUrls',
                 'JavascriptCanAccessClipboard','AllowRunningInsecureContent','DnsPrefetchEnabled'):
        if hasattr(attrs,name):page.settings().setAttribute(getattr(attrs,name),False)
    view.loadStarted.connect(lambda:status('正在连接…'))
    view.loadFinished.connect(lambda ok:status('已载入本机页面' if ok else '加载失败，请确认服务已启动、端口正确，再点刷新。'))
    view.load(QUrl(home(port)))
    return view


def make_window(name,port,style=''):
    """Standalone secondary window hosting a single loopback WebEngine view.

    Keeping WebEngine in its own top-level window prevents Wayland/OpenGL surface
    recreation (black flash) in the main AIHub window and frees Chromium RAM on close.
    """
    from PySide6.QtCore import Qt,QUrl
    from PySide6.QtGui import QDesktopServices
    from PySide6.QtWidgets import QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QComboBox,QMessageBox

    class WebWindow(QWidget):
        def __init__(self):
            super().__init__()
            self.port=port
            self.setWindowTitle(f'AIHub 原生界面 · {name} (127.0.0.1:{port})')
            self.resize(1360,860)
            if style:self.setStyleSheet(style)
            v=QVBoxLayout(self);v.setContentsMargins(8,6,8,6);v.setSpacing(6)
            bar=QHBoxLayout();bar.setSpacing(8)
            title=QLabel(f'{name}  ·  127.0.0.1:{port}');title.setObjectName('bold')
            self.state_lbl=QLabel('正在连接…');self.state_lbl.setObjectName('tag')
            self.level=QComboBox();self.level.addItems(['75%','85%','100%','110%','125%','150%']);self.level.setCurrentIndex(2)
            btn_reload=QPushButton('刷新');btn_reload.setCursor(Qt.PointingHandCursor)
            btn_ext=QPushButton('系统浏览器打开');btn_ext.setCursor(Qt.PointingHandCursor)
            btn_close=QPushButton('关闭释放内存');btn_close.setCursor(Qt.PointingHandCursor)
            bar.addWidget(title);bar.addWidget(self.state_lbl);bar.addStretch()
            bar.addWidget(self.level);bar.addWidget(btn_reload);bar.addWidget(btn_ext);bar.addWidget(btn_close)
            v.addLayout(bar)
            self.view=None
            try:
                self.view=make_view(self,port,self.state_lbl.setText)
                v.addWidget(self.view,1)
            except Exception as e:
                err=QLabel('无法加载 Qt WebEngine：'+str(e)[:160]);err.setWordWrap(True);err.setObjectName('tag')
                v.addWidget(err,1)
            self.level.currentTextChanged.connect(self._zoom)
            btn_reload.clicked.connect(lambda:self.view.reload() if self.view else None)
            btn_ext.clicked.connect(lambda:QDesktopServices.openUrl(QUrl(home(port))))
            btn_close.clicked.connect(self.close)

        def _zoom(self,txt):
            if self.view:
                self.view.setZoomFactor(int(txt[:-1])/100)

        def closeEvent(self,event):
            if self.view is not None:
                v=self.view;self.view=None
                v.stop();v.setParent(None);v.deleteLater()
            event.accept()

    return WebWindow()
