"""User-owned data, read-only inventory and verified engine bundles."""
import json,os,sys,shutil,hashlib,struct,tempfile,zipfile,tarfile,platform,subprocess
from pathlib import Path
import httpx

SRC=Path(__file__).resolve().parent
WIN=sys.platform=='win32'
PLATFORM='windows' if WIN else 'linux'
DATA=Path(os.getenv('AIHUB_HOME',str(Path(os.getenv('LOCALAPPDATA' if WIN else 'XDG_DATA_HOME') or (Path.home()/('.local/share' if not WIN else 'AppData/Local')))/'AIHub'))).expanduser().absolute()
BINS={'llama':'llama-server','audio':'audiocpp_cli','sd':'sd-cli','ffmpeg':'ffmpeg','kobold':'koboldcpp'}
NAMES={'llama':'llama.cpp','audio':'audio.cpp','sd':'stable-diffusion.cpp','ffmpeg':'FFmpeg','kobold':'KoboldCpp'}
def user_dir():
    # Tests and unbundled legacy copies can run in an explicitly selected profile.
    d=DATA if getattr(sys,'frozen',False) or os.getenv('AIHUB_HOME') or (SRC/'launch.py').is_file() else SRC
    for name in ('output','workflows','models','voices','engines'):
        (d/name).mkdir(parents=True,exist_ok=True)
    if not (d/'settings.toml').exists():shutil.copyfile(SRC/'settings.toml',d/'settings.toml')
    return d

def read(p):
    if p.exists():return json.loads(p.read_text('utf-8'))
    return {}
def write(p,record):
    temp=p.with_suffix('.new')
    temp.write_text(json.dumps(record,ensure_ascii=False,indent=2),'utf-8')
    temp.replace(p)
def external_env(exe=None):
    env=dict(os.environ)
    if getattr(sys,'frozen',False):
        for k in ['LD_LIBRARY_PATH','QT_PLUGIN_PATH','QML2_IMPORT_PATH','QTWEBENGINEPROCESS_PATH','QT_QPA_PLATFORM_PLUGIN_PATH']:
            env.pop(k,None)
        if env.get('LD_LIBRARY_PATH_ORIG'):env['LD_LIBRARY_PATH']=env['LD_LIBRARY_PATH_ORIG']
    if exe and not WIN:
        p=Path(exe).absolute().parent
        if 'engines' in p.parts:
            env['LD_LIBRARY_PATH']=os.pathsep.join([str(p),str(p.parent/'lib')]+([env['LD_LIBRARY_PATH']] if env.get('LD_LIBRARY_PATH') else []))
    return env

def binary(root,cfg,key):
    loc=read(root/'library.json').get('engines',{}).get(key,'')
    if loc:
        p=Path(os.path.expanduser(loc))
        if not p.is_file():
            # Portable relocation: if user moved data dir via AIHUB_HOME / XDG_DATA_HOME, remap engines/...
            parts=p.parts
            if 'engines' in parts:
                rel=Path(*parts[parts.index('engines'):])
                cand=root/rel
                if cand.is_file():
                    loc=str(cand)
    if not loc:loc=cfg.get({'kobold':'kobold','audio':'audio_cli'}.get(key,key)) or BINS[key]
    return shutil.which(os.path.expanduser(loc))

def gguf_meta(path):
    """Read bounded GGUF v2/3 metadata (architecture, block_count, context_length)."""
    meta={'arch':'','layers':0,'ctx':0}
    with path.open('rb') as f:
        if f.read(4)!=b'GGUF' or int.from_bytes(f.read(4),'little') not in (2,3):return meta
        def uint(n=8):
            b=f.read(n)
            if len(b)!=n:raise EOFError
            return int.from_bytes(b,'little')
        def string():
            n=uint()
            if n>8192:raise ValueError
            return f.read(n).decode('utf8','replace')
        uint()
        for _ in range(min(uint(),512)):
            if f.tell()>16<<20:break
            k=string();typ=uint(4)
            if typ==8:
                value=string()
                if k=='general.architecture':meta['arch']=value.lower()
            elif typ in (4,5,10,11):
                sz=4 if typ in (4,5) else 8
                val=int.from_bytes(f.read(sz),'little',signed=(typ in (5,11)))
                if k.endswith('.block_count') and val>0:meta['layers']=val
                elif k.endswith('.context_length') and val>0:meta['ctx']=val
            elif typ==9:
                subtype=uint(4);count=uint()
                if count>512000:break
                if subtype==8:
                    for i in range(count):
                        n=uint()
                        if n>1<<20 or f.tell()>16<<20:return meta
                        f.seek(n,1)
                elif subtype in (0,1,2,3,4,5,6,7,10,11,12):
                    f.seek(count*(1,1,2,2,4,4,4,1,0,0,8,8,8)[subtype],1)
                else:break
            elif typ in (0,1,2,3,6,7,12):
                f.seek((1,1,2,2,4,4,4,1,0,0,8,8,8)[typ],1)
            else:break
    return meta

