"""Assemble a Windows x64 portable folder. Inputs are pinned to CPython 3.12 ABI."""
from pathlib import Path
import shutil,sys,zipfile
source=Path(__file__).resolve().parents[1]
build=Path(sys.argv[1]).resolve()
bundle=build/'AIHub-Windows-1.0'
app=bundle/'app';deps=bundle/'runtime';app.mkdir(parents=True,exist_ok=True)
shutil.copy2(build/'AIHub.exe',bundle/'AIHub.exe')
with zipfile.ZipFile(build/'winpy.zip') as z:z.extractall(deps)
(deps/'python312._pth').write_text('python312.zip\n.\n../app\nLib/site-packages\nLib/site-packages/win32\nLib/site-packages/win32/lib\nLib/site-packages/pywin32_system32\nimport site\n',encoding='ascii')
libs=deps/'Lib/site-packages'
def ignore(d,names):
    skip={'__pycache__','tests','test','examples','*.pdb','scripts','bin'} if Path(d).name!='PySide6' else {'metatypes','typesystems','glue','scripts','__pycache__'}
    return [n for n in names if n in skip or n.endswith(('.pdb','.pyi'))]
shutil.copytree(build/'winlibs',libs,ignore=ignore,dirs_exist_ok=True)
for p in [*source.glob('*.py'),source/'settings.toml',source/'packages.json']:shutil.copy2(p,app/p.name)
if (source/'assets'/'icons').is_dir():shutil.copytree(source/'assets'/'icons',app/'assets'/'icons',dirs_exist_ok=True)
if (source/'README.md').exists():shutil.copy2(source/'README.md',bundle/'README.md')
if (source/'THIRD-PARTY.txt').exists():shutil.copy2(source/'THIRD-PARTY.txt',bundle)
if (source/'LICENSE').exists():shutil.copy2(source/'LICENSE',bundle)
if (source/'presets').is_dir():shutil.copytree(source/'presets',bundle/'presets',dirs_exist_ok=True)
if (source/'docs').is_dir():shutil.copytree(source/'docs',bundle/'docs',dirs_exist_ok=True)
print('Windows x64',bundle)
