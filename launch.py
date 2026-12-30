"""Single executable for desktop, local worker and MCP stdio."""
import os,sys,multiprocessing
def _guard_stdio(service=False):
    if sys.stdout is not None and sys.stderr is not None:
        return
    if service:
        from enginekit import user_dir
        log = (user_dir()/'output'/'service.log').open('a', encoding='utf-8', buffering=1)
        if sys.stdout is None: sys.stdout = log
        if sys.stderr is None: sys.stderr = log
    else:
        sink = open(os.devnull, 'w', encoding='utf-8')
        if sys.stdout is None: sys.stdout = sink
        if sys.stderr is None: sys.stderr = sink

if __name__=='__main__':
    multiprocessing.freeze_support()
    os.umask(0o077)
    if '--service' in sys.argv:
        _guard_stdio(service=True)
        import hub
        hub.serve()
    elif '--mcp' in sys.argv:
        import bridge
        bridge.mcp.run()
    else:
        _guard_stdio(service=False)
        import desktop
        desktop.run()
