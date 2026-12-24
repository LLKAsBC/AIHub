"""Declarative, loopback-only service profiles and dynamic sidebar cards."""
import re

BUILTINS={
    'chat':('对话','GGUF · 语言模型','#8ae3cd'),
    'sd':('图像','Safetensors · SD.cpp','#b99cff'),
    'image':('工作流','ComfyUI · 图像工作流','#b8a4ff'),
    'invoke':('画布生图','InvokeAI · SDXL','#f6bc78'),
    'base':('Qwen3-TTS','参考配音','#79caff'),
    'design':('配音','GGUF · VoiceDesign','#ed9fc5'),
    'dubbing':('角色配音','GPT-SoVITS · 工作室','#f5a97f'),
}

KIND_COLORS={
    'chat':'#8ae3cd',
    'sd':'#b99cff',
    'image':'#b8a4ff',
    'invoke':'#f6bc78',
    'base':'#79caff',
    'design':'#ed9fc5',
    'dubbing':'#f5a97f',
    'openai':'#91b5fb',
    'a1111':'#f3a6c8',
    'openai_tts':'#7bdff2',
    'custom_web':'#a6e3a1',
}

KIND_LABELS={
    'chat':'本地对话 (KoboldCpp / llama.cpp)',
    'image':'ComfyUI 图像工作流',
    'invoke':'InvokeAI 画布生图',
    'sd':'SD.cpp 轻量生图',
    'design':'audio.cpp 声线配音',
    'base':'audio.cpp 参考配音',
    'dubbing':'GPT-SoVITS / VoiceStudio 角色配音',
    'openai':'OpenAI 兼容对话 (Ollama / LM Studio / vLLM)',
    'a1111':'A1111 / Forge / SD.Next 生图',
    'openai_tts':'OpenAI 兼容配音 (Kokoro / CosyVoice / IndexTTS)',
    'custom_web':'自定义本地 WebUI 托管服务',
}

def _check_name(name):
    name=str(name or '').strip()
    if not name or len(name)>36 or not name.isprintable():
        raise ValueError('工具名称为空、过长或含无效字符。')
    return name

def prepare(cfg):
    for k,v in dict(
        v_sd=4096,invoke_port=9090,v_invoke=4608,invoke_exe='',invoke_root='',
        gsv_dir='',voice_studio_dir='',gsv_port=9880,studio_port=9888,v_dubbing=3072,audio_out='',
        low_ram_comfy=True,extra=[],economy=True,tray=False,enable_ref=False,
    ).items():
        cfg.setdefault(k,v)

    ports=[8766]
    slots={}
    custom_services={}

    # New dynamic card mode: when 'cards' key exists in cfg (default for desktop 1.0),
    # sidebar starts empty and only shows user/discovered cards.
    if 'cards' in cfg and isinstance(cfg['cards'],list):
        used_ports={8766}
        for raw in cfg['cards']:
            if not isinstance(raw,dict):continue
            cid=str(raw.get('id','')).strip()
            kind=str(raw.get('kind',cid)).strip()
            if not cid or kind not in KIND_COLORS:continue
            name=_check_name(raw.get('name') or BUILTINS.get(kind,(kind,))[0])
            tag=str(raw.get('tag') or BUILTINS.get(kind,('',KIND_LABELS.get(kind,'')))[1]).strip()[:48]
            color=str(raw.get('color') or KIND_COLORS.get(kind,'#8ae3cd'))
            if kind in BUILTINS:
                key=kind
                if key in slots:continue
                slots[key]=(name,tag,color)
                if key=='chat':ports.append(int(cfg['kport']))
                elif key=='image':ports.append(int(cfg['comfy_port']))
                elif key=='invoke':ports.append(int(cfg['invoke_port']))
                elif key=='dubbing':ports.extend([int(cfg['gsv_port']),int(cfg['studio_port'])])
            else:
                if not re.fullmatch(r'ext_[0-9a-f]{8}',cid) or cid in slots:
                    raise ValueError('自定义工具编号无效或重复：'+cid)
                port=int(raw.get('port',0))
                budget=int(raw.get('budget',4096))
                if not 1024<=port<=65535 or port in used_ports:
                    raise ValueError(f'{name} 的端口 {port} 无效或冲突。')
                if not 0<=budget<=131072:
                    raise ValueError(f'{name} 的显存预算无效。')
                slots[cid]=(name,tag,color)
                ports.append(port);used_ports.add(port)
                cfg['v_'+cid]=budget
                custom_services[cid]=dict(
                    id=cid,protocol=kind,name=name,tag=tag,port=port,budget=budget,
                    cmd=str(raw.get('cmd','')).strip(),cwd=str(raw.get('cwd','')).strip(),
                )
        # Also include legacy cfg['extra'] entries if not already in cards
        for slot in cfg.get('extra',[]):
            cid=slot.get('id','')
            if cid and cid not in slots:
                name=_check_name(slot.get('name',''))
                proto=slot.get('protocol','openai')
                port=int(slot.get('port',0))
                budget=int(slot.get('budget',4096))
                if not re.fullmatch(r'ext_[0-9a-f]{8}',cid):continue
                slots[cid]=(name,slot.get('tag') or KIND_LABELS.get(proto,'本地服务'),KIND_COLORS.get(proto,'#91b5fb'))
                ports.append(port)
                cfg['v_'+cid]=budget
                custom_services[cid]=dict(id=cid,protocol=proto,name=name,tag=slot.get('tag',''),port=port,budget=budget,cmd=slot.get('cmd',''),cwd=slot.get('cwd',''))
        cfg['_custom']=custom_services
        if len(set(ports))!=len(ports) or not all(type(p)==int and 1024<=p<=65535 for p in ports):
            raise ValueError('各服务端口必须不同，范围 1024–65535，其中 8766 由 AIHub 占用。')
        return slots

    # Legacy mode (for headless tests & old configs without 'cards')
    ports=[8766,cfg['kport'],cfg['comfy_port'],cfg['invoke_port']]
    slots=dict(BUILTINS)
    if not cfg['enable_ref']:slots.pop('base',None)
    if not (cfg.get('gsv_dir') or cfg.get('voice_studio_dir')):
        slots.pop('dubbing',None)
    else:
        ports.extend([cfg['gsv_port'],cfg['studio_port']])
    for slot in cfg['extra']:
        key=slot['id']
        name=_check_name(slot['name'])
        proto=slot.get('protocol','openai')
        if not re.fullmatch(r'ext_[0-9a-f]{8}',key) or key in slots:
            raise ValueError('工具编号无效或重复')
        if name.casefold() in [n[0].casefold() for n in slots.values()]:
            raise ValueError('工具名称为空、过长或与已有工具重复。')
        if proto not in ('openai','a1111','openai_tts','custom_web') or not 0<=slot['budget']<=131072:
            raise ValueError('工具类型或显存预算无效。')
        slots[key]=(name,slot.get('tag') or KIND_LABELS.get(proto,'本地服务'),KIND_COLORS.get(proto,'#91b5fb'))
        ports.append(slot['port'])
        cfg['v_'+key]=slot['budget']
        custom_services[key]=dict(id=key,protocol=proto,name=name,tag=slot.get('tag',''),port=slot['port'],budget=slot['budget'],cmd=slot.get('cmd',''),cwd=slot.get('cwd',''))
    cfg['_custom']=custom_services
    if len(set(ports))!=len(ports) or not all(type(p)==int and 1024<=p<=65535 for p in ports):
        raise ValueError('各服务端口必须不同，范围 1024–65535，其中 8766 由 AIHub 占用。')
    return slots
