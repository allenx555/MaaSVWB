using System.Security.Principal;
using Microsoft.Win32;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public enum LoginState { Disabled, Current, Moved, Occupied }

public static class DesktopStartup
{
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string Entry = "MaaSVWB";

    // Only the normal desktop entry and our login entry may opt into elevation.
    // A hand-off exits the parent even when the user cancels, before discovery or daily tasks.
    internal static int? PrepareMainWindow(string[] args, FrontendSettings settings, bool elevated,
        Func<bool> showExisting, Func<int> request)
    {
        var elevateHd = settings.Preferences.ElevateOnHdStartup && settings.SelectedPlatform == RunnerPlatform.Windows;
        if (args is ["--require-admin"])
        {
            if (!elevated) return 740;
            // Settings or even the Windows account can change during the UAC prompt.
            return elevateHd ? null : 1223;
        }
        if (args is ["--no-admin"]) return null;
        if (args is not ([] or ["--login"])) return 2;
        if (elevated || !elevateHd) return null;
        if (settings.Preferences.SingleInstance && showExisting()) return 0;
        return request();
    }

    internal static bool ShouldRunDaily(string[]? args, DesktopPreferences preferences, bool standardProfile) =>
        standardProfile && preferences.RunDailyOnLaunch && args is not ["--no-admin"];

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
