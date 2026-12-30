using System.ComponentModel;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Security.Principal;

namespace MaaSVWB.Desktop.Services;

public static class WindowsHdAdmin
{
    public const string WindowTitle = "MaaSVWB · Windows 高清版（管理员）";
    private const string MainAdminTitle = "MaaSVWB（管理员）";

    internal static string Title(bool windowsProfile, bool elevated, string? client)
    {
        if (windowsProfile && elevated) return WindowTitle;
        var name = elevated ? MainAdminTitle : "MaaSVWB";
        return client is null ? name : $"{name} · {client}";
    }

    internal static bool MatchesTitle(string title, bool windowsProfile) => windowsProfile
        ? title == WindowTitle
        : title == MainAdminTitle || title.StartsWith(MainAdminTitle + " · ", StringComparison.Ordinal);

    [DllImport("user32.dll")]
    private static extern bool IsIconic(nint window);
    [DllImport("user32.dll")]
    private static extern bool ShowWindowAsync(nint window, int command);
    [DllImport("user32.dll")]
    private static extern bool SetForegroundWindow(nint window);

    // Only show an existing window. Never send commands across the elevation boundary.
    public static bool ShowExisting(bool windowsProfile = true)
    {
        using var self = Process.GetCurrentProcess();
        foreach (var other in Process.GetProcessesByName(self.ProcessName))
        {
            using (other)
            {
                try
                {
                    if (other.Id == self.Id || other.SessionId != self.SessionId ||
                        !MatchesTitle(other.MainWindowTitle, windowsProfile) || other.MainWindowHandle == 0) continue;
                    var handle = other.MainWindowHandle;
                    if (IsIconic(handle)) ShowWindowAsync(handle, 9); // SW_RESTORE
                    SetForegroundWindow(handle);
                    return true;
                }
                catch (Exception e) when (e is InvalidOperationException or Win32Exception) { }
            }
        }
        return false;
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
            throw new InvalidOperationException("请使用 MaaSVWB.exe 启动管理员助手。");
        if (!windowsProfile && startGame)
            throw new ArgumentException("启动游戏参数仅适用于独立高清版窗口。");
        if (foreground && !startGame)
            throw new ArgumentException("前台鼠标选项需要 --start-game。");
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
        try
        {
            using var child = Process.Start(ElevationRequest(Environment.ProcessPath ?? "", startGame, foreground, windowsProfile));
            if (child is null) throw new InvalidOperationException("未启动管理员助手。");
            return 0;
        }
        catch (Win32Exception e) when (e.NativeErrorCode == 1223)
        {
            return 1223; // User cancelled UAC. Do not retry or downgrade.
        }
    }

    public static (string Root, string Runner) LocalRuntime()
    {
        var root = ProjectLocator.FindProjectRoot(useEnvironment: false);
        var runner = ProjectLocator.FindPython(root);
        if (!Path.IsPathFullyQualified(runner) || !File.Exists(runner))
            throw new FileNotFoundException("管理员模式需要程序自带的 Runner 或项目的 .venv。");
        return (root, runner);
    }

    public static StreamWriter CreateLaunchLog(string root, RunnerPlatform platform)
    {
        if (platform == RunnerPlatform.Android) throw new ArgumentException("只支持 Windows 客户端。");
        var folder = Directory.CreateDirectory(DiagnosticPaths.For(root, platform).Platform);
        var path = Path.Combine(folder.FullName, $"startup-{DateTime.Now:yyyyMMdd-HHmmssfff}-{Environment.ProcessId}.log");
        return new StreamWriter(new FileStream(path, FileMode.CreateNew, FileAccess.Write, FileShare.Read))
            { AutoFlush = true };
    }
}
