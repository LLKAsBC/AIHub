"""Turn a PyInstaller onedir build into an AppImage using the type-2 runtime."""
from pathlib import Path
import shutil,subprocess,sys,os
src=Path(__file__).resolve().parents[1]
app=Path(sys.argv[1]).resolve()
runtime=Path(sys.argv[2]).resolve()
out=Path(sys.argv[3]).resolve()
(app/'AppRun').unlink(missing_ok=True)
(app/'AppRun').symlink_to('AIHub')
(app/'AIHub.desktop').write_text('[Desktop Entry]\nType=Application\nName=AIHub\nExec=AIHub\nIcon=applications-science\nTerminal=false\nCategories=Utility;\n')
for doc in ('README.txt','THIRD-PARTY.txt'):
    if (src/doc).exists():shutil.copy2(src/doc,app/doc)
out.unlink(missing_ok=True)
subprocess.run(['mksquashfs',str(app),str(out),'-offset',str(runtime.stat().st_size),'-noappend','-comp','zstd','-Xcompression-level','12','-all-root','-processors','3','-no-progress'],check=True)
with out.open('r+b') as f:f.write(runtime.read_bytes())
out.chmod(0o755)
print(out,out.stat().st_size)
