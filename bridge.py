"""Local stdio bridge. The desktop service owns the only work queue."""
from pathlib import Path
from enginekit import user_dir
from typing import Literal
import httpx
from mcp.server.fastmcp import FastMCP

mcp=FastMCP('AIHub')
def call(route,body=None):
    try:
        key=(user_dir()/'.session').read_text().strip()
        response=httpx.request('GET' if body is None else 'POST','http://127.0.0.1:8766/api/'+route,
                               headers={'x-hub':key},json=body,trust_env=False,timeout=10)
    except (OSError,httpx.HTTPError):
        return {'error':'请先启动 AIHub 桌面版，再重试。'}
    if response.is_error:
        return {'error':response.text[:350]}
    return response.json()

@mcp.tool()
def hub_status() -> dict:
    """列出 GPU、模型、参考 WAV 文件名、已批准的 ComfyUI 模板和近期任务。"""
    return call('status')

@mcp.tool()
def submit_speech(mode:Literal['base','design'],text:str,reference_wav:str='',description_or_transcript:str='')->dict:
    """提交配音，返回任务 id。默认选 design，提供声线描述，无需录音；base 仅在桌面明确启用后可用。"""
    return call('jobs',dict(kind=mode,text=text,asset=reference_wav,detail=description_or_transcript))

@mcp.tool()
def submit_image(workflow:str,prompt:str)->dict:
    """仅使用 hub_status 返回的本地工作流文件名和正向提示词，返回任务 id。"""
    return call('jobs',dict(kind='image',asset=workflow,text=prompt))

@mcp.tool()
def ask_local_model(text:str)->dict:
    """使用桌面已启用的 KoboldCpp 执行一次单轮问答，返回任务 id。"""
    return call("jobs",dict(kind="chat",text=text))

@mcp.tool()
def service_models(service:str="invoke")->dict:
    """读取 hub_status 的 services 中已配置的本机工具模型和 LoRA。使用返回的 id 提交。"""
    if service!='invoke' and not (service.startswith('ext_') and len(service)==12 and all(x in '0123456789abcdef' for x in service[4:])):
        return {'error':'无效服务编号'}
    return call('providers/'+service)

@mcp.tool()
def invoke_image(model_id:str,prompt:str,negative:str='',lora_id:str='',strength:float=0.8,
                 width:int=1024,height:int=1024,steps:int=25,seed:int=-1,cfg_scale:float=6.0)->dict:
    """使用已启用的 InvokeAI 进行 SDXL 或 SD 1.5 文生图，请先调用 service_models 获取 id。"""
    return call('jobs',dict(kind='invoke',asset=model_id,text=prompt,detail=negative,lora=lora_id,strength=strength,
                            width=width,height=height,steps=steps,seed=seed,cfg_scale=cfg_scale))

@mcp.tool()
def ask_service(service:str,model_id:str,text:str)->dict:
    """向桌面已启用的本机对话服务提交单轮提问，service 必须是已登记的 ext_ 编号。"""
    if not service.startswith('ext_'):return {'error':'非对话服务'}
    return call('jobs',dict(kind=service,asset=model_id,text=text))

def action(uid,cancel=False):
    if len(uid)!=32 or any(x not in '0123456789abcdef' for x in uid):
        return {'error':'无效任务 id'}
    return call('jobs/'+uid+('/cancel' if cancel else ''),{} if cancel else None)

@mcp.tool()
def job_status(job_id:str)->dict:
    """按任务 id 查询状态与本地成品路径。"""
    return action(job_id)

@mcp.tool()
def cancel_waiting(job_id:str)->dict:
    """取消排队任务，不打断正在运行的程序。"""
    return action(job_id,True)

if __name__=='__main__':
    mcp.run(transport='stdio')
