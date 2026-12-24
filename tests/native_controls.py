"""Headless UI and registry checks using synthetic metadata, no user data."""
from pathlib import Path
import os,sys,tempfile,struct,json
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
with tempfile.TemporaryDirectory() as tmp:
    os.environ['AIHUB_HOME']=tmp
    from enginekit import inventory,read,write,packages
    import desktop as d
    from PySide6.QtCore import Qt,QPoint
    from PySide6.QtTest import QTest
    def string(b):return struct.pack('<Q',len(b))+b
    p=Path(tmp)
    file=p/'models/test.gguf'
    file.write_bytes(b'GGUF'+struct.pack('<IQQ',3,0,2)+string(b'tokens')+struct.pack('<IIQ',9,8,1)+string(b'one')+string(b'general.architecture')+struct.pack('<I',8)+string(b'llama'))
    other=p/'models/unknown.gguf';other.touch()
    secret=p/'VoiceLibrary';secret.mkdir();(secret/'sample.gguf').touch()
    found=inventory([p],[])
    assert found[str(file)]['role']=='chat' and found[str(other)]['role']=='unknown' and len(found)==2
    assert all(len(a['sha'])==64 and a['url'].startswith('https://github.com/') for m in packages() for a in m['assets'])
    app=d.QApplication([])
    # Verify default empty-sidebar UX first
    empty_w=d.Main(True);assert not empty_w.plugs and not empty_w.empty_box.isHidden();empty_w.close()
    # Now populate cards to test inspector, drag-free navigation & preset isolation
    d.MACHINE.write_text(json.dumps({'cards':[
        {'id':'chat','kind':'chat','name':'KoboldCpp','tag':'本地对话'},
        {'id':'sd','kind':'sd','name':'SD.cpp','tag':'生图'},
        {'id':'image','kind':'image','name':'ComfyUI','tag':'工作流'},
    ]}))
    d.TOOLS.clear();d.TOOLS.update(d.prepare(d.config()))
    w=d.Main(True);w.show()
    calls=[]
    w.toggle=lambda *args:calls.append(args)
    plug=w.plugs['sd']
    QTest.mousePress(plug,Qt.LeftButton,pos=QPoint(42,34));QTest.mouseMove(plug,QPoint(120,34));QTest.mouseRelease(plug,Qt.LeftButton,pos=QPoint(120,34))
    assert not calls and w.kind=='sd'
    # Verify simple-mode draft preservation when opening & closing Chat Pro top-level tab
    w.select('chat')
    w.pages['chat'][2].setPlainText('不要丢失我预先输入的简单模式内容！')
    w.advanced()
    assert w.web is None and w.top_tabs.count()==2 and w.top_tabs.currentIndex()==1
    pro_tab=w.pro_tabs['chat']
    assert pro_tab.cur_session is not None and (p/'chats').is_dir() and (p/'personas').is_dir()
    w._close_pro_tab(1)
    assert w.top_tabs.count()==1 and w.pages['chat'][2].toPlainText()=='不要丢失我预先输入的简单模式内容！'
    # Verify built-in sd still supports native inspector & preset isolation
    w.select('sd');w.advanced()
    assert w.inspect.isVisible() and w.orig_btn.isHidden()
    inspector=w.inspect
    inspector.fields['steps'].setValue(30);inspector.sliders['cfg'].setValue(650)
    assert inspector.pick(1)['steps']==30 and inspector.pick(1)['cfg']==6.5
    inspector.find.setText('sampler')
    assert not inspector.rows['sampler'].isHidden() and inspector.rows['steps'].isHidden()
    d.QInputDialog.getText=lambda *args:('测试',True)
    inspector.save();inspector.reset();inspector.apply()
    assert inspector.pick(1)['steps']==30
    # Advanced external tool (ComfyUI): Pro mode button hidden, Native button visible
    w.select('image');assert w.more.isHidden() and not w.orig_btn.isHidden()
    w.close()
    print('OK • model metadata, top-level Chat Pro tab, draft preservation, dual-track buttons, preset isolation')
