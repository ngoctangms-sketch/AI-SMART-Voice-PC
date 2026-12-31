using System;
using System.Collections.Generic;
using System.Runtime.InteropServices;
using System.Text;
public static class MeoAppsNative {
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] struct TrustFile {
        public uint size; [MarshalAs(UnmanagedType.LPWStr)] public string path; public IntPtr file, subject;
    }
    [StructLayout(LayoutKind.Sequential,CharSet=CharSet.Unicode)] struct TrustData {
        public uint size; public IntPtr callback,sip; public uint ui,revocation,choice; public IntPtr info;
        public uint state; public IntPtr stateData; [MarshalAs(UnmanagedType.LPWStr)] public string url;
        public uint flags,context;
    }
    [DllImport("wintrust.dll",ExactSpelling=true)] static extern int WinVerifyTrust(IntPtr hwnd,ref Guid action,ref TrustData data);
    public static string Signature(string path) {
        var file=new TrustFile();file.size=(uint)Marshal.SizeOf(typeof(TrustFile));file.path=path;
        IntPtr pointer=Marshal.AllocHGlobal(Marshal.SizeOf(typeof(TrustFile)));
        try {
            Marshal.StructureToPtr(file,pointer,false);
            var data=new TrustData();data.size=(uint)Marshal.SizeOf(typeof(TrustData));data.ui=2;data.choice=1;data.info=pointer;
            data.flags=0x1000; // WTD_CACHE_ONLY_URL_RETRIEVAL: no network certificate downloads.
            Guid action=new Guid("00AAC56B-CD44-11d0-8CC2-00C04FC295EE");
            int code=WinVerifyTrust(new IntPtr(-1),ref action,ref data);
            if(code==0)return "Valid";
            if(code==unchecked((int)0x80096010))return "HashMismatch";
            if(code==unchecked((int)0x800B0100))return "NotSigned";
            return "Unverified";
        } finally {Marshal.DestroyStructure(pointer,typeof(TrustFile));Marshal.FreeHGlobal(pointer);}
    }
    public delegate bool EnumProc(IntPtr hwnd, IntPtr unused);
    [DllImport("user32.dll")] static extern bool EnumWindows(EnumProc callback, IntPtr unused);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr hwnd, uint flag);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr hwnd);
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hwnd, int state);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr hwnd);
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr handle);
    [DllImport("kernel32.dll",CharSet=CharSet.Unicode)] static extern int GetApplicationUserModelId(IntPtr process, ref uint size, StringBuilder value);
    public static long[] Windows() {
        var items=new List<long>();
        EnumWindows(delegate(IntPtr hwnd, IntPtr u) { if(IsWindowVisible(hwnd)&&GetWindow(hwnd,4)==IntPtr.Zero&&items.Count<512)items.Add(hwnd.ToInt64());return true; },IntPtr.Zero);
        return items.ToArray();
    }
    public static string AppId(uint pid) {
        IntPtr process=OpenProcess(0x1000,false,pid);
        if(process==IntPtr.Zero)return "";
        try {uint size=512;var text=new StringBuilder(512);return GetApplicationUserModelId(process,ref size,text)==0?text.ToString():"";}
        finally {CloseHandle(process);}
    }
}