_GENERIC_TAGS={
    '1girl','1boy','2girls','solo','multiple girls','masterpiece','best quality','highres','absurdres',
    'looking at viewer','simple background','white background','smile','open mouth','closed eyes',
    'long hair','short hair','medium hair','upper body','full body','cowboy shot','portrait',
    'standing','sitting','outdoors','indoors','sky','cloud','cloudy sky','day','night',
    'breasts','small breasts','medium breasts','large breasts','blush','dress','skirt','shirt',
    'gloves','hair ornament','bangs','thighhighs','socks','shoes','hat','ribbon','bow','jewelry',
}

_KNOWN_TRIGGERS={
    'krea2_retroanime':['purple retro anime style'],
    'krea2_darkbrush':['monochrome ink wash style'],
    'krea2_dotmatrix':['monochrome stippling style'],
    'krea2_kidsdrawing':['naive expressive sketch style'],
    'krea2_neondrip':['textured abstract style'],
    'krea2_rainywindow':['rainy window style'],
    'krea2_softwatercolor':['art deco watercolor style'],
    'krea2_sunsetblur':['ethereal motion blur style'],
    'krea2_vintagetarot':['vintage tarot style'],
    'krea2_style_reference':['style reference'],
    'krea2_luminous_anime_film':['luminous anime film style'],
    'krea2_bold_inked_anime_realism':['bold inked anime realism style'],
}

def safetensors_meta(path):
    """Fast header-only (<1ms) analyzer for .safetensors checkpoints & LoRAs.
    Detects architecture (sdxl/sd15/flux/krea2), sub-family (Illustrious/NoobAI/Pony/SDXL),
    LoRA purpose category (角色/画风/细节·光影/内容·概念), and top trigger words.
    """
    p=Path(path)
    out={'arch':'unknown','family':'未知','kind':'unknown','category':'内容/概念','triggers':[],'size_mib':0}
    if not p.is_file() or p.suffix.lower()!='.safetensors':
        return out
    try:
        out['size_mib']=round(p.stat().st_size/(1024*1024))
        with p.open('rb') as f:
            n=struct.unpack('<Q',f.read(8))[0]
            if n>16<<20:return out
            hdr=json.loads(f.read(n).decode('utf-8','replace'))
    except (OSError,ValueError,struct.error):
        return out
    meta=hdr.get('__metadata__') or {}
    tkeys=[k for k in hdr.keys() if k!='__metadata__']
    sample=' '.join(tkeys[:40]).lower()
    mtxt=' '.join(str(meta.get(k,'')) for k in ('modelspec.architecture','modelspec.title','ss_base_model_version','ss_sd_model_name','ss_output_name','ss_training_comment')).lower()
    fname=p.name.lower()
    stem=p.stem.lower()
    parent=p.parent.name.lower()
    alltxt=f'{fname} {parent} {mtxt}'

    is_lora=any('lora_' in k or '.lora.' in k or 'lokr_' in k or 'loha_' in k or '.lora_a' in k.lower() or '.lora_b' in k.lower() for k in tkeys[:40])
    out['kind']='lora' if is_lora else ('diffusion' if any(k.startswith(('double_blocks','single_blocks','diffusion_model','transformer_blocks','blocks.')) for k in tkeys[:20]) or parent in ('diffusionmodels','diffusion_models','unet') else 'checkpoint')

    # 1. Detect architecture
    if 'krea2' in alltxt or 'krea_2' in alltxt or 'krea-2' in alltxt:
        out['arch']='krea2';out['family']='Krea 2'
    elif 'flux' in alltxt or 'double_blocks' in sample:
        out['arch']='flux';out['family']='Flux'
    elif any(k in sample for k in ('lora_te1_','lora_te2_','conditioner.embedders.1')) or 'sdxl' in mtxt or 'xl' in str(meta.get('modelspec.architecture','')).lower() or any(w in mtxt for w in ('illustrious','noobai','pony','animagine','sdxl')):
        out['arch']='sdxl'
        if any(w in alltxt for w in ('illustrious','illustrius','noobai','ilxl','nai-xl','wai-nsfw','hassaku','rouwei')):
            out['family']='Illustrious / NoobAI'
        elif 'pony' in alltxt:
            out['family']='Pony'
        else:
            out['family']='SDXL'
    elif 'lora_te_' in sample or 'cond_stage_model' in sample or any(w in mtxt for w in ('v1-5','sd-v1','sd1','1.5')):
        out['arch']='sd15';out['family']='SD 1.5'
    elif any(w in alltxt for w in ('illustrious','illustrius','noobai','ilxl','sdxl')):
        out['arch']='sdxl';out['family']='Illustrious / NoobAI' if any(w in alltxt for w in ('illustrious','illustrius','noobai','ilxl')) else 'SDXL'
    elif out['size_mib']>4500 and not is_lora:
        out['arch']='sdxl';out['family']='SDXL'
    elif 1500<=out['size_mib']<=3500 and not is_lora:
        out['arch']='sd15';out['family']='SD 1.5'

    # 2. Extract trigger words from ss_tag_frequency (with known official fallback)
    tag_counts={}
    raw_tf=meta.get('ss_tag_frequency')
    if isinstance(raw_tf,str) and raw_tf.startswith('{'):
        try:
            tf=json.loads(raw_tf)
            for ds in tf.values():
                if isinstance(ds,dict):
                    for tg,cnt in ds.items():
                        k=str(tg).strip()
                        if k:tag_counts[k]=tag_counts.get(k,0)+int(cnt or 0)
        except (ValueError,TypeError):
            pass
    ranked=sorted(tag_counts.items(),key=lambda x:x[1],reverse=True)
    max_cnt=ranked[0][1] if ranked else 0
    triggers=[t for t,c in ranked if t.lower() not in _GENERIC_TAGS and len(t)<=40][:5]
    if not triggers:
        for kw,tlist in _KNOWN_TRIGGERS.items():
            if kw in stem:
                triggers=list(tlist);break
    out['triggers']=triggers

    # 3. Classify LoRA purpose (角色 / 画风 / 细节/光影 / 内容/概念)
    if is_lora:
        top10=' '.join(t.lower() for t,_ in ranked[:10])
        if any(w in alltxt for w in ('detail','detailer','slider','lighting','lightshadow','shadow','skin','glossy','eye_detail','micro','aesthetic','masterpiece','quality','sharp','contrast')):
            out['category']='细节/光影'
        elif any(w in alltxt for w in ('sword','gun','animal','building','bottle','plant','book','weapon','bg','background','outfit','costume','dress','pose','prop','furniture')):
            out['category']='内容/概念'
        elif any(w in alltxt for w in ('style','pixel','watercolor','impasto','painterly','retroanime','sketch','oil','brush','niji','comic','manga','lineart','cel','aurora','nostalgia','darkbrush','dotmatrix','neondrip','rainywindow','sunsetblur','tarot')) or 'no humans' in top10:
            out['category']='画风'
        elif (any(t in tag_counts and tag_counts[t]>=max_cnt*0.5 for t in ('1girl','1boy')) and any(t in tag_counts for t in ('solo','long hair','short hair','smile','eyes'))) or parent in ('gi','characters','character','char','chars'):
            out['category']='角色'
        else:
            out['category']='内容/概念'
    return out

