"""Run with .venv/bin/python tests/check.py. No GPU, model, or internet needed."""
import asyncio, contextlib, json, os, shutil, sys, tempfile, threading, time, uuid, subprocess
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
ROOT=Path(__file__).resolve().parents[1]
PID=str(uuid.uuid4())
class Mock(BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def send(self,obj):
        self.send_response(200)
        self.send_header('content-type','image/png' if isinstance(obj,bytes) else 'application/json')
        self.end_headers()
        self.wfile.write(obj if isinstance(obj,bytes) else json.dumps(obj).encode())
    def do_GET(self):
        if self.path=='/models/checkpoints': self.send(['ckpt.safetensors'])
        elif self.path=='/models/loras': self.send(['look.safetensors'])
        elif self.path=='/queue':
            self.send({'queue_pending':[],'queue_running':[]})
        elif self.path=='/history/'+PID:
            self.send({PID:{'outputs':{'3':{'images':[{'type':'output','filename':'ok.png'}]}}}})
        elif self.path.startswith('/view?'):
            self.send(b'fake-image')
        else:
            self.send_error(404)
    def do_POST(self):
        data=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path=='/free':
            self.send({'ok':True});return
        assert self.path=='/prompt' and data['prompt']['2']['inputs']['text']=='test image'
        if data['prompt']['2']['inputs']['text']=='test image' and data['prompt']['4']['inputs'].get('ckpt_name'):
            assert data['prompt']['4']['inputs']['ckpt_name']=='ckpt.safetensors'
            assert data['prompt']['5']['inputs']['strength_model']==0.55
        self.send({'prompt_id':PID})

async def test_mcp(folder):
    spec=StdioServerParameters(command=sys.executable,args=[str(folder/'bridge.py')])
    async with stdio_client(spec) as (r,w),ClientSession(r,w) as c:
        await c.initialize()
        assert len((await c.list_tools()).tools)==9
        async def tool(name,**args):
            result=await c.call_tool(name,args)
            assert not result.isError,result
            return json.loads(result.content[0].text)
        st=await tool('hub_status')
        assert st['busy']==0 and st['cli'] and st['voices']==['test.wav'],st
        assert 'error' in await tool('submit_image',workflow='../secret.json',prompt='x')
        assert 'error' in await tool('submit_speech',mode='base',text='x',reference_wav='../test.wav')
        a=await tool('submit_speech',mode='base',text='新台词',reference_wav='test.wav',description_or_transcript='原文')
        b=await tool('submit_speech',mode='design',text='台词',description_or_transcript='低沉男声')
        d=await tool('submit_image',workflow='sample.json',prompt='test image')
        e=await tool('submit_image',workflow='sample.json',prompt='test image')
        assert (await tool('cancel_waiting',job_id=e['id']))['state']=='cancelled'
        for task in (a,b,d):
            for _ in range(100):
                item=await tool('job_status',job_id=task['id'])
                assert item['state']!='failed',item
                if item['state']=='done':
                    assert Path(item['output']).read_bytes() in (b'fake-image',b'0'*48)
                    break
                await asyncio.sleep(.1)
            else: raise AssertionError('timeout')
        print('OK · 9 MCP tools / two speech modes / image / path validation / cancellation')

def main():
    with tempfile.TemporaryDirectory() as tmp,ThreadingHTTPServer(('127.0.0.1',0),Mock) as srv:
        path=Path(tmp)
        for f in ['bridge.py','enginekit.py','params.py','hub.py','devices.py','providers.py','profiles.py','workflows.py','image_graph.py']:
            shutil.copy(ROOT/f,path/f)
        for d in ['workflows','voices','models']:
            (path/d).mkdir()
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        (path/'settings.toml').write_text(f'comfy_port={srv.server_port}\naudio_cli="./fake"\nbackend="cpu"\nbase=""\ndesign=""\nmodels="models"\nvoices="voices"\nworkflows="workflows"\nmin_free_mib=0\nrequire_gpu_stats=false\n')
        import socket
        with socket.socket() as sock:
            sock.bind(('127.0.0.1',0))
            kport=sock.getsockname()[1]
        (path/'machine.json').write_text(json.dumps(dict(enable_ref=True,kport=kport,ctx=4096,kobold=str(path/'kobold'),llms=str(path/'models'),exclusive=False,v_chat=0,margin=10,ram_min=1,v_image=1,v_base=1,v_design=1,comfy_main='',comfy_python='')))
        (path/'kobold').write_text(f"""#!{sys.executable}
from http.server import HTTPServer,BaseHTTPRequestHandler
import sys,json
assert sys.argv[sys.argv.index('--host')+1]=='127.0.0.1'
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(result=sys.argv[sys.argv.index('--model')+1])).encode())
    def do_POST(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(dict(choices=[dict(message=dict(content='OK'))])).encode())
HTTPServer(('127.0.0.1',{kport}),H).serve_forever()
""")
        (path/'kobold').chmod(0o700)
        for fn in ['a.gguf','b.gguf']:(path/'models'/fn).touch()
        (path/'fake').write_text(f'''#!{sys.executable}
import sys,time,pathlib
args=sys.argv
if 'vdes' in args: assert '--instruct' in args
else: assert '--voice-ref' in args and '--reference-text' in args
time.sleep(.6)
pathlib.Path(args[args.index('--out')+1]).write_bytes(b'0'*48)
''')
        (path/'fake').chmod(0o700)
        (path/'voices/test.wav').touch()
        for k in ('Base','VoiceDesign'):
            (path/f'models/qwen3-tts-12hz-1.7b-{k}-q8_0_v2.gguf').touch()
        graph={'2':{'class_type':'CLIPTextEncode','inputs':{'text':'{{prompt}}'}},'3':{'class_type':'SaveImage','inputs':{}}}
        graph.update({'4':{'class_type':'CheckpointLoaderSimple','inputs':{}},'5':{'class_type':'LoraLoader','inputs':{'strength_model':1.0}}})
        (path/'workflows/sample.json').write_text(json.dumps(graph))
        proc=subprocess.Popen([sys.executable,'hub.py'],cwd=tmp,env={**os.environ,'AIHUB_NO_BROWSER':'1'})
        try:
            with httpx.Client(base_url='http://127.0.0.1:8766',trust_env=False) as client:
                for _ in range(90):
                    assert proc.poll() is None
                    try:
                        if (path/'.session').exists() and client.get('/').status_code==404:break
                    except httpx.HTTPError:pass
                    time.sleep(.1)
                else:raise AssertionError('start failed')
                key=(path/'.session').read_text()
                assert key not in client.get('/').text
                assert client.get('/api/status').status_code==403
                assert client.get('/api/status',headers={'x-hub':key,'origin':'https://example.org'}).status_code==403
                assert client.get('/api/status',headers={'x-hub':key,'host':'example.org'}).status_code==403
                client.headers.update({'x-hub':key})
                def toggle(k,asset='',enable=True):
                    r=client.post('/api/toggle',json=dict(kind=k,asset=asset,enable=enable,confirm=True))
                    assert r.status_code==200,r.text
                assert client.post('/api/jobs',json=dict(kind='chat',text='x')).status_code==409
                toggle('chat','a.gguf')
                toggle('chat','b.gguf')
                assert (path/'.last-gguf').read_text()=='b.gguf'
                assert client.get('/api/status').json()['current']=='b.gguf'
                def complete(data):
                    uid=client.post('/api/jobs',json=data).json()['id']
                    for _ in range(80):
                        r=client.get('/api/jobs/'+uid).json()
                        if r['state']=='done':return Path(r['output'])
                        assert r['state']!='failed',r
                        time.sleep(.1)
                    raise AssertionError('timeout')
                assert complete(dict(kind='chat',text='x')).read_text()=='OK'
                toggle('chat',enable=False)
                for k in ('base','image','design'):toggle(k)
                client.post('/api/catalog',json={}).raise_for_status()
                assert complete(dict(kind='image',asset='sample.json',text='test image',checkpoint='ckpt.safetensors',lora='look.safetensors',strength=.55)).read_bytes()==b'fake-image'
                print('OK · GGUF switch / process start-stop / single prompt / checkpoint + LoRA')
                asyncio.run(test_mcp(path))
                toggle('image',enable=False)
                assert client.get('/api/status').json()['busy']==0
                assert client.get('/api/status',headers={'x-hub':key}).json()['jobs'][0]['state']=='cancelled'
                print('OK · desktop service queue / local origin and session checks')
        finally:
            proc.terminate()
            proc.wait(10)
            srv.shutdown()
def resources():
    sys.path.insert(0,str(ROOT))
    from devices import permit,Manager
    cfg=dict(enable_ref=True,kport=5001,ram_min=1500,margin=512,require_gpu_stats=True,min_free_mib=0,llms='',exclusive=True,v_base=1000,v_design=1000)
    for gpu,free in [(None,9000),({'free':1001},9000),({'free':3500},1000)]:
        try: permit(cfg,gpu,free,1000)
        except ValueError:pass
        else:raise AssertionError('failed to block')
    permit(cfg,dict(free=1512),1500,1000)
    async def swap():
        with tempfile.TemporaryDirectory() as tmp:
            m=Manager(Path(tmp),cfg,lambda:dict(total=8192,free=8000),None,{})
            await m.activate('base',True,'',False,True)
            try:await m.activate('design',True,'',False,True)
            except ValueError:pass
            else:raise AssertionError('missing confirmation')
            await m.activate('design',True,'',True,True)
            assert m.on=={'design'}
    asyncio.run(swap())
    print('OK · memory threshold / missing GPU / exclusive switching')
if __name__=='__main__':
    resources()
    main()
