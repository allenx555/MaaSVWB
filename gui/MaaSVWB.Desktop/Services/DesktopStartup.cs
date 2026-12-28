using System.Security.Principal;
using Microsoft.Win32;
using Avalonia.Threading;

namespace MaaSVWB.Desktop.Services;

public enum LoginState { Disabled, Current, Moved, Occupied }

public static class DesktopStartup
{
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string Entry = "MaaSVWB";

    public static string LoginCommand(string path)
    {
        if (!Path.IsPathFullyQualified(path) || path.Contains('"') ||
            !Path.GetFileName(path).Equals("MaaSVWB.exe", StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("请使用 MaaSVWB.exe 配置登录时启动。");
        return $"\"{path}\" --login";
    }

    public static LoginState Identify(object? value, string current)
    {
        const string tail = "\" --login";
        if (value is null) return LoginState.Disabled;
        if (value is not string command || command.Length <= tail.Length + 1 ||
            !command.StartsWith('"') || !command.EndsWith(tail, StringComparison.Ordinal))
            return LoginState.Occupied;
        var path = command[1..^tail.Length];
        if (path.Contains('"') || !Path.IsPathFullyQualified(path) ||
            !Path.GetFileName(path).Equals("MaaSVWB.exe", StringComparison.OrdinalIgnoreCase))
            return LoginState.Occupied;
        return path.Equals(current, StringComparison.OrdinalIgnoreCase) ? LoginState.Current : LoginState.Moved;
    }

    public static LoginState Registration()
    {
        using var key = Registry.CurrentUser.OpenSubKey(RunKey);
        return Identify(key?.GetValue(Entry), Environment.ProcessPath ?? "");
    }

    public static void SetRegistered(bool enabled)
    {
        using var key = Registry.CurrentUser.CreateSubKey(RunKey);
        var current = Environment.ProcessPath ?? "";
        var existing = Identify(key.GetValue(Entry), current);
        if (existing == LoginState.Occupied)
            throw new InvalidOperationException("同名登录启动项已被占用，未修改。");
        if (enabled) key.SetValue(Entry, LoginCommand(current));
        else if (existing != LoginState.Disabled) key.DeleteValue(Entry, false);
    }
}

// This event only activates the existing window. It never forwards command-line arguments.
internal sealed class DesktopInstance : IDisposable
{
    private readonly EventWaitHandle _signal;
    private RegisteredWaitHandle? _listener;
    public bool IsFirst { get; }

    public DesktopInstance(bool windowsProfile)
    {
        using var identity = WindowsIdentity.GetCurrent();
        var name = $@"Local\MaaSVWB.{identity.User?.Value}.{windowsProfile}.{WindowsHdAdmin.IsElevated()}";
        _signal = new(false, EventResetMode.AutoReset, name, out var created);
        IsFirst = created;
        if (!created) _signal.Set();
    }

    public void Listen(Action restore)
    {
        _listener = ThreadPool.RegisterWaitForSingleObject(_signal, (_, _) =>
            Dispatcher.UIThread.Post(restore), null, Timeout.Infinite, false);
    }

    public void Dispose()
    {
        _listener?.Unregister(null);
        _signal.Dispose();
    }
}
