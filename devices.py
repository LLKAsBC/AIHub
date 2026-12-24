"""Lifecycle helpers. Executables are chosen locally, never supplied by MCP."""
from pathlib import Path
import asyncio, contextlib, json, os, shlex, shutil, socket, subprocess, sys, time
import httpx
from profiles import prepare
from enginekit import binary,installed,external_env,gguf_meta
from params import Load
import psutil
from providers import create

NAMES={'chat':'KoboldCpp','image':'ComfyUI','base':'Qwen3-TTS Base','design':'VoiceDesign'}
def ram():
    m=psutil.virtual_memory()
    return m.available//1048576,m.total//1048576

def hardware_profile(stat,ram_total_mib=None):
    """Auto-detect hardware tier and return recommended initial settings for ALL engines."""
    if ram_total_mib is None:
        ram_total_mib=ram()[1]
    vram=int(stat['total']) if stat and stat.get('total') else 0
    cores=os.cpu_count() or 4
    low_ram=ram_total_mib<=20480
    if vram<3500:
        tier,name='cpu',f'纯内存 CPU 档 ({ram_total_mib/1024:.0f} GiB 内存)'
        chat=dict(backend='cpu',ctx=4096 if low_ram else 8192,kv='q8_0',flash='off',layers=0,batch=256,threads=max(2,cores//2),max_tokens=2048)
        sd=dict(backend='cpu',width=512,height=512,steps=16,offload_to_cpu=True,vae_tiling=True)
        audio=dict(backend='cpu')
    elif vram<7000:
        tier,name='entry',f'入门独显档 ({vram/1024:.0f} GiB 显存 / {ram_total_mib/1024:.0f} GiB 内存)'
        chat=dict(backend='cuda',ctx=8192,kv='q8_0',flash='on',layers=-1,batch=512,threads=0,max_tokens=2048)
        sd=dict(backend='cuda',width=768,height=768,steps=20,offload_to_cpu=True,vae_tiling=True)
        audio=dict(backend='cuda')
    elif vram<11000:
        tier,name='mainstream',f'主流甜点档 ({vram/1024:.0f} GiB 显存 / {ram_total_mib/1024:.0f} GiB 内存)'
        chat=dict(backend='cuda',ctx=16384 if ram_total_mib>=12000 else 8192,kv='q8_0',flash='on',layers=-1,batch=512,threads=0,max_tokens=4096)
        sd=dict(backend='cuda',width=1024,height=1024,steps=24,offload_to_cpu=True,vae_tiling=True)
        audio=dict(backend='cuda')
    elif vram<19000:
        tier,name='high',f'进阶大显存档 ({vram/1024:.0f} GiB 显存 / {ram_total_mib/1024:.0f} GiB 内存)'
        chat=dict(backend='cuda',ctx=32768,kv='q8_0',flash='on',layers=-1,batch=1024,threads=0,max_tokens=4096)
        sd=dict(backend='cuda',width=1024,height=1024,steps=26,offload_to_cpu=False,vae_tiling=False)
        audio=dict(backend='cuda')
    else:
        tier,name='flagship',f'旗舰显存档 ({vram/1024:.0f} GiB 显存 / {ram_total_mib/1024:.0f} GiB 内存)'
        chat=dict(backend='cuda',ctx=65536,kv='f16',flash='on',layers=-1,batch=1024,threads=0,max_tokens=8192)
        sd=dict(backend='cuda',width=1024,height=1024,steps=28,offload_to_cpu=False,vae_tiling=False)
        audio=dict(backend='cuda')
    return dict(tier=tier,label=name,chat=chat,sd=sd,audio=audio,comfy=dict(low_ram=low_ram))

def catalog(root,cfg):
    files=weights(cfg['llms'])
    for key,path in installed(root,'chat').items():
        if path not in files.values():
            while key in files:key='库 · '+key
            files[key]=path
    return files

def weights(folder):
    d=Path(folder).expanduser()
    result={}
    skip={'node_modules','.venv','venv','__pycache__','site-packages','env','runtime'}
    if not d.is_dir() or d.resolve() in (Path('/'),Path.home()):
        return result
    for root,dirs,files in os.walk(d):
        root=Path(root)
        dirs[:]=[x for x in dirs if not x.startswith('.') and x not in skip and len(root.relative_to(d).parts)<4]
        for fn in files:
            p=root/fn
            if fn.lower().endswith('.gguf') and not any(x in fn.lower() for x in ('mmproj','tts','tokenizer','vocoder','umt5','wan2','wan_','seedvr','flux','clip')) and not p.is_symlink() and p.is_file():
                result[str(p.relative_to(d))]=p.absolute()
    return dict(sorted(result.items()))

def required(cfg,kind,f=None):
    value=cfg['v_'+kind]
    if kind=='chat' and not value:
        return int(f.stat().st_size/1048576)+768+cfg['ctx']//8 if f else 0
    return value

def chat_plan(cfg,path,opt=None,stat=None):
    """Compute realistic VRAM/RAM budgets and automatic hybrid GPU+RAM layer split."""
    if not path or not path.is_file():
        return dict(vram=0,ram=cfg['ram_min'],layers=0,total_layers=0,max_ctx=0,mode='empty',note='')
    file_mb=max(1,int(path.stat().st_size/1048576))
    try:meta=gguf_meta(path)
    except (OSError,ValueError,EOFError):meta={'arch':'','layers':0,'ctx':0}
    total_layers=meta['layers'] or 36
    max_ctx=meta['ctx'] or 0
    ctx=opt.ctx if opt else cfg.get('ctx',4096)
    kv=opt.kv if opt else 'f16'
    flash=opt.flash if opt else 'auto'
    kv_div={'f16':8,'q8_0':14,'q4_0':24}.get(kv,8)
    kv_mb=max(128,int(ctx/kv_div*(0.85 if flash=='on' else 1.0)))
    req_layers=opt.layers if opt else -1
    backend=opt.backend if opt else 'cuda'
    if backend=='cpu' or req_layers==0:
        return dict(vram=0,ram=max(cfg['ram_min'],file_mb+kv_mb+512),layers=0,total_layers=total_layers,
                    max_ctx=max_ctx,mode='cpu',note='纯内存 CPU 模式')
    if cfg.get('v_chat'):
        return dict(vram=int(cfg['v_chat']),ram=cfg['ram_min'],layers=req_layers,total_layers=total_layers,
                    max_ctx=max_ctx,mode='custom',note='手动显存预算')
    full_vram=file_mb+512+kv_mb
    if req_layers>0:
        eff=min(req_layers,total_layers)
        ratio=eff/total_layers
        vram=int(file_mb*ratio)+384+int(kv_mb*ratio)
        ram_need=max(cfg['ram_min'],int(file_mb*(1-ratio))+512)
        mode='hybrid' if eff<total_layers else 'gpu'
        note=f'混合推理 · GPU {eff}/{total_layers} 层 + 内存补位' if mode=='hybrid' else f'全显存 ({total_layers} 层)'
        return dict(vram=vram,ram=ram_need,layers=eff,total_layers=total_layers,max_ctx=max_ctx,mode=mode,note=note)
    # req_layers == -1 (auto): fit full GPU if possible, else auto-split across GPU VRAM + system RAM!
    margin=cfg.get('margin',512)
    if stat and stat.get('free',0)<full_vram+margin:
        avail_for_weights=stat['free']-margin-384-kv_mb
        if avail_for_weights>=400:
            eff=max(1,min(total_layers-1,int(total_layers*avail_for_weights/file_mb)))
            ratio=eff/total_layers
            vram=int(file_mb*ratio)+384+int(kv_mb*ratio)
            ram_need=max(cfg['ram_min'],int(file_mb*(1-ratio))+512)
            return dict(vram=vram,ram=ram_need,layers=eff,total_layers=total_layers,max_ctx=max_ctx,
                        mode='hybrid',note=f'显存自动降层 · GPU {eff}/{total_layers} 层 + 内存补位')
        return dict(vram=0,ram=max(cfg['ram_min'],file_mb+kv_mb+512),layers=0,total_layers=total_layers,
                    max_ctx=max_ctx,mode='cpu_fallback',note='显存空间不足 · 自动转纯内存运行')
    return dict(vram=full_vram,ram=cfg['ram_min'],layers=-1,total_layers=total_layers,max_ctx=max_ctx,
                mode='gpu',note=f'全显存加载 ({total_layers} 层)')

def permit(cfg,stat,free,need):
    if free is None or free<cfg['ram_min']:
        raise ValueError('系统可用内存不足或无法读取。')
    threshold=max(cfg['min_free_mib'],need+cfg['margin'])
    if not stat and cfg['require_gpu_stats']:
        raise ValueError('无法获取 nvidia-smi 数据，严格模式已拦截。请检查驱动或调整设置。')
    if stat and stat['free']<threshold:
        raise ValueError(f"可用显存 {stat['free']} MiB，预计需要 {threshold} MiB（含余量）。请先释放显存或调整预算。")

class Manager:
    def __init__(self,root,cfg,gpu,comfy,plans):
        self.root,self.cfg,self.gpu,self.comfy,self.plans=root,cfg,gpu,comfy,plans
        cfg.setdefault('comfy_port',8188)
        slots=prepare(cfg)
        NAMES.update({k:v[0] for k,v in slots.items()})
        self.names={k:v[0] for k,v in slots.items()}
        self.providers=create(cfg)
        self.procs={}
        self.aux_procs={}
        self.last_cmd={}
        self.on=set()
        self.current=''
        self.lock=asyncio.Lock()
        self.note=''
        self.catalog=catalog(root,cfg)
        self.active={}
        self.loaded={}
        self.started={}
        self.engines={}
        self.offload={}
        self.chaturl='http://127.0.0.1:'+str(cfg['kport'])
        self.lastfile=root/'.last-gguf'
        self.last=self.lastfile.read_text('utf-8') if self.lastfile.is_file() else ''
    def reap(self):
        for k,p in list(self.procs.items()):
            if p.returncode is not None:
                del self.procs[k]
                aux=self.aux_procs.pop(k,None)
                if aux is not None and aux.returncode is None:
                    with contextlib.suppress(ProcessLookupError):aux.terminate()
                self.on.discard(k);self.active.pop(k,None);self.loaded.pop(k,None);self.started.pop(k,None);self.engines.pop(k,None);self.offload.pop(k,None)
                if k=='chat':
                    self.current=''
                self.note=NAMES[k]+' 已退出，请查看 output/'+k+'.log'
    def budget(self,k,asset='',load=None,stat=None):
        opt=load or self.active.get(k)
        if k=='chat':
            if opt and (opt.layers==0 or opt.backend=='cpu'):return 0
            p=self.catalog.get(asset or self.current or self.last)
            if not p or not p.is_file():return 0
            return chat_plan(self.cfg,p,opt,stat)['vram']
        if k in ('sd','design','base') and opt and opt.backend=='cpu':return 0
        return required(self.cfg,k)

    def cpu(self,k,opt=None):
        opt=opt or self.active.get(k)
        return bool(opt and k in ('chat','sd','design','base') and (opt.backend=='cpu' or (k=='chat' and opt.layers==0)))

    async def stop(self,k):
        for store in (self.aux_procs,self.procs):
            p=store.get(k)
            if p is not None:
                if p.returncode is None:
                    with contextlib.suppress(ProcessLookupError):
                        p.terminate()
                    try:
                        await asyncio.wait_for(p.wait(),10)
                    except asyncio.TimeoutError:
                        raise ValueError('程序未及时退出，未强杀，请检查日志。')
                store.pop(k,None)
        self.on.discard(k);self.active.pop(k,None);self.loaded.pop(k,None);self.started.pop(k,None);self.engines.pop(k,None);self.offload.pop(k,None)
        if k=='chat':
            self.current=''
    async def check(self,k,asset='',opt=None):
        stat=await asyncio.to_thread(self.gpu)
        cfg=self.cfg
        if k=='chat':
            p=self.catalog.get(asset or self.current or self.last)
            cp=chat_plan(cfg,p,opt,stat)
            if cp['mode'] in ('cpu','cpu_fallback'):
                permit(dict(cfg,require_gpu_stats=False,ram_min=cp['ram']),None,ram()[0],0)
            else:
                permit(dict(cfg,ram_min=cp['ram']),stat,ram()[0],cp['vram'])
            return cp
        if self.cpu(k,opt):
            stat=None
            need=0
            if asset and k in ('chat','sd'):
                file=(self.catalog if k=='chat' else installed(self.root,k)).get(asset)
                if file:need=file.stat().st_size//1048576+512
            cfg=dict(cfg,require_gpu_stats=False,ram_min=max(need,cfg['ram_min']))
        permit(cfg,stat,ram()[0],self.budget(k,asset,opt,stat))
        return None
    async def activate(self,k,enable,asset,confirm,ready,opt=None):
        if k not in self.names:
            raise ValueError('未知工具')
        if self.lock.locked():
            raise ValueError('正在切换，请稍候。')
        async with self.lock:
            self.reap()
            if self.plans:
                raise ValueError('有任务正在运行或排队，请在任务结束后切换。')
            cfg=self.cfg
            opt=opt or Load(ctx=cfg.get('ctx',4096))
            chosen=None
            exe=None
            others=self.on-{k} if cfg['exclusive'] else set()
            stopset=set(others) if enable else set()
            if k in self.on:
                if enable and self.loaded.get(k,'')==asset and self.active.get(k)==opt:
                    return
                stopset.add(k)
            if stopset and not confirm:
                raise ValueError('请确认要停用的工具。')
            if 'image' in stopset and 'image' in self.procs and await self.comfy()!=0:
                raise ValueError('ComfyUI 忙碌或不可达，未停止。')
            if 'invoke' in stopset and 'invoke' in self.procs:
                try:
                    if await self.providers['invoke'].pending():
                        raise ValueError('InvokeAI 尚有任务，请等待完成。')
                except httpx.HTTPError:
                    raise ValueError('暂时无法核实 InvokeAI 队列状态，未停止服务。')
            env=None
            cwd=None
            cmd=None
            aux_cmd=None
            aux_cwd=None
            if enable:
                custom_meta=(cfg.get('_custom') or {}).get(k)
                if k in self.providers:
                    prov=self.providers[k]
                    with socket.socket() as probe:
                        probe.settimeout(.6)
                        present=probe.connect_ex(('127.0.0.1',prov.port))==0
                    if present:
                        await prov.refresh()
                    elif k=='invoke' and cfg['invoke_exe'] and cfg['invoke_root']:
                        exe=Path(cfg['invoke_exe']).expanduser().absolute()
                        cwd=Path(cfg['invoke_root']).expanduser().absolute()
                        if not exe.is_file() or not os.access(exe,os.X_OK) or not cwd.is_dir() or not (cwd/'invokeai.yaml').is_file():
                            raise ValueError('请指定现有的 invokeai-web 程序和包含 invokeai.yaml 的运行目录。')
                        cmd=[str(exe),'--root',str(cwd)]
                        env=dict(external_env(),INVOKEAI_HOST='127.0.0.1',INVOKEAI_PORT=str(prov.port),INVOKEAI_LAUNCH_BROWSER='false')
                    elif custom_meta and custom_meta.get('cmd'):
                        parts=[x.strip('"') if sys.platform=='win32' else x for x in shlex.split(custom_meta['cmd'],posix=(sys.platform!='win32'))]
                        if not parts:raise ValueError('启动命令不能为空。')
                        parts[0]=os.path.expanduser(parts[0])
                        cmd=parts
                        cwd=Path(custom_meta['cwd']).expanduser().absolute() if custom_meta.get('cwd') else self.root
                        if not cwd.is_dir():raise ValueError('自定义服务的工作目录不存在：'+str(cwd))
                    else:
                        raise ValueError(f'{self.names[k]} 在 127.0.0.1:{prov.port} 未响应，请先启动本地服务或配置启动命令。')
                elif custom_meta and custom_meta.get('protocol')=='custom_web':
                    cport=int(custom_meta['port'])
                    with socket.socket() as probe:
                        probe.settimeout(.6)
                        present=probe.connect_ex(('127.0.0.1',cport))==0
                    if not present:
                        if not custom_meta.get('cmd'):
                            raise ValueError(f'{self.names[k]} 在 127.0.0.1:{cport} 未响应，请先启动服务或在卡片设置中填写启动命令。')
                        parts=[x.strip('"') if sys.platform=='win32' else x for x in shlex.split(custom_meta['cmd'],posix=(sys.platform!='win32'))]
                        if not parts:raise ValueError('启动命令不能为空。')
                        parts[0]=os.path.expanduser(parts[0])
                        cmd=parts
                        cwd=Path(custom_meta['cwd']).expanduser().absolute() if custom_meta.get('cwd') else self.root
                        if not cwd.is_dir():raise ValueError('自定义服务的工作目录不存在：'+str(cwd))
                if k=='dubbing':
                    gsv_port=int(cfg.get('gsv_port',9880))
                    studio_port=int(cfg.get('studio_port',9888))
                    with socket.socket() as p1:
                        p1.settimeout(.5);api_up=p1.connect_ex(('127.0.0.1',gsv_port))==0
                    with socket.socket() as p2:
                        p2.settimeout(.5);studio_up=p2.connect_ex(('127.0.0.1',studio_port))==0
                    gsv=Path(cfg['gsv_dir']).expanduser().absolute() if cfg.get('gsv_dir') else None
                    studio=Path(cfg['voice_studio_dir']).expanduser().absolute() if cfg.get('voice_studio_dir') else None
                    py=None
                    if gsv and gsv.is_dir():
                        for vdir in ('.venv','venv','env'):
                            for pyname in ('python','python3','python.exe'):
                                cand=gsv/vdir/('Scripts' if pyname.endswith('.exe') else 'bin')/pyname
                                if cand.is_file() and os.access(cand,os.X_OK):
                                    py=cand;break
                            if py:break
                        if not py and (gsv/'runtime'/'python.exe').is_file():
                            py=gsv/'runtime'/'python.exe'
                    if not api_up:
                        if not gsv or not (gsv/'api_v2.py').is_file() or not py:
                            raise ValueError('请在设置中指定有效的 GPT-SoVITS 目录（含 api_v2.py 与虚拟环境）。')
                        cmd=[str(py),'api_v2.py','-a','127.0.0.1','-p',str(gsv_port)]
                        cfg_yaml=gsv/'GPT_SoVITS/configs/tts_infer_studio.yaml'
                        if cfg_yaml.is_file():cmd+=['-c',str(cfg_yaml)]
                        cwd=gsv
                        env=dict(external_env(),language='zh_CN',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',is_half='True')
                    if studio and (studio/'studio_server.py').is_file() and not studio_up:
                        if not py:
                            raise ValueError('启动 VoiceStudio 需要有效的 GPT-SoVITS 虚拟环境 Python。')
                        aux_cmd=[str(py),str(studio/'studio_server.py')]
                        aux_cwd=studio
                        if env is None:
                            env=dict(external_env(),language='zh_CN',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',is_half='True')
                if k in ('sd','design') and (asset or k=='sd'):
                    chosen=installed(self.root,k).get(asset)
                    if not chosen:raise ValueError('请先在模型库指定兼容的权重。')
                    exe=binary(self.root,cfg,'audio' if k=='design' else 'sd')
                    if not exe:raise ValueError('请在引擎库安装或选择对应程序。')
                    if k=='sd' and not chosen.name.lower().endswith('.safetensors'):
                        raise ValueError('此入口仅适配完整 Safetensors 底模。')
                if k in ('base','design') and not chosen and not ready:
                    raise ValueError('请设置 audio.cpp 程序和相应的 GGUF 文件。')
                if k=='chat':
                    if asset not in self.catalog or not self.catalog[asset].is_file():
                        raise ValueError('请设置模型目录并选择语言模型 GGUF。')
                    exe=binary(self.root,cfg,opt.engine)
                    if not exe:raise ValueError('引擎不可用，请在引擎库安装或选择本地程序。')
                    cmd=[exe,'--model',str(self.catalog[asset]),'--host','127.0.0.1','--port',str(cfg['kport'])]
                if k=='image' and await self.comfy() is None:
                    py=Path(cfg['comfy_python']).expanduser()
                    main=Path(cfg['comfy_main']).expanduser()
                    if not py.is_file() or not os.access(py,os.X_OK) or not main.is_file() or main.name!='main.py':
                        raise ValueError('请先启动 ComfyUI，或在设置中指定它的虚拟环境 Python 和 main.py。')
                    cmd=[str(py.absolute()),str(main.absolute()),'--listen','127.0.0.1','--port',str(cfg['comfy_port']),'--disable-auto-launch']
                    # Low-RAM protection (<=20 GiB total RAM): use NVMe-backed DynamicVRAM (--fast-disk) + --cache-none
                    # (omit --mmap-torch-files because legacy .pth upscale models fail PyTorch mmap serialization check).
                    if cfg.get('low_ram_comfy',True) and ram()[1]<=20480:
                        cmd+=['--cache-none','--fast-disk']
                if cmd and k not in self.procs and k not in ('invoke','dubbing') and not custom_meta:
                    with socket.socket() as s:
                        if s.connect_ex(('127.0.0.1',cfg['kport'] if k=='chat' else cfg['comfy_port']))==0:
                            raise ValueError('端口已有其他服务，请先检查端口。未操作外部进程。')
                stat=await asyncio.to_thread(self.gpu)
                if k!='chat' and not self.cpu(k,opt) and stat and self.budget(k,asset,opt,stat)+cfg['margin']>stat['total']:
                    raise ValueError('预算超过显卡容量，请核对设置。')
                if not self.cpu(k,opt) and not stat and cfg['require_gpu_stats']:
                    raise ValueError('未读取到 NVIDIA 显存，严格模式已拦截。')
            for old in stopset:
                await self.stop(old)
            if not enable:
                return
            cp=None
            for attempt in range(6):
                try:
                    cp=await self.check(k,asset,opt)
                    break
                except ValueError:
                    if not stopset or attempt==5:raise
                    await asyncio.sleep(.5)
            if k=='chat' and cmd:
                layers=cp['layers'] if cp else (0 if opt.backend=='cpu' else opt.layers)
                if opt.engine=='llama':
                    fa='on' if (opt.kv!='f16' and opt.flash=='auto') else opt.flash
                    cmd+=['--ctx-size',str(opt.ctx),'--batch-size',str(opt.batch),'--parallel','1',
                          '--flash-attn',fa,'--cache-type-k',opt.kv,'--context-shift']
                    if fa!='off':cmd+=['--cache-type-v',opt.kv]
                    if layers>=0:cmd+=['--gpu-layers',str(layers)]
                    if opt.threads:cmd+=['--threads',str(opt.threads)]
                else:
                    cmd+=['--contextsize',str(opt.ctx),'--gpulayers',str(layers)]
                    if opt.backend=='cuda' and layers!=0:cmd+=['--usecuda','0']
                    if opt.backend=='vulkan' and layers!=0:cmd+=['--usevulkan','0']
                    if opt.flash=='on':cmd+=['--flashattention']
                    if opt.kv=='q8_0':cmd+=['--quantkv','1']
                    elif opt.kv=='q4_0':cmd+=['--quantkv','2']
                if opt.mmproj:
                    mp=Path(opt.mmproj).expanduser()
                    if not mp.is_file():
                        mp=Path(cfg['llms']).expanduser()/opt.mmproj
                    if mp.is_file() and mp.suffix.lower()=='.gguf':
                        cmd+=['--mmproj',str(mp)]
                if cp:self.offload[k]=cp['note']
            if cmd or aux_cmd:
                try:
                    if cmd:
                        self.last_cmd[k]=list(cmd)
                        with (self.root/'output'/(k+'.log')).open('wb') as log:
                            kw={'creationflags':subprocess.CREATE_NO_WINDOW} if sys.platform=='win32' else {}
                            p=await asyncio.create_subprocess_exec(*cmd,stdout=log,stderr=log,
                                        cwd=Path(cmd[1]).parent if k=='image' else (cwd or self.root),env=env or external_env(cmd[0]),**kw)
                        self.procs[k]=p
                        async with httpx.AsyncClient(trust_env=False,timeout=2) as client:
                            deadline=time.monotonic()+150
                            while time.monotonic()<deadline:
                                if p.returncode is not None:
                                    raise ValueError('启动失败，详见 output/'+k+'.log')
                                try:
                                    if k=='invoke':
                                        await self.providers[k].refresh()
                                        break
                                    elif custom_meta:
                                        cport=int(custom_meta['port'])
                                        with socket.socket() as pr:
                                            pr.settimeout(.4)
                                            if pr.connect_ex(('127.0.0.1',cport))==0:
                                                if k in self.providers:await self.providers[k].refresh()
                                                break
                                    elif k=='image':
                                        if await self.comfy() is not None: break
                                    elif k=='dubbing':
                                        ping=await client.get(f"http://127.0.0.1:{int(cfg.get('gsv_port',9880))}/openapi.json")
                                        if ping.status_code==200:break
                                    else:
                                        if opt.engine=='llama':
                                            ping=await client.get(self.chaturl+'/health')
                                            if ping.status_code==200 and ping.json().get('status')=='ok':break
                                            await asyncio.sleep(.4);continue
                                        data=(await client.get(self.chaturl+'/api/v1/model')).json()
                                        if data.get('result'):break
                                except (httpx.HTTPError,ValueError,AttributeError):
                                    pass
                                await asyncio.sleep(.5)
                            else:
                                raise ValueError('等待服务就绪超时，请查看日志。')
                    if aux_cmd:
                        with (self.root/'output'/(k+'_ui.log')).open('wb') as log:
                            kw={'creationflags':subprocess.CREATE_NO_WINDOW} if sys.platform=='win32' else {}
                            ap=await asyncio.create_subprocess_exec(*aux_cmd,stdout=log,stderr=log,
                                        cwd=aux_cwd or self.root,env=env or external_env(aux_cmd[0]),**kw)
                        self.aux_procs[k]=ap
                        async with httpx.AsyncClient(trust_env=False,timeout=2) as client:
                            deadline=time.monotonic()+45
                            while time.monotonic()<deadline:
                                if ap.returncode is not None:
                                    raise ValueError('配音界面启动失败，详见 output/'+k+'_ui.log')
                                try:
                                    ping=await client.get(f"http://127.0.0.1:{int(cfg.get('studio_port',9888))}/api/status")
                                    if ping.status_code==200:break
                                except (httpx.HTTPError,ValueError):
                                    pass
                                await asyncio.sleep(.3)
                            else:
                                raise ValueError('配音界面就绪超时，请查看 output/'+k+'_ui.log')
                    if k=='chat':
                        self.lastfile.write_text(asset,encoding='utf-8')
                        self.current=self.last=asset
                except BaseException:
                    await self.stop(k)
                    raise
            self.note=''
            self.on.add(k)
            self.active[k]=opt
            self.loaded[k]=asset
            if chosen:self.started[k]=chosen
            if exe:self.engines[k]=exe
    async def generate(self,uid,body):
        async with httpx.AsyncClient(trust_env=False,timeout=300) as client:
            r=await client.post(self.chaturl+'/v1/chat/completions',json=body)
            r.raise_for_status()
            output=r.json()['choices'][0]['message']['content']
            file=self.root/'output'/(uid+'.txt')
            file.write_text(output,encoding='utf-8')
            return file.name
