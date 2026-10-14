using System;
using System.Runtime.InteropServices;

public static class MeoControlNative {
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)] public static extern int GetClassName(IntPtr hwnd, System.Text.StringBuilder value, int size);
    [DllImport("user32.dll")] public static extern short GetAsyncKeyState(int key);
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr hwnd, int command);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr hwnd, out RECT rect);
    [DllImport("user32.dll")] public static extern IntPtr MonitorFromWindow(IntPtr hwnd, uint flags);
    [DllImport("user32.dll")] public static extern bool GetMonitorInfo(IntPtr monitor, ref MONITORINFO info);
    [DllImport("user32.dll", SetLastError=true)] static extern uint SendInput(uint count, INPUT[] inputs, int size);
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int Left,Top,Right,Bottom; }
    [StructLayout(LayoutKind.Sequential)] public struct MONITORINFO { public uint Size; public RECT Monitor,Work; public uint Flags; }
    [StructLayout(LayoutKind.Sequential)] struct KEYBOARD { public ushort Key,Scan; public uint Flags,Time; public UIntPtr Extra; }
    [StructLayout(LayoutKind.Sequential)] struct MOUSE { public int X,Y; public uint Data,Flags,Time; public UIntPtr Extra; }
    [StructLayout(LayoutKind.Explicit)] struct UNION { [FieldOffset(0)] public KEYBOARD Keyboard; [FieldOffset(0)] public MOUSE Mouse; }
    [StructLayout(LayoutKind.Sequential)] struct INPUT { public uint Type; public UNION Data; }
    public static void Check(IntPtr hwnd) {
        if (hwnd == IntPtr.Zero || GetForegroundWindow() != hwnd) throw new InvalidOperationException("Foreground changed; skipped.");
        foreach (int key in new int[]{0x10,0x11,0x12,0x5B,0x5C,0x01,0x02})
            if ((GetAsyncKeyState(key) & 0x8000) != 0) throw new InvalidOperationException("Keyboard or mouse is in use; skipped.");
    }
    public static void Chord(IntPtr hwnd, params ushort[] keys) {
        Check(hwnd);
        INPUT[] inputs = new INPUT[keys.Length * 2];
        for (int i=0; i<keys.Length; i++) {
            inputs[i].Type=1; inputs[i].Data.Keyboard.Key=keys[i];
            if(keys[i]>=0x21 && keys[i]<=0x28) inputs[i].Data.Keyboard.Flags=1;
            int j=keys.Length+i;
            inputs[j].Type=1; inputs[j].Data.Keyboard.Key=keys[keys.Length-1-i]; inputs[j].Data.Keyboard.Flags=(uint)(2 | (keys[keys.Length-1-i]>=0x21 && keys[keys.Length-1-i]<=0x28 ? 1 : 0));
        }
        if (SendInput((uint)inputs.Length,inputs,Marshal.SizeOf(typeof(INPUT))) != inputs.Length) {
            INPUT[] release=new INPUT[keys.Length];
            Array.Copy(inputs,keys.Length,release,0,keys.Length);
            SendInput((uint)release.Length,release,Marshal.SizeOf(typeof(INPUT)));
            throw new InvalidOperationException("Windows did not accept the complete shortcut.");
        }
    }
    public static bool Fullscreen(IntPtr hwnd) {
        RECT rect; if (!GetWindowRect(hwnd, out rect)) throw new InvalidOperationException("Unknown window bounds.");
        MONITORINFO info = new MONITORINFO(); info.Size=(uint)Marshal.SizeOf(typeof(MONITORINFO));
        if (!GetMonitorInfo(MonitorFromWindow(hwnd,2), ref info)) throw new InvalidOperationException("Unknown monitor.");
        return Math.Abs(rect.Left-info.Monitor.Left)<=1 && Math.Abs(rect.Top-info.Monitor.Top)<=1
            && Math.Abs(rect.Right-info.Monitor.Right)<=1 && Math.Abs(rect.Bottom-info.Monitor.Bottom)<=1;
    }
    public static void Audio(IntPtr hwnd, string action) {
        Check(hwnd);
        IMMDeviceEnumerator enumerator=(IMMDeviceEnumerator)new DeviceEnumerator();
        IMMDevice device=null; object endpoint=null;
        try {
            Marshal.ThrowExceptionForHR(enumerator.GetDefaultAudioEndpoint(0,1,out device));
            Guid id=typeof(IAudioEndpointVolume).GUID;
            Marshal.ThrowExceptionForHR(device.Activate(ref id,23,IntPtr.Zero,out endpoint));
            IAudioEndpointVolume volume=(IAudioEndpointVolume)endpoint;
            Guid context=Guid.Empty;
            if (action=="mute" || action=="unmute") {
                Check(hwnd); Marshal.ThrowExceptionForHR(volume.SetMute(action=="mute",ref context));
            } else {
                float level; Marshal.ThrowExceptionForHR(volume.GetMasterVolumeLevelScalar(out level));
                float next=Math.Max(0,Math.Min(1,level+(action=="volume_up" ? 0.1f : -0.1f)));
                Check(hwnd); Marshal.ThrowExceptionForHR(volume.SetMasterVolumeLevelScalar(next,ref context));
            }
        } finally {
            if(endpoint!=null)Marshal.ReleaseComObject(endpoint);
            if(device!=null)Marshal.ReleaseComObject(device);
            Marshal.ReleaseComObject(enumerator);
        }
    }
    public static double[] ReadAudio() {
        IMMDeviceEnumerator enumerator=(IMMDeviceEnumerator)new DeviceEnumerator();
        IMMDevice device=null; object endpoint=null;
        try {
            Marshal.ThrowExceptionForHR(enumerator.GetDefaultAudioEndpoint(0,1,out device));
            Guid id=typeof(IAudioEndpointVolume).GUID;
            Marshal.ThrowExceptionForHR(device.Activate(ref id,23,IntPtr.Zero,out endpoint));
            IAudioEndpointVolume volume=(IAudioEndpointVolume)endpoint;
            float level; bool muted;
            Marshal.ThrowExceptionForHR(volume.GetMasterVolumeLevelScalar(out level));
            Marshal.ThrowExceptionForHR(volume.GetMute(out muted));
            return new double[]{level,muted?1:0};
        } finally {
            if(endpoint!=null)Marshal.ReleaseComObject(endpoint);
            if(device!=null)Marshal.ReleaseComObject(device);
            Marshal.ReleaseComObject(enumerator);
        }
    }
    [ComImport,Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class DeviceEnumerator {}
    [ComImport,Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)] interface IMMDeviceEnumerator {
        [PreserveSig]int EnumAudioEndpoints(int flow,int state,out object collection);
        [PreserveSig]int GetDefaultAudioEndpoint(int flow,int role,out IMMDevice device);
    }
    [ComImport,Guid("D666063F-1587-4E43-81F1-B948E807363F"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)] interface IMMDevice {
        [PreserveSig]int Activate(ref Guid iid,int context,IntPtr parameters,[MarshalAs(UnmanagedType.IUnknown)]out object value);
    }
    [ComImport,Guid("5CDF2C82-841E-4546-9722-0CF74078229A"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)] interface IAudioEndpointVolume {
        [PreserveSig]int RegisterControlChangeNotify(IntPtr notify);
        [PreserveSig]int UnregisterControlChangeNotify(IntPtr notify);
        [PreserveSig]int GetChannelCount(out uint channels);
        [PreserveSig]int SetMasterVolumeLevel(float level,ref Guid context);
        [PreserveSig]int SetMasterVolumeLevelScalar(float level,ref Guid context);
        [PreserveSig]int GetMasterVolumeLevel(out float level);
        [PreserveSig]int GetMasterVolumeLevelScalar(out float level);
        [PreserveSig]int SetChannelVolumeLevel(uint channel,float level,ref Guid context);
        [PreserveSig]int SetChannelVolumeLevelScalar(uint channel,float level,ref Guid context);
        [PreserveSig]int GetChannelVolumeLevel(uint channel,out float level);
        [PreserveSig]int GetChannelVolumeLevelScalar(uint channel,out float level);
        [PreserveSig]int SetMute([MarshalAs(UnmanagedType.Bool)]bool mute,ref Guid context);
        [PreserveSig]int GetMute([MarshalAs(UnmanagedType.Bool)]out bool mute);
    }
}
