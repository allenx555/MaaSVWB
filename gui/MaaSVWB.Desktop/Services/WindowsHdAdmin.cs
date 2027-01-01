using System.ComponentModel;
using System.Diagnostics;
using System.Security.Principal;

namespace MaaSVWB.Desktop.Services;

public static class WindowsHdAdmin
{
    public static string WindowTitle => Tr("app.adminTitle");
    private static string MainAdminTitle => Tr("app.mainAdminTitle");

    internal static string Title(bool windowsProfile, bool elevated, string? client)
    {
        if (windowsProfile && elevated) return WindowTitle;
        var name = elevated ? MainAdminTitle : "MaaSVWB";
        return client is null ? name : $"{name} · {client}";
    }

    public static bool IsElevated()
    {
        using var identity = WindowsIdentity.GetCurrent();
        return new WindowsPrincipal(identity).IsInRole(WindowsBuiltInRole.Administrator);
    }

    // Only relaunch our apphost. Never forward paths, Android selection or a
    // caller-provided command to the elevated process.
    public static ProcessStartInfo ElevationRequest(string executable, bool startGame, bool foreground,
        bool windowsProfile = true)
    {
        if (!Path.IsPathFullyQualified(executable) ||
            !string.Equals(Path.GetFileName(executable), "MaaSVWB.exe", StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException(Tr("windowsHdAdmin.useMaasvwbExeStartHd"));
        if (!windowsProfile && startGame)
            throw new ArgumentException(Tr("windowsHdAdmin.startGameProfileOnly"));
        if (foreground && !startGame)
            throw new ArgumentException(Tr("windowsHdAdmin.foregroundMouseOptionRequiresStartGame"));
        var info = new ProcessStartInfo(executable)
        {
            UseShellExecute = true,
            Verb = "runas",
            WorkingDirectory = Path.GetDirectoryName(executable)!,
            WindowStyle = ProcessWindowStyle.Normal,
        };
        if (windowsProfile) info.ArgumentList.Add("--windows");
        info.ArgumentList.Add("--require-admin");
        if (startGame) info.ArgumentList.Add("--start-game");
        if (foreground) info.ArgumentList.Add("--launcher-foreground");
        return info;
    }

    public static int Request(bool startGame = false, bool foreground = false, bool windowsProfile = true)
    {
        using var child = Start(ElevationRequest(Environment.ProcessPath ?? "", startGame, foreground, windowsProfile));
        return child is null ? 1223 : 0;
    }

    internal static async Task<int> RequestRestartAsync(DesktopRestart restart, CancellationToken cancellationToken)
    {
        LocalRuntime();
        var info = ElevationRequest(Environment.ProcessPath ?? "", false, false);
        info.ArgumentList.Add("--restart");
        info.ArgumentList.Add(restart.Id.ToString("N"));
        using var child = Start(info);
        if (child is null) return 1223;
        await restart.WaitAsync(child, TimeSpan.FromSeconds(15), cancellationToken);
        return 0;
    }

    private static Process? Start(ProcessStartInfo info)
    {
        try
        {
            return Process.Start(info) ?? throw new InvalidOperationException(Tr("windowsHdAdmin.hdAdministratorProcessDidNotStart"));
        }
        catch (Win32Exception e) when (e.NativeErrorCode == 1223)
        {
            return null; // User cancelled UAC. Do not retry or downgrade.
        }
    }

    public static (string Root, string Runner) LocalRuntime()
    {
        var root = ProjectLocator.FindProjectRoot(useEnvironment: false);
        var runner = ProjectLocator.FindPython(root);
        if (!Path.IsPathFullyQualified(runner) || !File.Exists(runner))
            throw new FileNotFoundException(Tr("windowsHdAdmin.hdAdministratorModeRequiresBundledRunner"));
        return (root, runner);
    }

    public static StreamWriter CreateLaunchLog(string root, RunnerPlatform platform)
    {
        if (platform == RunnerPlatform.Android) throw new ArgumentException(Tr("windowsHdAdmin.windowsClientsOnly"));
        var folder = Directory.CreateDirectory(DiagnosticPaths.For(root, platform).Platform);
        var path = Path.Combine(folder.FullName, $"startup-{DateTime.Now:yyyyMMdd-HHmmssfff}-{Environment.ProcessId}.log");
        return new StreamWriter(new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read))
            { AutoFlush = true };
    }
}
