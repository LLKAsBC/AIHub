"""Test external model management without touching installed AI software."""
import asyncio, json, os, shutil, sys, tempfile, threading, time, subprocess
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT=Path(__file__).resolve().parents[1]
EXT='ext_1a2b3c4d'
records=[dict(key='one',type='main',name='XL',base='sdxl'),dict(key='two',type='main',name='1.5',base='sd-1',hash='H2'),
         dict(key='style',type='lora',name='Color',base='sdxl',hash='H3'),
         dict(key='flux',type='main',name='Unsupported',base='flux',hash='H4')]
seen=[]
class Server(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,d,code=200):
        self.send_response(code)
        self.send_header('Content-Type','image/png' if isinstance(d,bytes) else 'application/json')
        self.end_headers()
        self.wfile.write(d if isinstance(d,bytes) else json.dumps(d).encode())
    def do_GET(self):
        if self.path=='/api/v2/models/':self.send({'models':records})
        elif self.path=='/api/v2/models/i/one':self.send(dict(records[0],hash='H1'))
        elif self.path=='/api/v1/queue/default/status':self.send({'queue':{'pending':0,'in_progress':0}})
        elif self.path.startswith('/api/v1/queue/default/i/'):
            self.send(dict(status='completed',session=dict(results={'x':dict(image=dict(image_name='sample.png'))})))
        elif self.path=='/api/v1/images/i/sample.png/full':self.send(b'mock-image')
        elif self.path=='/v1/models':self.send({'data':[{'id':'local-a'},{'id':'local-b'}]})
        else:self.send({},404)
    def do_POST(self):
        row=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path=='/api/v1/queue/default/enqueue_batch':
            graph=row['batch']['graph']
            seen.append(graph)
            time.sleep(.35)
            self.send(dict(item_ids=[len(seen)]))
        elif self.path=='/v1/chat/completions':
            self.send({'choices':[{'message':{'content':'served by '+row['model']}}]})
        else:self.send({},404)

async def mcp_test(tmp):
    spec=StdioServerParameters(command=sys.executable,args=[str(tmp/'bridge.py')])
    async with stdio_client(spec) as (r,w),ClientSession(r,w) as client:
        await client.initialize()
        async def call(name,**args):
            v=await client.call_tool(name,args)
            assert not v.isError,v
            return json.loads(v.content[0].text)
        iv=await call('service_models',service='invoke')
        assert [m['id'] for m in iv['models']]==['one','two']
        assert 'error' in await call('service_models',service='../toggle')
        assert 'error' in await call('ask_service',service=EXT,model_id='other',text='hello')
        assert 'error' in await call('invoke_image',model_id='two',lora_id='style',prompt='invalid')
        a=await call('invoke_image',model_id='one',lora_id='style',prompt='forest',seed=108)
        b=await call('invoke_image',model_id='two',prompt='water',width=512,height=512)
        c=await call('ask_service',service=EXT,model_id='local-b',text='hello')
        for key,result in [(a,b'mock-image'),(b,b'mock-image'),(c,b'served by local-b')]:
            for _ in range(60):
                status=await call('job_status',job_id=key['id'])
                assert status['state']!='failed',status
                if status['state']=='done':
                    assert Path(status['output']).read_bytes()==result
                    break
                await asyncio.sleep(.1)
            else:raise AssertionError('timeout')
        assert len(seen)==2
        x,y=(g['nodes'] for g in seen)
        assert x['positive']['prompt']=='forest' and x['loader']['model']['hash']=='H1' and x['noise']['seed']==108
        assert x['style']['type']=='sdxl_lora_loader' and x['style']['lora']['key']=='style'
        assert y['positive']['prompt']=='water' and 'style' not in y and y['loader']['type']=='main_model_loader'
        assert y['loader']['model']['key']=='two' and y['noise']['height']==512
        assert any(e['source']['field']=='clip2' for e in seen[0]['edges'])
        assert not any(e['source']['field']=='clip2' for e in seen[1]['edges'])
        print('OK · SDXL, LoRA, SD1.5, model snapshots, text model, unknown models blocked')

def main():
    with tempfile.TemporaryDirectory() as tmp,ThreadingHTTPServer(('127.0.0.1',0),Server) as inv,ThreadingHTTPServer(('127.0.0.1',0),Server) as chat:
        tmp=Path(tmp)
        for f in ('devices.py','profiles.py','providers.py','enginekit.py','params.py','hub.py','bridge.py','workflows.py','image_graph.py','settings.toml'):
            shutil.copy(ROOT/f,tmp/f)
        for server in (inv,chat):threading.Thread(target=server.serve_forever,daemon=True).start()
        cfg=dict(invoke_port=inv.server_port,
                 cards=[dict(id='invoke',kind='invoke',name='InvokeAI',tag='画布生图'),
                        dict(id=EXT,kind='openai',name='Local demo',tag='本地对话',port=chat.server_port,budget=2)],
                 extra=[dict(name='Local demo',port=chat.server_port,id=EXT,budget=2,protocol='openai')],
                 llms=str(tmp),exclusive=False,require_gpu_stats=False,ram_min=1,margin=1,v_invoke=2)
        (tmp/'machine.json').write_text(json.dumps(cfg))
        proc=subprocess.Popen([sys.executable,'hub.py'],cwd=tmp)
        try:
            with httpx.Client(base_url='http://127.0.0.1:8766',trust_env=False) as client:
                for _ in range(120):
                    assert proc.poll() is None
                    try:
                        if (tmp/'.session').exists() and client.get('/').status_code==404:break
                    except httpx.HTTPError:pass
                    time.sleep(.1)
                else:raise AssertionError('startup timeout')
                client.headers.update({'x-hub':(tmp/'.session').read_text()})
                for k in ('invoke',EXT):
                    r=client.post('/api/toggle',json=dict(kind=k,enable=True))
                    assert r.is_success,r.text
                assert not client.get('/api/status').json()['owned']
                asyncio.run(mcp_test(tmp))
                for k in ('invoke',EXT):
                    client.post('/api/toggle',json=dict(kind=k,enable=False,confirm=True)).raise_for_status()
                    assert client.get('/api/providers/'+k).is_success
                print('OK · external services survive disconnection')
        finally:
            proc.terminate();proc.wait(15)
            inv.shutdown();chat.shutdown()
if __name__=='__main__':main()
