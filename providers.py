"""Server-side inference adapters: InvokeAI, OpenAI Chat, A1111/Forge, OpenAI TTS."""
import asyncio, base64, secrets, uuid, time
from urllib.parse import quote
import httpx

async def checked(client,method,path,**kwargs):
    try:
        r=await client.request(method,path,**kwargs)
    except (httpx.ConnectError,httpx.TimeoutException) as e:
        raise ValueError('本机服务无法连接或响应超时，请确认程序已启动、端口正确。') from e
    if r.status_code in (401,403):
        raise ValueError('该服务要求身份验证。目前仅支持本机免登录接口。')
    if not r.is_success:
        msg=''
        try:
            detail=r.json().get('detail','')
            if isinstance(detail,list) and detail:
                msg=' / '.join(map(str,detail[0].get('loc',[])))+' '+detail[0].get('msg','')
            if isinstance(detail,str):msg=detail
        except (ValueError,TypeError,AttributeError):pass
        raise ValueError(f'{path} 返回 HTTP {r.status_code}。'+msg[:130])
    return r

class Local:
    protocol='openai'
    def __init__(self,port):
        self.port=port
        self.url=f'http://127.0.0.1:{port}'
        self.models={}
        self.loras={}
    def client(self,timeout=6):
        return httpx.AsyncClient(base_url=self.url,trust_env=False,timeout=timeout,follow_redirects=False)
    def info(self):
        return dict(models=[{'id':k,'name':v['name'],'base':v['base']} for k,v in self.models.items()],
                    loras=[{'id':k,'name':v['name'],'base':v['base']} for k,v in self.loras.items()])
    def validate(self,t):
        if not t.asset or t.asset not in self.models:
            raise ValueError('请刷新并选择该服务当前提供的模型。')
    async def pending(self):
        return 0

class LocalChat(Local):
    protocol='openai'
    async def refresh(self):
        async with self.client() as c:
            data=(await checked(c,'GET','/v1/models')).json()
        if not isinstance(data,dict) or not isinstance(data.get('data'),list):
            raise ValueError('此端口未返回兼容 /v1/models 的模型清单。')
        self.models={r['id']:dict(name=r['id'],base='chat') for r in data['data']
                     if isinstance(r,dict) and isinstance(r.get('id'),str) and 0<len(r['id'])<=255}
        return self.info()
    def plan(self,t):
        self.validate(t)
        return dict(model=t.asset,messages=[dict(role='user',content=t.text)],stream=False,max_tokens=2048)
    async def run(self,uid,job,body,out):
        async with self.client(300) as c:
            d=(await checked(c,'POST','/v1/chat/completions',json=body)).json()
        try:answer=d['choices'][0]['message']['content']
        except (KeyError,TypeError,IndexError):raise ValueError('服务没有返回标准文本答复。')
        if not isinstance(answer,str) or not answer.strip():raise ValueError('模型返回了空答复。')
        (out/(uid+'.txt')).write_text(answer,encoding='utf-8')
        return uid+'.txt'