def lora_compatible(base_meta,lora_meta):
    """Return ('ok'|'warn'|'no', reason) for pairing a base checkpoint with a LoRA."""
    ba,la=base_meta.get('arch','unknown'),lora_meta.get('arch','unknown')
    if ba=='unknown' or la=='unknown':
        return 'warn','架构未知（请自行核对）'
    if ba!=la:
        return 'no',f"架构不兼容：{lora_meta.get('family',la)} 不能用于 {base_meta.get('family',ba)}"
    if ba=='sdxl':
        bf,lf=base_meta.get('family',''),lora_meta.get('family','')
        if (bf=='Pony')!=(lf=='Pony'):
            return 'warn',f'同属 SDXL 但子系不同（{lf} → {bf}，效果可能偏弱）'
    return 'ok','完全兼容'

def architecture(path):
    """Read a bounded prefix of GGUF v2/3 metadata; never deserialize Python objects."""
    return gguf_meta(path)['arch']

def identify(p):
    name=p.stem.lower().replace('-','').replace('_','')
    role,arch='unknown',''
    groups={s.lower() for s in p.parent.parts}
    if groups&{'loras','lora','vae','clip','text_encoders','textencoders','embeddings','controlnet','upscale','realesrgan','diffusionmodels','diffusion_models'} or any(s in name for s in ('mmproj','lora','vocoder','tokenizer','umt5')):
        return 'part','辅助权重'
    if p.suffix.lower()=='.gguf':
        try:arch=architecture(p)
        except (OSError,ValueError,EOFError):pass
        if 'voicedesign' in name and 'qwen' in name:role='design'
        elif 'tts' in name or 'voxcpm' in name or 'audio' in arch or 'tts' in arch:role='unknown'
        elif arch in ('clip','whisper','bert','t5','stable-diffusion','flux'):role='part'
        elif arch.startswith(('llama','mistral','gemma','qwen','phi','gpt','falcon','starcoder','deepseek','yi','internlm','command-r','mixtral','minicpm','glm','baichuan','granite')):role='chat'
    if p.suffix.lower()=='.safetensors':
        try:
            with p.open('rb') as f:
                n=int.from_bytes(f.read(8),'little')
                if 0<n<=8388608:
                    keys=json.loads(f.read(n))
                    if any('lora_' in k.lower() or 'lora.' in k.lower() for k in keys):role='part'
                    elif any(k.startswith('model.diffusion_model.') for k in keys) and any(k.startswith(('cond_stage_model.','conditioner.')) for k in keys):role='sd'
        except (ValueError,TypeError,OSError,RecursionError):pass
    return role,arch or p.suffix[1:].upper()

