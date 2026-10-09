using System;
using System.Runtime.InteropServices;
using System.Text;
using System.ComponentModel;
namespace Rc8Package {
public sealed class ChildJob : IDisposable {
    IntPtr job, process;
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Unicode)] struct STARTUPINFO {
        public int cb; public string reserved, desktop, title; public int x,y,xSize,ySize,xChars,yChars,fill,flags; public short show,reserved2; public IntPtr ptrReserved2,inHandle,outHandle,errHandle;
    }
    [StructLayout(LayoutKind.Sequential)] struct PROCESSINFO { public IntPtr process,thread; public uint pid,tid; }
    [DllImport("kernel32.dll",SetLastError=true,CharSet=CharSet.Unicode)] static extern IntPtr CreateJobObject(IntPtr attrs,string name);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool SetInformationJobObject(IntPtr job,int info,IntPtr buffer,uint length);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool QueryInformationJobObject(IntPtr job,int info,IntPtr buffer,uint length,IntPtr returned);
    [DllImport("kernel32.dll",SetLastError=true,CharSet=CharSet.Unicode)] static extern bool CreateProcess(string app,StringBuilder command,IntPtr pa,IntPtr ta,bool inherit,uint flags,IntPtr env,string cwd,ref STARTUPINFO si,out PROCESSINFO pi);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool AssignProcessToJobObject(IntPtr job,IntPtr process);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint ResumeThread(IntPtr thread);
    [DllImport("kernel32.dll",SetLastError=true)] static extern uint WaitForSingleObject(IntPtr handle,uint ms);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool GetExitCodeProcess(IntPtr process,out uint code);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateProcess(IntPtr process,uint code);
    [DllImport("kernel32.dll",SetLastError=true)] static extern bool TerminateJobObject(IntPtr job,uint code);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    static void Check(bool ok) { if (!ok) throw new Win32Exception(Marshal.GetLastWin32Error()); }
    public ChildJob() {
        if (IntPtr.Size != 8) throw new InvalidOperationException("64-bit PowerShell required");
        job=CreateJobObject(IntPtr.Zero,null); Check(job!=IntPtr.Zero);
        IntPtr p=Marshal.AllocHGlobal(144);
        try { for(int i=0;i<144;i++) Marshal.WriteByte(p,i,0); Marshal.WriteInt32(p,16,0x2000); Check(SetInformationJobObject(job,9,p,144)); }
        catch { CloseHandle(job); job=IntPtr.Zero; throw; }
        finally { Marshal.FreeHGlobal(p); }
    }
    public void Start(string exe,string cwd,string environment) {
        STARTUPINFO si=new STARTUPINFO(); si.cb=Marshal.SizeOf(si); PROCESSINFO pi;
        IntPtr env=Marshal.StringToHGlobalUni(environment);
        try {
            Check(CreateProcess(exe,new StringBuilder("\""+exe+"\""),IntPtr.Zero,IntPtr.Zero,false,0x08000404,env,cwd,ref si,out pi));
            process=pi.process;
            try { Check(AssignProcessToJobObject(job,process)); Check(ResumeThread(pi.thread)!=0xffffffff); }
            catch { TerminateProcess(process,1); WaitForSingleObject(process,10000); throw; }
            finally { CloseHandle(pi.thread); }
        } finally { Marshal.FreeHGlobal(env); }
    }
    uint Active() {
        IntPtr p=Marshal.AllocHGlobal(48);
        try { Check(QueryInformationJobObject(job,1,p,48,IntPtr.Zero)); return unchecked((uint)Marshal.ReadInt32(p,40)); }
        finally { Marshal.FreeHGlobal(p); }
    }
    public int Wait() {
        uint wait=WaitForSingleObject(process,0xffffffff); if(wait!=0) throw new Win32Exception(Marshal.GetLastWin32Error());
        uint code; Check(GetExitCodeProcess(process,out code));
        DateTime deadline=DateTime.UtcNow.AddSeconds(30);
        while(Active()!=0) { if(DateTime.UtcNow>deadline) throw new TimeoutException("Owned children did not exit normally"); System.Threading.Thread.Sleep(25); }
        return unchecked((int)code);
    }
    public void Dispose() {
        if(job!=IntPtr.Zero) {
            try { if(Active()!=0) { Check(TerminateJobObject(job,1)); DateTime deadline=DateTime.UtcNow.AddSeconds(10); while(Active()!=0) { if(DateTime.UtcNow>deadline) throw new TimeoutException("Owned cleanup did not empty"); System.Threading.Thread.Sleep(25); } } }
            finally { CloseHandle(job); job=IntPtr.Zero; if(process!=IntPtr.Zero) { CloseHandle(process); process=IntPtr.Zero; } }
        }
    }
}}