class A1111(Local):
    """Adapter for Automatic1111 / SD WebUI Forge / reForge / SD.Next (/sdapi/v1/*)."""
    protocol='a1111'
    async def refresh(self):
        async with self.client(10) as c:
            rows=(await checked(c,'GET','/sdapi/v1/sd-models')).json()
            if not isinstance(rows,list):
                raise ValueError('此端口未返回兼容 /sdapi/v1/sd-models 的模型列表。')
            self.models={}
            for r in rows:
                if not isinstance(r,dict):continue
                title=r.get('title') or r.get('model_name')
                name=r.get('model_name') or title
                if isinstance(title,str) and title:
                    self.models[title]=dict(name=name,base='sd')
            self.loras={}
            try:
                lr=(await c.get('/sdapi/v1/loras')).json()
                if isinstance(lr,list):
                    for r in lr:
                        if isinstance(r,dict) and isinstance(r.get('name'),str) and r['name']:
                            self.loras[r['name']]=dict(name=r['name'],base='sd')
            except (httpx.HTTPError,ValueError):pass
        return self.info()

    async def pending(self):
        try:
            async with self.client(2) as c:
                r=await c.get('/sdapi/v1/progress')
                if r.is_success:
                    d=r.json()
                    return int((d.get('state') or {}).get('job_count',0))
        except (httpx.HTTPError,ValueError,TypeError):pass
        return 0

    def plan(self,t):
        if self.models and t.asset and t.asset not in self.models:
            raise ValueError('请刷新并选择 A1111/Forge 当前提供的底模。')
        if t.width%8 or t.height%8:
            raise ValueError('宽和高都要是 8 的倍数。')
        prompt=t.text
        if t.lora:
            if self.loras and t.lora not in self.loras:
                raise ValueError('请选择已刷新列表中的 LoRA。')
            prompt=f'{prompt}, <lora:{t.lora}:{t.strength:.2f}>'
        seed=t.seed if t.seed>=0 else secrets.randbelow(2**31)
        body=dict(
            prompt=prompt,negative_prompt=t.detail,width=t.width,height=t.height,
            steps=t.steps,cfg_scale=t.cfg_scale,seed=seed,batch_size=1,n_iter=1,
        )
        if t.asset:
            body['override_settings']=dict(sd_model_checkpoint=t.asset)
            body['override_settings_restore_afterwards']=True
        return body

    async def run(self,uid,job,body,out):
        job.update(seed=body['seed'],message='A1111 / Forge 正在绘制')
        async with self.client(600) as c:
            d=(await checked(c,'POST','/sdapi/v1/txt2img',json=body)).json()
        imgs=d.get('images') if isinstance(d,dict) else None
        if not isinstance(imgs,list) or not imgs:
            raise ValueError('A1111/Forge 未返回图片数据。')
        raw=base64.b64decode(imgs[0].split(',',1)[-1])
        if len(raw)<32:
            raise ValueError('返回的图片数据为空。')
        (out/(uid+'.png')).write_bytes(raw)
        return uid+'.png'

class OpenAITTS(Local):
    """Adapter for OpenAI-compatible TTS (/v1/audio/speech): Kokoro, CosyVoice, IndexTTS, Fish-Speech."""
    protocol='openai_tts'
    async def refresh(self):
        self.models={}
        self.loras={}
        async with self.client(8) as c:
            # Try /v1/models first, then /v1/audio/voices; fallback to default model so any compliant server works
            try:
                r=await c.get('/v1/models')
                if r.is_success:
                    data=r.json()
                    for item in (data.get('data') or []) if isinstance(data,dict) else []:
                        if isinstance(item,dict) and isinstance(item.get('id'),str) and item['id']:
                            self.models[item['id']]=dict(name=item['id'],base='tts')
            except (httpx.HTTPError,ValueError):pass
            try:
                vr=await c.get('/v1/audio/voices')
                if vr.is_success:
                    vd=vr.json()
                    vlist=vd.get('voices',vd) if isinstance(vd,dict) else vd
                    if isinstance(vlist,list):
                        for v in vlist:
                            vid=v.get('id') or v.get('name') if isinstance(v,dict) else str(v)
                            if vid:self.loras[vid]=dict(name=vid,base='tts')
            except (httpx.HTTPError,ValueError):pass
        if not self.models:
            self.models={'tts-1':dict(name='tts-1 (默认)',base='tts')}
        return self.info()

    def info(self):
        d=super().info()
        d['voices']=d['loras']
        return d

    def plan(self,t):
        model_id=t.asset or next(iter(self.models),'tts-1')
        voice=t.detail.strip() or t.lora or next(iter(self.loras),'alloy')
        return dict(model=model_id,input=t.text,voice=voice,response_format='wav')

    async def run(self,uid,job,body,out):
        job.update(message='OpenAI TTS 正在合成语音')
        async with self.client(300) as c:
            r=await checked(c,'POST','/v1/audio/speech',json=body)
        if len(r.content)<44:
            raise ValueError('TTS 服务未返回有效音频。')
        ctype=r.headers.get('content-type','').lower()
        ext='.mp3' if 'mpeg' in ctype or 'mp3' in ctype else '.wav'
        (out/(uid+ext)).write_bytes(r.content)
        return uid+ext

