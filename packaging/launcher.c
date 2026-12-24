#define UNICODE
#define _UNICODE
#include <windows.h>
#include <wchar.h>
static WCHAR home[32768], python[32768], command[32768];
int WINAPI wWinMain(HINSTANCE inst, HINSTANCE prior, PWSTR args,int show){
    DWORD n=GetModuleFileNameW(NULL,home,32768);
    if(!n || n>=32500) return 1;
    *wcsrchr(home,L'\\')=0;
    swprintf(python,32768,L"%ls\\runtime\\python.exe",home);
    const WCHAR *option=wcscmp(args,L"--mcp")==0?L"--mcp":wcscmp(args,L"--service")==0?L"--service":L"";
    if(swprintf(command,32768,L"\"%ls\" -X utf8 \"%ls\\app\\launch.py\" %ls",python,home,option)<0)return 1;
    STARTUPINFOW si={0};si.cb=sizeof(si);
    PROCESS_INFORMATION pi={0};
    if(!CreateProcessW(python,command,NULL,NULL,TRUE,CREATE_NO_WINDOW,NULL,home,&si,&pi)){
        MessageBoxW(NULL,L"Extract the entire AIHub archive before starting.",L"AIHub",MB_ICONERROR);return 1;}
    CloseHandle(pi.hThread);
    WaitForSingleObject(pi.hProcess,INFINITE);
    DWORD code=0;GetExitCodeProcess(pi.hProcess,&code);CloseHandle(pi.hProcess);
    if(code && !*option)MessageBoxW(NULL,L"AIHub startup failed. Check the AIHub output folder in LocalAppData.",L"AIHub",MB_ICONERROR);
    return (int)code;
}
