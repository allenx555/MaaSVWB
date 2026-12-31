using System.ComponentModel;
using System.Runtime.InteropServices;
using System.Security.AccessControl;
using System.Security.Principal;
using Microsoft.Win32.SafeHandles;

namespace MaaSVWB.Desktop.Services;

// One desktop per Windows account, including other logon sessions and UAC levels.
// Only the owning STA thread enters and releases the mutex. The event carries no commands.
internal sealed class DesktopInstance : IDisposable
{
    private readonly Mutex _owner;
    private readonly EventWaitHandle _signal;
    private RegisteredWaitHandle? _listener;
    private Guid? _restart;
    public bool IsFirst { get; private set; }
    public bool RestartPending => _restart.HasValue;

    internal DesktopInstance(bool waitForParent, string application = "MaaSVWB.Desktop", Guid? restart = null)
    {
        using var identity = WindowsIdentity.GetCurrent();
        var user = identity.User ?? throw new UnauthorizedAccessException();
        var name = $@"Global\{application}.{user.Value}";
        _signal = new(false, EventResetMode.AutoReset, name + ".Restore", out var newSignal);
        _owner = new(false, name, out var newOwner);
        try
        {
            if (WindowsHdAdmin.IsElevated())
            {
                if (newSignal) AllowStandardDesktop(_signal, user);
                if (newOwner) AllowStandardDesktop(_owner, user);
            }
            _restart = restart;
            if (!RestartPending) Enter(waitForParent);
        }
        catch
        {
            Dispose();
            throw;
        }
    }

    private void Enter(bool waitForParent)
    {
        // A runas child can start before its parent finishes closing the UI and saving the layout.
        try { IsFirst = _owner.WaitOne(waitForParent ? TimeSpan.FromSeconds(10) : TimeSpan.Zero); }
        catch (AbandonedMutexException) { IsFirst = true; }
        if (!IsFirst) _signal.Set();
    }

    internal bool TakeOver()
    {
        if (_restart is not { } id) throw new InvalidOperationException("没有待交接的助手窗口。");
        _restart = null;
        if (!DesktopRestart.RequestTakeOver(id)) return false;
        Enter(waitForParent: true);
        return IsFirst;
    }

    [DllImport("advapi32.dll", SetLastError = true)]
    private static extern bool SetKernelObjectSecurity(SafeWaitHandle handle, uint information, byte[] descriptor);

    private static void AllowStandardDesktop(WaitHandle handle, SecurityIdentifier user)
    {
        // Only this user's medium-integrity processes may also signal/wait. The control pipe
        // still requires the same elevation. Managed *Security ACLs discard mandatory labels.
        const uint dacl = 0x04, label = 0x10;
        var descriptor = new RawSecurityDescriptor($"D:P(A;;GA;;;{user.Value})S:(ML;;NW;;;ME)");
        var bytes = new byte[descriptor.BinaryLength];
        descriptor.GetBinaryForm(bytes, 0);
        if (!SetKernelObjectSecurity(handle.SafeWaitHandle, dacl | label, bytes))
            throw new Win32Exception(Marshal.GetLastWin32Error());
    }

    public void Listen(Action restore)
    {
        _listener = ThreadPool.RegisterWaitForSingleObject(_signal, (_, _) => restore(), null, Timeout.Infinite, false);
    }

    public void Dispose()
    {
        _listener?.Unregister(null);
        _signal.Dispose();
        if (IsFirst) _owner.ReleaseMutex();
        _owner.Dispose();
    }
}