def normalize(r):
    return dict(key=r.get('key'),name=r.get('name'),base=r.get('base') or r.get('base_model'),
                type=r.get('type') or r.get('model_type'),hash=r.get('hash') or r.get('model_hash'))

def graph_for(m,lora,opts):
    """InvokeAI SDXL / SD1.5 graph. All model references come from the local model manager."""
    xl=m['base']=='sdxl'
    nodes={}
    links=[]
    def node(name,kind,**kw):
        nodes[name]=dict(id=name,type=kind,is_intermediate=name!='output',use_cache=name!='output',**kw)
    def edge(src,field,dst,target=None):
        links.append(dict(source=dict(node_id=src,field=field),destination=dict(node_id=dst,field=target or field)))
    w,h=opts['width'],opts['height']
    node('loader','sdxl_model_loader' if xl else 'main_model_loader',model=m)
    source='loader'
    clips=['clip','clip2'] if xl else ['clip']
    if lora:
        node('style','sdxl_lora_loader' if xl else 'lora_loader',lora=lora,weight=opts['strength'])
        for f in ['unet']+clips:edge('loader',f,'style')
        source='style'
    for name,prompt in [('positive',opts['text']),('negative',opts['detail'])]:
        extra=dict(style=prompt,original_width=w,original_height=h,target_width=w,target_height=h,
                   crop_top=0,crop_left=0) if xl else {}
        node(name,'sdxl_compel_prompt' if xl else 'compel',prompt=prompt,**extra)
        for f in clips:edge(source,f,name)
        edge(name,'conditioning','denoise',name+'_conditioning')
    node('noise','noise',width=w,height=h,seed=opts['seed'],use_cpu=True)
    node('denoise','denoise_latents',steps=opts['steps'],cfg_scale=opts['cfg_scale'],
         scheduler='euler',denoising_start=0.0,denoising_end=1.0)
    node('output','l2i',fp32=False)
    edge('noise','noise','denoise')
    edge(source,'unet','denoise')
    edge('loader','vae','output')
    edge('denoise','latents','output')
    return dict(id=str(uuid.uuid4()),nodes=nodes,edges=links)

