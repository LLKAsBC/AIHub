"""Single executable for desktop, local worker and MCP stdio."""
import os,sys,multiprocessing
if __name__=='__main__':
    multiprocessing.freeze_support()
    os.umask(0o077)
    if '--service' in sys.argv:
        import hub
        hub.serve()
    elif '--mcp' in sys.argv:
        import bridge
        bridge.mcp.run()
    else:
        import desktop
        desktop.run()
