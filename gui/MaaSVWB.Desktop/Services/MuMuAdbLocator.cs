using System.ComponentModel;
using System.Diagnostics;
using System.Security;
using Microsoft.Win32;

namespace MaaSVWB.Desktop.Services;

internal static class MuMuAdbLocator
{
    // Previous versions saved both the PATH fallback and the resolved default paths.
    public static bool IsAutomatic(string? path)
    {
        if (string.IsNullOrWhiteSpace(path) || path.Trim().Equals("adb", StringComparison.OrdinalIgnoreCase))
            return true;
        const string oldRoot = @"C:\Program Files\Netease\MuMuPlayer-12.0\";
        return (path.Equals(oldRoot + @"nx_device\12.0\shell\adb.exe", StringComparison.OrdinalIgnoreCase)
                || path.Equals(oldRoot + @"nx_main\adb.exe", StringComparison.OrdinalIgnoreCase))
            && !File.Exists(path);
    }

    public static string Find(bool elevated) => Find(RunningPlayers(), RegisteredRoots(),
        [Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles),
         Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86)], elevated);

    internal static string Find(IEnumerable<string> players, IEnumerable<string> registered,
        IEnumerable<string> programFiles, bool elevated)
    {
        var installs = registered.Concat(programFiles.Where(Local).SelectMany(DefaultRoots))
            .Where(Local).Select(Path.TrimEndingDirectorySeparator).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();

        // Like MAA, prefer the running player's installation. A process name alone must
        // never supply an arbitrary executable to an elevated desktop.
        foreach (var path in players.Where(Local).Distinct(StringComparer.OrdinalIgnoreCase))
        {
            var shell = new FileInfo(path).Directory;
            if (shell?.Parent is null || !shell.Name.Equals("shell", StringComparison.OrdinalIgnoreCase)) continue;
            var root = shell.Parent;
            if (root.Parent?.Name.Equals("nx_device", StringComparison.OrdinalIgnoreCase) == true)
            {
                if (!Version.TryParse(root.Name, out _) || root.Parent.Parent is null) continue;
                root = root.Parent.Parent;
            }
            if (elevated && !installs.Contains(root.FullName, StringComparer.OrdinalIgnoreCase)) continue;
            if (FromInstall(root.FullName, shell.FullName) is { } adb) return adb;
        }
        foreach (var root in installs)
            if (FromInstall(root, null) is { } adb) return adb;
        return "adb";
    }

    private static string? FromInstall(string root, string? shell)
    {
        // nx_main is shared across Android versions. The Runner can match any VM in
        // that install from it, whereas a versioned shell belongs to just one engine.
        var shared = Path.Combine(root, "nx_main", "adb.exe");
        if (File.Exists(shared)) return shared;
        if (shell is not null)
        {
            var active = Path.Combine(shell, "adb.exe");
            if (File.Exists(active)) return active;
        }
        else
        {
            foreach (var engine in Directories(Path.Combine(root, "nx_device"))
                         .Select(dir => (Dir: dir, Version: ParseVersion(dir.Name)))
                         .Where(item => item.Version is not null).OrderByDescending(item => item.Version))
            {
                var candidate = Path.Combine(engine.Dir.FullName, "shell", "adb.exe");
                if (File.Exists(candidate)) return candidate;
            }
        }
        var legacy = Path.Combine(root, "vmonitor", "bin", "adb_server.exe");
        if (File.Exists(legacy)) return legacy;
        var player = Path.Combine(root, "shell", "adb.exe");
        return File.Exists(player) ? player : null;
    }

    private static bool Local(string path) => !string.IsNullOrWhiteSpace(path) && Path.IsPathFullyQualified(path)
        && path[1] == ':' && !path.Contains('\0') && !path.Split('\\', '/').Contains("..")
        && new DriveInfo(path).DriveType is DriveType.Fixed or DriveType.Removable;

    private static DirectoryInfo[] Directories(string folder)
    {
        try { return new DirectoryInfo(folder).GetDirectories("*", new EnumerationOptions { AttributesToSkip = FileAttributes.ReparsePoint }); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or SecurityException) { return []; }
    }

    private static Version? ParseVersion(string name) =>
        Version.TryParse(name, out var version) ? version : null;

    private static IEnumerable<string> DefaultRoots(string folder) =>
        Directories(Path.Combine(folder, "Netease")).Where(dir => IsPlayerName(dir.Name))
            .OrderByDescending(dir => ParseVersion(dir.Name.Split('-').Last()))
            .ThenBy(dir => dir.Name, StringComparer.OrdinalIgnoreCase)
            .Select(dir => dir.FullName);

    private static bool IsPlayerName(string name)
    {
        var parts = name.Split('-', 2);
        return (parts[0].Equals("MuMu", StringComparison.OrdinalIgnoreCase)
                || parts[0].Equals("MuMuPlayer", StringComparison.OrdinalIgnoreCase))
            && (parts.Length == 1 || Version.TryParse(parts[1], out _));
    }

    private static IEnumerable<string> RegisteredRoots()
    {
        const string uninstall = @"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall";
        var roots = new List<string>();
        foreach (var view in new[] { RegistryView.Registry64, RegistryView.Registry32 })
        {
            try
            {
                using var machine = RegistryKey.OpenBaseKey(RegistryHive.LocalMachine, view);
                using var entries = machine.OpenSubKey(uninstall);
                if (entries is null) continue;
                foreach (var name in entries.GetSubKeyNames().Where(IsPlayerName))
                {
                    using var entry = entries.OpenSubKey(name);
                    if (entry?.GetValue("InstallLocation", null, RegistryValueOptions.DoNotExpandEnvironmentNames)
                        is string path) roots.Add(path.Trim().Trim('"'));
                }
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or SecurityException) { }
        }
        return roots;
    }

    private static IEnumerable<string> RunningPlayers()
    {
        using var current = Process.GetCurrentProcess();
        var paths = new List<string>();
        foreach (var name in new[] { "MuMuNxDevice", "MuMuPlayer" })
        {
            Process[] processes;
            try { processes = Process.GetProcessesByName(name); }
            catch (Exception e) when (e is InvalidOperationException or Win32Exception) { continue; }
            foreach (var process in processes)
            {
                using var player = process;
                try
                {
                    if (player.SessionId == current.SessionId && player.MainModule?.FileName is { } path)
                        paths.Add(path);
                }
                catch (Exception e) when (e is InvalidOperationException or Win32Exception or NotSupportedException) { }
            }
        }
        return paths;
    }
}
