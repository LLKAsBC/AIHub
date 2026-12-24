from pydantic import BaseModel,Field,ConfigDict
from typing import Literal

class Load(BaseModel):
    model_config=ConfigDict(extra='forbid')
    engine:Literal['llama','kobold']='kobold'
    ctx:int=Field(16384,ge=256,le=262144)
    layers:int=Field(-1,ge=-1,le=256)
    threads:int=Field(0,ge=0,le=256)
    batch:int=Field(512,ge=32,le=4096)
    flash:Literal['auto','on','off']='on'
    kv:Literal['f16','q8_0','q4_0']='q8_0'
    backend:Literal['cuda','cpu','vulkan']='cuda'
    mmproj:str=''

class Inference(BaseModel):
    model_config=ConfigDict(extra='forbid')
    temperature:float=Field(.7,ge=0,le=2)
    top_p:float=Field(.95,ge=.01,le=1)
    top_k:int=Field(40,ge=0,le=500)
    min_p:float=Field(.05,ge=0,le=1)
    repeat_penalty:float=Field(1.1,ge=.5,le=2)
    max_tokens:int=Field(2048,ge=1,le=65536)
    seed:int=Field(-1,ge=-1,le=2147483647)
    sampler:Literal['euler','euler_a','heun','dpm++2m','dpm++2m_sde','lcm']='euler_a'
    language:Literal['','zh','en','ja','ko','de','fr','es']=''
    chunk:int=Field(0,ge=0,le=8192)
    steps:int=Field(24,ge=1,le=100)
    cfg:float=Field(7,ge=.1,le=30)
    width:int=Field(768,ge=256,le=1536,multiple_of=8)
    height:int=Field(768,ge=256,le=1536,multiple_of=8)
    comfy_override:bool=False
    def sampling(self):
        result=self.model_dump(include={'temperature','top_k','top_p','min_p','repeat_penalty','max_tokens'})
        if self.seed>=0:result['seed']=self.seed
        return result
