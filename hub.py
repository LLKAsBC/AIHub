"""AIHub local workstation. Single uvicorn process, one shared GPU queue."""
import asyncio, contextlib, json, os, secrets, shutil, subprocess, sys, time, tomllib, uuid
from pathlib import Path
import httpx
from devices import Manager,ram,hardware_profile,catalog as language_models,NAMES
from enginekit import user_dir,binary,external_env,installed,WIN
from params import Load,Inference
from workflows import load_api_graph,inspect_workflow,summarize_workflows,apply_workflow
from image_graph import scan_image_catalog,build_pro_graph
from filelock import FileLock
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field, ConfigDict
from typing import Literal

ROOT = user_dir()
CFG = tomllib.loads((ROOT/'settings.toml').read_text('utf-8'))
if (ROOT/'machine.json').is_file():
    CFG.update(json.loads((ROOT/'machine.json').read_text('utf-8')))
assert CFG['kport'] not in (8766,CFG['comfy_port'])
HOST = '127.0.0.1:8766'
ORIGIN = 'http://' + HOST
PORT = int(CFG['comfy_port'])
assert 0 < PORT <= 65535 and PORT != 8766
COMFY = f'http://127.0.0.1:{PORT}'
OUT = ROOT/'output'
OUT.mkdir(exist_ok=True)
TOKEN = secrets.token_hex(32)
KEYFILE = ROOT/'.session'
JOBS, PLANS = {}, {}
Q = asyncio.Queue(maxsize=32)
KIND = str
class Task(BaseModel):
    model_config = ConfigDict(extra='forbid',str_strip_whitespace=True)
    kind: KIND
    text: str = Field(min_length=1,max_length=200000)
    asset: str = Field(default='',max_length=1024)
    options: Inference|None=None
    system: str=Field('',max_length=32000)
    history: list[str]=Field(default_factory=list,max_length=200)
    checkpoint: str = Field(default='',max_length=500)
    lora: str = Field(default='',max_length=500)
    width: int = Field(default=1024,ge=256,le=1536)
    height: int = Field(default=1024,ge=256,le=1536)
    steps: int = Field(default=25,ge=1,le=100)
    cfg_scale: float = Field(default=6.0,ge=0.1,le=30)
    seed: int = Field(default=-1,ge=-1,le=4294967295)
    strength: float = Field(default=0.8,ge=-2,le=2)
    detail: str = Field(default='',max_length=1200)
    image_path: str = Field(default='',max_length=1024)

def directory(key):
    return (ROOT/Path(CFG[key]).expanduser()).resolve()

def files(key,extension):
    folder = directory(key)
    return {p.name:p for p in sorted(folder.glob('*')) if p.suffix.lower()==extension
            and p.is_file() and not p.is_symlink() and not p.name.startswith(('.', '-'))}

def model(kind):
    if CFG[kind]:
        f=directory(kind)
        if f.is_file() and f.suffix.lower()=='.gguf':
            return f
        return None
    label='base' if kind=='base' else 'voicedesign'
    for f in files('models','.gguf').values():
        n=f.name.lower().replace('-','').replace('_','')
        if 'qwen3tts' in n and label in n:
            return f

def cli():
    return binary(ROOT,CFG,'audio')

def gpu():
    try:
        kw={'creationflags':subprocess.CREATE_NO_WINDOW} if WIN else {}
        p=subprocess.run(['nvidia-smi','-i','0','--query-gpu=name,memory.used,memory.total,memory.free,utilization.gpu',
                          '--format=csv,noheader,nounits'],capture_output=True,timeout=3,check=True,text=True,**kw)
        name,used,total,free,load=p.stdout.strip().split(',')
        return dict(name=name,used=int(used),total=int(total),free=int(free),load=int(load))
    except (OSError,subprocess.SubprocessError,ValueError):
        return None

async def get_comfy(path,timeout=3):
    async with httpx.AsyncClient(trust_env=False,timeout=timeout) as client:
        r=await client.get(COMFY+path)
        r.raise_for_status()
        return r.json()

async def comfy_status():
    try:
        x=await get_comfy('/queue',1.5)
        return len(x['queue_running'])+len(x['queue_pending'])
    except (httpx.HTTPError,ValueError,KeyError,TypeError):
        return None

