using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.Json;

namespace MaaSVWB.Desktop.Services;

internal static class DesktopUpdater
{
    private sealed record Request(int Parent, Guid Id, ReleasePackage Package, string Previous, string Notes, bool WindowsProfile);
    private const string Ready = "ready", Apply = "apply";

    internal static async Task InstallAsync(UpdateDownload download, string current, string notes, bool windowsProfile,
        Func<Action, bool> exit, CancellationToken token)
    {
        var install = new UpdateInstallation(download, current);
        install.CheckTarget();
        if (!install.Original.Equals(Environment.ProcessPath, StringComparison.OrdinalIgnoreCase) ||
            !ProjectLocator.CanLocateBundledRuntime() || Path.Exists(install.Backup))
            throw new IOException("请从完整解压的发行目录启动助手后重试。");

        // The running executable is locked on Windows. Launch our own copy from
        // the future backup, with no installation paths or shell commands in argv.
        Directory.CreateDirectory(install.Backup);
        Process? helper = null;
        var accepted = false;
        try
        {
            await Task.Run(() => File.Copy(install.Original, install.Helper), token);
            token.ThrowIfCancellationRequested();
            helper = Process.Start(new ProcessStartInfo(install.Helper)
            {
                WorkingDirectory = install.Backup, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, ArgumentList = { "--apply-update" }
            }) ?? throw new IOException("无法启动更新进程。");
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
            timeout.CancelAfter(TimeSpan.FromMinutes(2));
            var request = new Request(Environment.ProcessId, download.Id, download.Package, current, notes, windowsProfile);
            await helper.StandardInput.WriteLineAsync(JsonSerializer.Serialize(request).AsMemory(), timeout.Token);
            var reply = await helper.StandardOutput.ReadLineAsync(timeout.Token);
            if (reply != Ready)
                throw new IOException(reply == null ? "更新进程已提前退出。" : JsonSerializer.Deserialize<string>(reply));
            token.ThrowIfCancellationRequested();
            // Recheck on the UI thread. A task can start while the package is being prepared.
            if (!exit(() =>
            {
                helper.StandardInput.WriteLine(Apply);
                accepted = true;
            })) throw new InvalidOperationException("请等待任务、导出或资源更新结束后再安装。");
        }
        finally
        {
            if (!accepted)
            {
                try
                {
                    helper?.StandardInput.Close();
                    if (helper == null || await Task.Run(() => helper.WaitForExit(5000)))
                    {
                        File.Delete(install.Helper);
                        Directory.Delete(install.Backup);
                    }
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or InvalidOperationException) { }
            }
            helper?.Dispose();
        }
    }

    // Runs before desktop initialization. Never load preferences, activate another
    // window or run a daily queue while preparing the replacement.
    internal static int Run()
    {
        if (!Console.IsInputRedirected || !Console.IsOutputRedirected) return 2;
        UpdateInstallation? install = null;
        var accepted = false;
        var cleanup = false;
        try
        {
            var request = JsonSerializer.Deserialize<Request>(Console.ReadLine() ?? "");
            if (request is null || new DirectoryInfo(AppContext.BaseDirectory).Parent is not { } root ||
                ReleaseTag.Parse(request.Previous) == null || ReleaseTag.Parse(request.Package.Tag) == null) return 2;
            var download = new UpdateDownload(root.FullName, request.Id, request.Package);
            install = new UpdateInstallation(download, request.Previous);
            using var parent = Process.GetProcessById(request.Parent);
            if (!install.Helper.Equals(Environment.ProcessPath, StringComparison.OrdinalIgnoreCase) ||
                !install.Original.Equals(parent.MainModule?.FileName, StringComparison.OrdinalIgnoreCase) ||
                Path.Exists(install.Stage)) return 2;
            cleanup = true;
            install.Extract();
            using (var check = Start(install.Stage, "--check-runtime"))
            {
                if (!check.WaitForExit(30000) || check.ExitCode != 0)
                    throw new InvalidDataException("新版无法加载自带的运行环境，已保留当前版本。");
            }
            install.CheckRuntimeIdle();
            Console.WriteLine(Ready);
            if (Console.ReadLine() != Apply) return 2;
            accepted = true;
            if (!parent.WaitForExit(30000)) throw new TimeoutException("旧版助手尚未退出，未替换程序。");

            var instance = new DesktopInstance(waitForParent: false);
            try
            {
                if (!instance.IsFirst) throw new IOException("已有助手窗口打开，未替换程序。");
                install.Replace(() =>
                {
                    instance.Dispose();
                    instance = null;
                    using var app = Start(install.Root, RestartArgument(request.WindowsProfile),
                        new UpdateNotice(request.Previous, request.Package.Tag, request.Notes));
                    if (app.WaitForExit(2000) && app.ExitCode != 0)
                        throw new IOException("新版启动失败。");
                });
            }
            finally { instance?.Dispose(); }
            return 0;
        }
        catch (Exception e)
        {
            if (!accepted)
            {
                try { Console.WriteLine(JsonSerializer.Serialize(e.Message)); }
                catch (IOException) { }
            }
            else
            {
                // If rollback itself failed, keep both sides for manual recovery.
                if (e is AggregateException) cleanup = false;
                MessageBoxW(IntPtr.Zero, cleanup
                    ? $"更新未完成，旧版已保留。请重新打开助手。\n{e.Message}"
                    : e.Message, "MaaSVWB 更新失败", 0x10);
            }
            return 1;
        }
        finally
        {
            if (cleanup && install != null && DiagnosticPaths.SafeDirectory(new DirectoryInfo(install.Stage)))
            {
                try { Directory.Delete(install.Stage, recursive: true); }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
            }
        }
    }

    // The child inherits the current token. Never repeat login, runas or --start-game.
    internal static string RestartArgument(bool windowsProfile) => windowsProfile ? "--windows" : "--no-admin";

    private static Process Start(string directory, string argument, UpdateNotice? notice = null)
    {
        var start = new ProcessStartInfo(Path.Combine(directory, UpdateInstallation.Desktop))
        {
            WorkingDirectory = directory, UseShellExecute = false, ArgumentList = { argument }
        };
        notice?.Attach(start);
        return Process.Start(start) ?? throw new IOException("无法启动 MaaSVWB。");
    }

    [DllImport("user32.dll", CharSet = CharSet.Unicode, ExactSpelling = true)]
    private static extern int MessageBoxW(IntPtr window, string text, string caption, uint type);
}