class Invoke(Local):
    protocol='invoke'
    queue='/api/v1/queue/default'
    async def refresh(self):
        async with self.client() as c:
            data=(await checked(c,'GET','/api/v2/models/')).json()
        records=data.get('models',data.get('items')) if isinstance(data,dict) else data
        if not isinstance(records,list):
            raise ValueError('本机返回的模型清单格式无法识别，请检查 InvokeAI 版本。')
        models,loras={},{}
        for raw in records:
            if not isinstance(raw,dict):continue
            r=normalize(raw)
            if r['base'] not in ('sdxl','sd-1') or not r['name'] or not r['key']:continue
            if not isinstance(r['key'],str) or not r['key'].replace('-','').replace('_','').isalnum():continue
            if r['type']=='main':models[r['key']]=r
            if r['type']=='lora':loras[r['key']]=r
        self.models,self.loras=models,loras
        return self.info()

    async def pending(self):
        async with self.client(2) as c:
            r=await c.get(self.queue+'/status')
            if r.status_code in (404,405):return 0
            r.raise_for_status()
            data=r.json()
            q=data.get('queue') or data
            return int(q.get('pending',0))+int(q.get('in_progress',0))

    def plan(self,t):
        self.validate(t)
        m=self.models[t.asset]
        l=self.loras.get(t.lora)
        if t.lora and (not l or m['base']!=l['base']):
            raise ValueError('底模和 LoRA 不匹配，请按 SDXL 或 SD 1.5 选择。')
        if t.width%8 or t.height%8:
            raise ValueError('宽和高都要是 8 的倍数。')
        opts=t.model_dump()
        if opts['seed']==-1:opts['seed']=secrets.randbelow(2**31)
        return m,l,opts

    async def detail(self,c,r):
        if not r or r['hash']:return r
        key=r['key']
        raw=(await checked(c,'GET','/api/v2/models/i/'+quote(key,safe=''))).json()
        raw=raw.get('model',raw)
        if raw.get('key',key)!=key or raw.get('base',r['base'])!=r['base']:
            raise ValueError('模型记录发生变化，请刷新列表。')
        h=raw.get('hash') or raw.get('model_hash')
        if not h:raise ValueError('本机未提供此模型的 hash，请核对 InvokeAI 模型管理器。')
        return dict(r,hash=h)

    async def run(self,uid,job,plan,out):
        m,l,opts=plan
        async with self.client(25) as c:
            graph=graph_for(await self.detail(c,m),await self.detail(c,l),opts)
            payload=dict(batch=dict(graph=graph,runs=1,origin='aihub'))
            d=(await checked(c,'POST',self.queue+'/enqueue_batch',json=payload)).json()
            ids=d.get('item_ids') or d.get('queue_item_ids')
            if not ids or not str(ids[0]).isdigit():
                raise ValueError('未取得 InvokeAI 任务编号。请先检查原队列，避免重复生成。')
            item=str(ids[0])
            job.update(remote=item,seed=opts['seed'],message='InvokeAI 排队中 · #'+item)
            end=time.monotonic()+1800
            while time.monotonic()<end:
                row=(await checked(c,'GET',self.queue+'/i/'+item)).json()
                st=row.get('status')
                if st=='completed':break
                if st in ('failed','canceled','cancelled'):
                    raise ValueError('InvokeAI 任务'+('已取消' if st!='failed' else '失败 · '+str(row.get('error_message','请查看服务日志'))[:120]))
                if st=='in_progress':job['message']='InvokeAI 正在绘制 · #'+item
                await asyncio.sleep(1)
            else:raise ValueError('等待 InvokeAI 超时。')
            results=(row.get('session') or {}).get('results') or {}
            values=list(results.values()) if isinstance(results,dict) else results
            name=next((x['image']['image_name'] for x in reversed(values)
                       if isinstance(x,dict) and isinstance(x.get('image'),dict) and x['image'].get('image_name')),None)
            if not name and row.get('session_id'):
                lookup=(await checked(c,'GET','/api/v1/images/',params=dict(session_id=row['session_id'],limit=20,offset=0))).json()
                name=next((x['image_name'] for x in lookup.get('items',[]) if x.get('session_id')==row['session_id']
                           and not x.get('is_intermediate') and x.get('image_name')),None)
            if not name or '/' in name or chr(92) in name or name in ('.','..'):
                raise ValueError('已完成但没有找到对应图片，请查 InvokeAI 图库。')
            r=await checked(c,'GET','/api/v1/images/i/'+quote(name,safe='')+'/full')
            ext={'image/png':'.png','image/jpeg':'.jpg','image/webp':'.webp'}.get(r.headers.get('content-type','').split(';')[0])
            if not ext or not r.content:raise ValueError('返回的图片格式无效。')
            (out/(uid+ext)).write_bytes(r.content)
            return uid+ext

def create(cfg):
    res={'invoke':Invoke(cfg['invoke_port'])}
    custom=cfg.get('_custom') or {p['id']:p for p in cfg.get('extra',[])}
    for cid,p in custom.items():
        proto=p.get('protocol','openai')
        if proto=='openai':res[cid]=LocalChat(p['port'])
        elif proto=='a1111':res[cid]=A1111(p['port'])
        elif proto=='openai_tts':res[cid]=OpenAITTS(p['port'])
    return res
