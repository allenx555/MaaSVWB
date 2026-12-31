using System.Diagnostics;
using System.Security.Principal;

namespace MaaSVWB.Desktop.Services;

// Only the original desktop creates the events. A ready child may not claim the mutex
// until the user has had a chance to cancel and the original window accepts the hand-off.
internal sealed class DesktopRestart : IDisposable
{
    internal Guid Id { get; } = Guid.NewGuid();
    private readonly EventWaitHandle _ready;
    private readonly EventWaitHandle _accepted;

    internal DesktopRestart()
    {
        var name = Name(Id);
        _ready = new(false, EventResetMode.AutoReset, name + ".Ready");
        _accepted = new(false, EventResetMode.AutoReset, name + ".Accepted");
    }

    private static string Name(Guid id)
    {
        using var identity = WindowsIdentity.GetCurrent();
        var user = identity.User ?? throw new UnauthorizedAccessException();
        return $@"Local\MaaSVWB.Desktop.{user.Value}.Restart.{id:N}";
    }

    internal static bool RequestTakeOver(Guid id)
    {
        // A timeout, cancelled request or different UAC account must not start another desktop.
        var name = Name(id);
        if (!EventWaitHandle.TryOpenExisting(name + ".Ready", out var ready)) return false;
        using (ready)
        {
            if (!EventWaitHandle.TryOpenExisting(name + ".Accepted", out var accepted)) return false;
            using (accepted) return ready.Set() && accepted.WaitOne(TimeSpan.FromSeconds(15));
        }
    }

    internal void Accept() => _accepted.Set();

    internal async Task WaitAsync(Process child, TimeSpan timeout, CancellationToken cancellationToken = default)
    {
        var watch = Stopwatch.StartNew();
        while (true)
        {
            if (child.WaitForExit(0)) throw new InvalidOperationException("管理员助手已在启动时退出。");
            if (_ready.WaitOne(0)) return;
            if (watch.Elapsed >= timeout) throw new TimeoutException("等待管理员助手就绪超时。");
            await Task.Delay(50, cancellationToken);
        }
    }

    public void Dispose()
    {
        _accepted.Dispose();
        _ready.Dispose();
    }
}