mgr=Manager(ROOT,CFG,gpu,comfy_status,PLANS)
choices={'checkpoints':[],'loras':[]}
def workflow(asset,text,detail='',checkpoint='',lora='',strength=0.8,uploaded_image='',options=None):
    f=files('workflows','.json').get(asset)
    if not f:
        raise ValueError('请在 workflows 里放入小于 4 MB 的 ComfyUI API 格式工作流。')
    graph=load_api_graph(f)
    return apply_workflow(graph,text=text,detail=detail,checkpoint=checkpoint,lora=lora,
                          strength=strength,uploaded_image=uploaded_image,options=options,choices=choices)

def plan(t):
    if any('\x00' in v for v in (t.text,t.asset,t.detail,t.image_path)):
        raise ValueError('输入中包含空字符。')
    if t.kind in mgr.providers:
        return mgr.providers[t.kind].plan(t)
    if t.kind=='image':
        img_file=None
        if t.image_path:
            p=Path(t.image_path).expanduser().resolve()
            if not p.is_file() or p.suffix.lower() not in ('.png','.jpg','.jpeg','.webp'):
                raise ValueError('参考图不存在或格式不受支持（仅支持 PNG/JPG/WEBP）。')
            if p.stat().st_size>50_000_000:
                raise ValueError('参考图超过 50 MB 限制。')
            img_file=p
        graph=workflow(t.asset,t.text,detail=t.detail,checkpoint=t.checkpoint,lora=t.lora,
                       strength=t.strength,uploaded_image=img_file.name if img_file else '',options=t.options)
        return dict(graph=graph,image_file=str(img_file) if img_file else '')
    if t.kind=='chat':
        opt=mgr.active['chat']
        max_chars=max(60000,opt.ctx*4)
        if len(t.history)%2 or sum(map(len,t.history))>max_chars:raise ValueError('历史过长或不完整，请清空对话或增大上下文容量。')
        messages=[dict(role='system',content=t.system)] if t.system else []
        messages.extend(dict(role='assistant' if i%2 else 'user',content=v) for i,v in enumerate(t.history))
        messages.append(dict(role='user',content=t.text))
        opts=t.options.sampling() if t.options else {'max_tokens':min(768,opt.ctx//2)}
        if opts['max_tokens']>=opt.ctx:raise ValueError('输出长度必须小于启动时的上下文容量。')
        body=dict(messages=messages,stream=False,**opts)
        if opt.engine=='kobold':body['model']='koboldcpp'
        return body
    if t.kind=='sd':
        o=t.options or Inference()
        if t.text.startswith('-') or t.detail.startswith('-'):raise ValueError('提示词不能以短横线开头。')
        cmd=[mgr.engines['sd'],'-m',str(mgr.started['sd']),'-p',t.text,'-W',str(o.width),'-H',str(o.height),
             '--steps',str(o.steps),'--cfg-scale',str(o.cfg),'--sampling-method',o.sampler,'--seed',str(o.seed)]
        rec_sd=hardware_profile(gpu(),ram()[1])['sd']
        if rec_sd.get('vae_tiling'):cmd.append('--vae-tiling')
        if rec_sd.get('offload_to_cpu'):cmd.append('--offload-to-cpu')
        if t.detail:cmd+=['-n',t.detail]
        return cmd
    prog=mgr.engines.get(t.kind) or cli()
    weight=mgr.started.get(t.kind) or model(t.kind)
    if not prog or not weight:
        raise ValueError('请在 settings.toml 配置 audio_cli 和相应的 GGUF 模型。')
    if t.text.startswith('-') or t.detail.startswith('-'):
        raise ValueError('为避免与命令选项混淆，文本请勿以短横线开头。')
    cmd=[prog,'--family','qwen3_tts','--model',str(weight),'--backend',mgr.active[t.kind].backend,'--text',t.text]
    if t.options and t.options.language:cmd+=['--language',t.options.language]
    if t.options and t.options.chunk:cmd+=['--text-chunk-size',str(t.options.chunk)]
    if t.kind=='design':
        if not t.detail:
            raise ValueError('请填写声线描述。')
        return cmd+['--task','vdes','--instruct',t.detail]
    ref=files('voices','.wav').get(t.asset)
    if not ref:
        raise ValueError('请先把参考 WAV 放入 voices 文件夹。')
    extra=['--reference-text',t.detail] if t.detail else ['--request-option','x_vector_only_mode=true']
    return cmd+['--task','tts','--voice-ref',str(ref)]+extra

async def render_audio(uid,cmd):
    sd=JOBS[uid]['kind']=='sd'
    dst=OUT/(uid+('.png' if sd else '.wav'))
    log=OUT/(uid+'.log')
    with log.open('wb') as err:
        kw={'creationflags':subprocess.CREATE_NO_WINDOW} if WIN else {}
        proc=await asyncio.create_subprocess_exec(*cmd,'-o' if sd else '--out',str(dst),cwd=ROOT,env=external_env(cmd[0]),
                                                 stdout=err,stderr=subprocess.STDOUT,**kw)
        try:
            await asyncio.wait_for(proc.wait(),1800)
        finally:
            if proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                await proc.wait()
    if proc.returncode or not dst.is_file() or dst.stat().st_size<44:
        raise ValueError(('SD.cpp 没有生成图片' if sd else 'audio.cpp 没有生成 WAV')+'，请查看 output/'+log.name)
    log.unlink(missing_ok=True)
    return dst.name

async def render_image(uid,spec):
    graph=spec['graph'] if isinstance(spec,dict) and 'graph' in spec else spec
    image_file=spec.get('image_file','') if isinstance(spec,dict) else ''
    meta=spec.get('meta') if isinstance(spec,dict) else None
    async with httpx.AsyncClient(trust_env=False,timeout=30) as client:
        if image_file:
            p=Path(image_file)
            up=await client.post(COMFY+'/upload/image',files={'image':(p.name,p.read_bytes())},data={'overwrite':'true'})
            if up.status_code!=200:
                raise ValueError('参考图上传至 ComfyUI 失败。HTTP '+str(up.status_code))
            up_data=up.json()
            remote_name=(up_data.get('subfolder','')+'/' if up_data.get('subfolder') else '')+up_data.get('name',p.name)
            for node in graph.values():
                if node.get('class_type')=='LoadImage':
                    node['inputs']['image']=remote_name
        r=await client.post(COMFY+'/prompt',json={'prompt':graph,'client_id':uid})
        if r.status_code!=200:
            raise ValueError('ComfyUI 未接受工作流，请检查模型与节点。HTTP '+str(r.status_code))
        pid=str(uuid.UUID(r.json()['prompt_id']))
        JOBS[uid].update(remote=pid,message='已交给 ComfyUI')
        for _ in range(1800):
            await asyncio.sleep(1)
            row=(await get_comfy('/history/'+pid,10)).get(pid)
            if not row:
                continue
            if row.get('status',{}).get('status_str')=='error':
                raise ValueError('工作流执行失败，请查看 ComfyUI 控制台。')
            for node in row.get('outputs',{}).values():
                for item in node.get('images',[]):
                    if item.get('type','output')!='output':
                        continue
                    ext=Path(item['filename']).suffix.lower()
                    if ext not in ('.png','.jpg','.jpeg','.webp'):
                        continue
                    r=await client.get(COMFY+'/view',params={k:item.get(k,'') for k in ('filename','subfolder','type')},timeout=60)
                    r.raise_for_status()
                    ctype=r.headers.get('content-type','').lower()
                    if not ctype.startswith('image/'):
                        raise ValueError('返回内容不是图片。')
                    (OUT/(uid+ext)).write_bytes(r.content)
                    if isinstance(meta,dict):
                        with contextlib.suppress(OSError):
                            (OUT/(uid+'.meta.json')).write_text(json.dumps(meta,ensure_ascii=False,indent=2),'utf-8')
                    if ram()[1]<=20480:
                        with contextlib.suppress(httpx.HTTPError):
                            await client.post(COMFY+'/free',json={'unload_models':True,'free_memory':True},timeout=5)
                    return uid+ext
            raise ValueError('没有可用成品。请检查 SaveImage 节点。')
    raise ValueError('查询超时。请在 ComfyUI 核对，不会自动重新提交。')

async def gate(j):
    for _ in range(100):
        if j['state']=='cancelled':
            return False
        busy,stat=await asyncio.gather(comfy_status(),asyncio.to_thread(gpu))
        if j['state']=='cancelled':
            return False
        if j['kind']=='image' and busy is None:
            raise ValueError('未连接到 ComfyUI，请先启动 ComfyUI 或在设置中配置其 Python 与 main.py。')
        inv_busy=0
        if 'invoke' in mgr.on:
            try:inv_busy=await mgr.providers['invoke'].pending()
            except (httpx.HTTPError,ValueError,TypeError):
                if j['kind']=='invoke':
                    raise ValueError('InvokeAI 队列无法读取，请检查本机服务。')
        if j['state']=='cancelled':return False
        if busy or inv_busy:
            j['message']='等待 ComfyUI 空闲' if busy else '等待 InvokeAI 空闲'
        elif not mgr.cpu(j['kind']) and not stat and (CFG['require_gpu_stats'] or CFG['min_free_mib']>0):
            raise ValueError('无法读取显存，已暂停提交。请检查 nvidia-smi 或设置。')
        elif ram()[0] is None or ram()[0]<CFG['ram_min']:
            j['message']='等待系统内存'
        elif not mgr.cpu(j['kind']) and stat and stat['free']<max(CFG['min_free_mib'],CFG['margin']+(0 if j['kind']=='chat' else mgr.budget(j['kind']))):
            j['message']='等待释放显存'
        else:
            return True
        await asyncio.sleep(3)
    raise ValueError('等待资源超过五分钟，请检查其他程序或显存门槛。')

async def worker():
    while True:
        uid=await Q.get()
        try:
            j=JOBS[uid]
            if not await gate(j):
                continue
            j.update(state='running',message='正在生成')
            if j['kind'] not in mgr.on:
                raise ValueError('工具已断开，请重新启用。')
            func=render_image if j['kind']=='image' else mgr.generate if j['kind']=='chat' else render_audio
            if j['kind'] in mgr.providers:
                name=await mgr.providers[j['kind']].run(uid,j,PLANS[uid],OUT)
            else:
                name=await func(uid,PLANS[uid])
            j.update(state='done',message='已完成',file=name)
        except Exception as exc:
            if j['state']!='cancelled':
                msg=str(exc)[:220] if isinstance(exc,ValueError) else type(exc).__name__+'，请核对服务和配置'
                if j.get('remote'):
                    msg+=' · 请在 '+mgr.names[j['kind']]+' 核对编号 '+j['remote']
                j.update(state='failed',message=msg)
        finally:
            PLANS.pop(uid,None)
            Q.task_done()

@contextlib.asynccontextmanager
async def lifespan(app):
    with FileLock(str(ROOT/'.lock'),timeout=5):
        if KEYFILE.is_symlink():
            raise RuntimeError('session 路径异常')
        KEYFILE.unlink(missing_ok=True)
        with KEYFILE.open('x') as f:
            os.chmod(KEYFILE,0o600)
            f.write(TOKEN)
        task=asyncio.create_task(worker())
        try:
            yield
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            for k in list(mgr.procs):
                with contextlib.suppress(ValueError):
                    await mgr.stop(k)
            KEYFILE.unlink(missing_ok=True)

app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
@app.middleware('http')
async def local(request:Request, call_next):
    h=request.headers
    if h.get('host')!=HOST or h.get('origin',ORIGIN)!=ORIGIN or h.get('sec-fetch-site','none') not in ('same-origin','none'):
        return PlainTextResponse('拒绝外部访问',403)
    if request.url.path.startswith('/api/') and not secrets.compare_digest(h.get('x-hub','').encode(),TOKEN.encode()):
        return PlainTextResponse('请刷新页面',403)
    r=await call_next(request)
    r.headers['Cache-Control']='no-store'
    r.headers['X-Content-Type-Options']='nosniff'
    r.headers['Content-Security-Policy']="default-src 'self'; frame-ancestors 'none'; style-src 'self' 'unsafe-inline'; base-uri 'none'; object-src 'none'"
    return r

class Toggle(BaseModel):
    kind: KIND
    enable: bool
    asset: str=''
    confirm: bool=False
    load: Load|None=None

@app.post('/api/toggle')
async def toggle(t:Toggle):
    if t.kind not in mgr.names:raise HTTPException(409,'此工具未启用或已隐藏。')
    try:
        await mgr.activate(t.kind,t.enable,t.asset,t.confirm,
                           bool(cli() and model(t.kind)) if t.kind in ('base','design') else True,t.load)
    except (ValueError,OSError,httpx.HTTPError) as e:
        raise HTTPException(400,str(e))
    return dict(enabled=sorted(mgr.on))

@app.post('/api/catalog')
async def catalog():
    mgr.catalog=await asyncio.to_thread(language_models,ROOT,CFG)
    for k in choices:
        try:
            info=await get_comfy('/models/'+k)
            choices[k]=[x for x in info if isinstance(x,str)] if isinstance(info,list) else []
        except (httpx.HTTPError,ValueError):
            choices[k]=[]
    return dict(**choices,gguf=list(mgr.catalog))

@app.get('/api/providers/{kind}')
async def provider(kind:str):
    if kind not in mgr.providers:
        raise HTTPException(404,'未配置此工具。')
    try:return await mgr.providers[kind].refresh()
    except (ValueError,httpx.HTTPError) as e:raise HTTPException(400,str(e)[:220])

@app.get('/api/status')
async def status():
    busy,stat=await asyncio.gather(comfy_status(),asyncio.to_thread(gpu))
    if not mgr.lock.locked():
        mgr.reap()
        if busy is None and 'image' in mgr.on and 'image' not in mgr.procs:
            mgr.on.discard('image')
            mgr.note='外部 ComfyUI 已断开'
    return dict(active={k:v.model_dump() for k,v in mgr.active.items()},loaded=mgr.loaded,offload=mgr.offload,
                available={k:bool(binary(ROOT,CFG,k)) for k in ('audio','sd','llama','kobold')},
                local={k:list(installed(ROOT,k)) for k in ('sd','design')},
                services={k:dict(name=mgr.names.get(k,k),port=v.port,protocol=getattr(v,'protocol','openai')) for k,v in mgr.providers.items() if k in mgr.names},
                custom=CFG.get('_custom',{}),
                enabled=sorted(mgr.on),owned=sorted(mgr.procs),current=mgr.current,last=mgr.last,gguf=list(mgr.catalog),
                last_cmd=mgr.last_cmd,recommended=hardware_profile(stat,ram()[1]),
                memory=ram(),switching=mgr.lock.locked(),note=mgr.note,exclusive=CFG['exclusive'],
                budgets={k:mgr.budget(k) for k in mgr.names},gpu=stat,comfy=COMFY,busy=busy,cli=bool(cli()),threshold=CFG['min_free_mib'],
                models={k:f.name if (f:=model(k)) else None for k in ('base','design') if k in mgr.names},
                workflows=list(files('workflows','.json')),workflow_meta=summarize_workflows(files('workflows','.json')),
                voices=list(files('voices','.wav')) if CFG['enable_ref'] else [],
                jobs=list(reversed(list(JOBS.values())))[:75])
@app.get('/api/chat/models')
async def chat_models():
    from enginekit import gguf_meta
    mgr.catalog=language_models(ROOT,CFG)
    items=[]
    for name,path in mgr.catalog.items():
        meta=gguf_meta(path)
        try:size_mb=round(path.stat().st_size/(1024*1024))
        except OSError:size_mb=0
        items.append(dict(name=name,path=str(path),size_mib=size_mb,**meta))
    mmprojs=[]
    llms_dir=Path(CFG['llms']).expanduser()
    if llms_dir.is_dir():
        for p in sorted(llms_dir.rglob('*.gguf')):
            if 'mmproj' in p.name.lower() and p.is_file():
                mmprojs.append(dict(name=p.name,path=str(p)))
    return dict(models=items,mmprojs=mmprojs,last_cmd=mgr.last_cmd.get('chat',[]))

class StreamReq(BaseModel):
    model_config=ConfigDict(extra='forbid')
    messages:list[dict]=Field(default_factory=list,max_length=250)
    system:str=Field('',max_length=64000)
    options:Inference=Field(default_factory=Inference)
    stop:list[str]=Field(default_factory=list,max_length=16)

@app.post('/api/chat/stream')
async def chat_stream(req:StreamReq):
    if mgr.lock.locked() or 'chat' not in mgr.on:
        raise HTTPException(409,'请先启动对话模型后再发送消息。')
    msgs=[]
    if req.system.strip():
        msgs.append({'role':'system','content':req.system.strip()})
    for m in req.messages:
        role=m.get('role')
        if role not in ('user','assistant','system'):continue
        content=m.get('content','')
        images=m.get('images') or []
        if images and role=='user':
            parts=[{'type':'text','text':str(content)}]
            for data_uri in images[:4]:
                if isinstance(data_uri,str) and data_uri.startswith('data:image/'):
                    parts.append({'type':'image_url','image_url':{'url':data_uri}})
            msgs.append({'role':role,'content':parts})
        else:
            msgs.append({'role':role,'content':str(content)})
    body=dict(model=mgr.loaded.get('chat') or 'local',messages=msgs,stream=True,**req.options.sampling())
    if req.stop:
        body['stop']=[s for s in req.stop if isinstance(s,str) and s][:16]

    async def gen():
        t0=time.monotonic()
        tokens=0
        finish_reason=''
        try:
            async with httpx.AsyncClient(trust_env=False,timeout=httpx.Timeout(connect=10,read=300,write=30,pool=10)) as client:
                async with client.stream('POST',f"http://127.0.0.1:{CFG['kport']}/v1/chat/completions",json=body) as resp:
                    if resp.status_code!=200:
                        err=(await resp.aread()).decode('utf-8','ignore')[:240]
                        yield f"data: {json.dumps({'error':f'引擎返回 HTTP {resp.status_code}: {err}'},ensure_ascii=False)}\n\n"
                        return
                    async for line in resp.aiter_lines():
                        if not line or not line.startswith('data:'):continue
                        raw=line[5:].strip()
                        if raw=='[DONE]':break
                        try:chunk=json.loads(raw)
                        except ValueError:continue
                        ch=(chunk.get('choices') or [{}])[0]
                        if ch.get('finish_reason'):
                            finish_reason=str(ch['finish_reason'])
                        delta=(ch.get('delta') or {}).get('content') or ''
                        if delta:
                            tokens+=1
                            elapsed=max(0.05,time.monotonic()-t0)
                            yield f"data: {json.dumps({'delta':delta,'tokens':tokens,'tps':round(tokens/elapsed,1)},ensure_ascii=False)}\n\n"
            elapsed=max(0.05,time.monotonic()-t0)
            yield f"data: {json.dumps({'done':True,'tokens':tokens,'tps':round(tokens/elapsed,1),'finish_reason':finish_reason},ensure_ascii=False)}\n\n"
        except asyncio.CancelledError:
            raise
        except Exception as e:
            yield f"data: {json.dumps({'error':str(e)[:220]},ensure_ascii=False)}\n\n"

    return StreamingResponse(gen(),media_type='text/event-stream')

@app.get('/api/image/catalog')
async def image_catalog():
    return await asyncio.to_thread(scan_image_catalog,ROOT,CFG)

@app.post('/api/jobs',status_code=202)
async def submit(t:Task):
    if mgr.lock.locked() or t.kind not in mgr.on:
        raise HTTPException(409,'请先在桌面启用对应工具并等待就绪。')
    if Q.full():
        raise HTTPException(429,'队列已满')
    try:
        prepared=plan(t)
    except (ValueError,OSError,httpx.HTTPError) as e:
        raise HTTPException(400,str(e)[:180])
    uid=uuid.uuid4().hex
    if len(JOBS)>=300:
        for old,j in list(JOBS.items()):
            if old not in PLANS:
                del JOBS[old]
                break
    PLANS[uid]=prepared
    JOBS[uid]=dict(id=uid,kind=t.kind,state='queued',message='排队中',time=time.strftime('%H:%M:%S'))
    if t.kind in ('sd','chat','design') and mgr.loaded.get(t.kind):
        JOBS[uid]['model']=mgr.loaded[t.kind]
    if t.kind in mgr.providers:
        m=mgr.providers[t.kind].models.get(t.asset)
        JOBS[uid]['model']=m['name'] if m else (t.asset or mgr.names[t.kind])
    Q.put_nowait(uid)
    return dict(id=uid,state='queued')
@app.get('/api/jobs/{uid}')
async def job(uid:str):
    if uid not in JOBS:
        raise HTTPException(404,'本次会话找不到该任务。')
    j=JOBS[uid]
    return dict(j,output=str(OUT/j['file']) if j.get('file') else None)
@app.post('/api/jobs/{uid}/cancel')
async def cancel(uid:str):
    if uid not in JOBS or JOBS[uid]['state']!='queued':
        raise HTTPException(409,'只能取消正在排队的任务。')
    JOBS[uid].update(state='cancelled',message='已取消')
    return JOBS[uid]

server=None
@app.post('/api/shutdown')
async def shutdown():
    if server:server.should_exit=True
    return {'ok':True}
def serve():
    global server
    import uvicorn
    os.umask(0o077)
    server=uvicorn.Server(uvicorn.Config(app,host='127.0.0.1',port=8766,proxy_headers=False,access_log=False,log_config=None,loop='asyncio',http='h11',ws='none'))
    server.run()
if __name__=='__main__':serve()