def inventory(folders,files):
    found={};seen=set()
    skip={'voiceoutput','voicelibrary','voices','参考音频','node_modules','__pycache__','site-packages','venv','env','output','outputs','cache'}
    def add(p):
        if p.suffix.lower() not in ('.gguf','.safetensors') or p.is_symlink() or not p.is_file():return
        if any(s.lower() in skip for s in p.parts):return
        r,a=identify(p)
        found[str(p.absolute())]={'role':r,'type':a,'mb':p.stat().st_size//1048576}
    for folder in folders:
        base=Path(folder).resolve()
        if base in (Path(base.anchor),Path.home()) or any(s.lower() in skip for s in base.parts):continue
        for name,dirs,names in os.walk(base,followlinks=False):
            p=Path(name)
            if name in seen:dirs.clear();continue
            seen.add(name)
            if len(seen)>20000:raise ValueError('扫描超过两万个目录，请选择更具体的模型目录。')
            dirs[:]=[s for s in dirs if not s.startswith('.') and s.lower() not in skip and not (p/s).is_symlink()]
            for n in names:add(p/n)
    for f in files:add(Path(f))
    return found

def installed(root,role):
    result={}
    for path,meta in read(root/'library.json').get('models',{}).items():
        p=Path(path)
        if meta['role']==role and p.is_file():
            key=p.name
            i=2
            while key in result:
                key=f'{i} · {p.name}';i+=1
            result[key]=p
    return result

def packages():
    if platform.machine().lower() not in ('amd64','x86_64'):return []
    return [p for p in json.loads((SRC/'packages.json').read_text('utf-8')) if p['platform']==PLATFORM]
def download(a,target,report):
    h=hashlib.sha256()
    with httpx.stream('GET',a['url'],follow_redirects=True,timeout=50) as res,target.open('wb') as out:
        res.raise_for_status()
        if res.url.scheme!='https':raise ValueError('下载链接无效')
        for b in res.iter_bytes(256*1024):
            if out.tell()+len(b)>a['size']:raise ValueError('文件超出清单大小')
            h.update(b);out.write(b);report(len(b))
    if h.hexdigest()!=a['sha']:raise ValueError('SHA-256 校验失败，已放弃安装。')
def unpack(src,folder):
    if zipfile.is_zipfile(src):
        with zipfile.ZipFile(src) as z:
            for entry in z.infolist():
                if not (folder/entry.filename).resolve().is_relative_to(folder.resolve()):raise ValueError('压缩包路径无效')
            z.extractall(folder)
    else:
        with tarfile.open(src) as t:t.extractall(folder,filter='data')
def install(root,p,report,fetch=download):
    if p not in packages():raise ValueError('找不到该平台的官方包')
    d=root/'engines';d.mkdir(exist_ok=True)
    dest=d/(p['engine']+'-'+p['release']+'-'+p['backend'].replace(' ',''))
    def locate(base):
        name=BINS[p['engine']]+('.exe' if WIN else '')
        file=next(base.rglob(name),None)
        if not file or not file.is_file():raise ValueError('安装包缺少 '+name)
        return file
    if dest.exists():return locate(dest)
    if shutil.disk_usage(d).free<sum(a['size'] for a in p['assets'])*4:raise ValueError('剩余空间不足，需预留解压空间。')
    with tempfile.TemporaryDirectory(dir=d) as tmp:
        tmp=Path(tmp);stage=tmp/'bundle';stage.mkdir()
        for a in p['assets']:
            src=tmp/'pack'
            fetch(a,src,report)
            unpack(src,stage);src.unlink()
        exe=locate(stage);exe.chmod(0o755)
        if p['backend'].startswith('CUDA'):
            for lib in stage.rglob('*'):
                if lib.is_file() and ('.so' in lib.name or lib.suffix.lower()=='.dll') and lib.parent!=exe.parent:
                    out=exe.parent/lib.name
                    if not out.exists():shutil.copy2(lib,out)
        stage.rename(dest)
    return locate(dest)
