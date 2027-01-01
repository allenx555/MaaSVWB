using Microsoft.Win32;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public enum LoginState { Disabled, Current, Moved, Occupied }

public static class DesktopStartup
{
    private const string RunKey = @"Software\Microsoft\Windows\CurrentVersion\Run";
    private const string Entry = "MaaSVWB";

    internal static bool WindowsProfile(string[] args) => args.Contains("--windows") || args.Contains("--windows-admin");

    internal static int? Prepare(string[] args, bool elevated, Func<bool, Guid?, bool> enter,
        Func<bool, bool, bool, int> request)
    {
        var windows = WindowsProfile(args);
        bool admin = args.Contains("--windows-admin"), child = args.Contains("--require-admin");
        bool launch = args.Contains("--start-game"), foreground = args.Contains("--launcher-foreground");
        Guid? restart = null;
        if (args is ["--windows", "--require-admin", "--restart", var token] &&
            Guid.TryParseExact(token, "N", out var id))
            restart = id;
        else if (windows)
        {
            if ((child && admin) || (foreground && !launch) ||
                args.Any(arg => arg is not ("--windows" or "--windows-admin" or "--require-admin"
                    or "--start-game" or "--launcher-foreground"))) return 2;
        }
        else if (args is not ([] or ["--login"] or ["--no-admin"] or ["--require-admin"])) return 2;
        if (child && !elevated) return 740;

        // Only a requested restart may prepare its window while the current desktop still owns the lock.
        if (!enter(child, restart)) return launch ? 183 : 0;
        if (windows) return admin && !elevated ? request(launch, foreground, true) : null;
        if (args is ["--no-admin"]) return null;
        // Settings or even the Windows account can change during the UAC prompt.
        var settings = SettingsStore.ReadStored();
        var elevateHd = settings.Preferences.ElevateOnHdStartup && settings.SelectedPlatform == RunnerPlatform.Windows;
        if (child) return elevateHd ? null : 1223;
        return !elevated && elevateHd ? request(false, false, false) : null;
    }

    internal static bool ShouldRunDaily(string[]? args, DesktopPreferences preferences, bool standardProfile) =>
        standardProfile && preferences.RunDailyOnLaunch && args is not ["--no-admin"];

    public static string LoginCommand(string path)
    {
        if (!Path.IsPathFullyQualified(path) || path.Contains('"') ||
            !Path.GetFileName(path).Equals("MaaSVWB.exe", StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException(Tr("desktopStartup.useMaasvwbExeSetUpLaunch"));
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
            throw new InvalidOperationException(Tr("desktopStartup.anotherStartupEntryUsesNameNo"));
        if (enabled) key.SetValue(Entry, LoginCommand(current));
        else if (existing != LoginState.Disabled) key.DeleteValue(Entry, false);
    }
}
