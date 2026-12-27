using System.Collections.Generic;
using System.Diagnostics;
using System.Text;
using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public sealed record GameWindow(long Handle, int Pid)
{
    public override string ToString() => $"PID {Pid} · 0x{Handle:X}";
}

public sealed record WindowsStartup(string Route, string Entry = "", string Instance = "",
    bool Foreground = false, bool Restart = false, bool Close = false)
{
    public void AddArguments(ICollection<string> args)
    {
        if (Route is not ("running" or "launcher" or "entry" or "mumu" or "sevo"))
            throw new ArgumentException("高清版启动方式无效。");
        if (Route == "sevo" && (Foreground || Instance != ""))
            throw new ArgumentException("SEVO 独立启动不能指定前台鼠标或 MuMu 实例。");
        args.Add("--windows-start");
        args.Add(Route);
        if (Route is "entry" or "mumu" or "sevo")
        {
            if (string.IsNullOrWhiteSpace(Entry) || !Path.IsPathFullyQualified(Entry) || Entry.StartsWith(@"\\"))
                throw new ArgumentException("请在设置中指定启动入口的完整路径。");
            if (Route == "mumu" && !string.Equals(Path.GetFileName(Entry), "mumu-cli.exe", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("请选择 MuMu 安装目录下的 mumu-cli.exe。");
            if (Route == "sevo" && !string.Equals(Path.GetFileName(Entry), "sevo.exe", StringComparison.OrdinalIgnoreCase))
                throw new ArgumentException("请选择 SEVO 安装目录下的 sevo.exe。");
            args.Add("--windows-entry");
            args.Add(Entry);
        }
        if (Route == "mumu")
        {
            if (!int.TryParse(Instance, out var index) || index < 0)
                throw new ArgumentException("请在设置中明确指定 MuMu 实例编号。");
            args.Add("--mumu-index");
            args.Add(index.ToString(System.Globalization.CultureInfo.InvariantCulture));
        }
        if (Route == "running") return;
        if (Foreground) args.Add("--launcher-foreground");
        if (Restart) args.Add("--windows-restart");
        if (Close) args.Add("--windows-close");
    }
}

public sealed class AutomationService : IDisposable
{
    [System.Runtime.InteropServices.DllImport("user32.dll")]
    private static extern bool AllowSetForegroundWindow(int processId);

    private readonly object _gate = new();
    private Process? _process;
    private string? _stopFile;
    private bool _stopRequested;
    private bool _disposed;
    private Task? _stopTask;

    public bool WasStopped
    {
        get
        {
            lock (_gate)
            {
                return _stopRequested;
            }
        }
    }

    public bool IsRunning
    {
        get
        {
            lock (_gate)
            {
                return _process is { HasExited: false };
            }
        }
    }

    public event EventHandler<TrackerSnapshot>? TrackerUpdated;

    public async Task<int> RunAsync(
        string projectRoot,
        string pythonPath,
        string adbPath,
        string deviceSerial,
        string category,
        string solutionId,
        bool execute,
        bool skipCompleted,
        bool saveDraw,
        Action<string> onOutput,
        int battleCount = 1,
        string? deckCode = null,
        CancellationToken cancellationToken = default,
        DailyQueue? dailyQueue = null,
        Action<DailyEvent>? onDaily = null,
        bool windowsHd = false,
        GameWindow? targetWindow = null,
        Action<GameWindow>? onWindow = null,
        Action<string>? onProbe = null,
        string[]? batch = null,
        WindowsStartup? startup = null)
    {
        cancellationToken.ThrowIfCancellationRequested();
        if (!windowsHd && execute && string.IsNullOrWhiteSpace(deviceSerial))
            throw new ArgumentException("请先选择安卓设备。");
        if (!windowsHd && (targetWindow is not null || onWindow is not null))
            throw new ArgumentException("只有高清版模式可以选择或查询游戏窗口。");
        if (onWindow is not null && (execute || targetWindow is not null))
            throw new ArgumentException("查找窗口不能同时启动任务或指定窗口。");
        var launch = category == "launch";
        if (startup is not null && (!windowsHd || !execute || onWindow is not null || (category != "daily" && !launch)))
            throw new ArgumentException("高清版启动配置仅用于执行 Windows 日常或启动到标题页。");
        if (launch && (!windowsHd || !execute || targetWindow is not null || batch is not null ||
                       dailyQueue is not null || !string.IsNullOrEmpty(solutionId) ||
                       startup is not { Route: "launcher" or "sevo" or "mumu", Restart: false, Close: false }))
            throw new ArgumentException("仅启动游戏需要独立的高清版启动操作。");
        var probeLauncher = windowsHd && !execute && onWindow is null && targetWindow is null &&
            category == "puzzle" && onProbe is not null;
        if (windowsHd && onWindow is null && targetWindow is null && startup is null && !probeLauncher && !launch)
            throw new ArgumentException("请先选择高清版游戏窗口。");

        var bundledRunner = string.Equals(
            Path.GetFileNameWithoutExtension(pythonPath),
            "MaaSVWB.Runner",
            StringComparison.OrdinalIgnoreCase);
        var scriptPath = Path.Combine(projectRoot, "tools", "run_android.py");
        if (!bundledRunner && !File.Exists(scriptPath))
        {
            throw new FileNotFoundException("找不到 tools/run_android.py。", scriptPath);
        }
        var stopFile = Path.Combine(Path.GetTempPath(), $"maasvwb-{Guid.NewGuid():N}.stop");

        var startInfo = new ProcessStartInfo
        {
            FileName = pythonPath,
            WorkingDirectory = projectRoot,
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            CreateNoWindow = true,
        };
        startInfo.Environment["PYTHONUTF8"] = "1";
        startInfo.Environment["PYTHONIOENCODING"] = "utf-8";
        startInfo.Environment["MAASVWB_ROOT"] = Path.GetFullPath(projectRoot);
        if (!bundledRunner)
        {
            if (windowsHd)
            {
                // Isolated mode ignores PYTHONUTF8 and PYTHONIOENCODING.
                startInfo.ArgumentList.Add("-I");
                startInfo.ArgumentList.Add("-X");
                startInfo.ArgumentList.Add("utf8");
            }
            startInfo.ArgumentList.Add(scriptPath);
        }
        if (windowsHd)
        {
            startInfo.ArgumentList.Add("--platform");
            startInfo.ArgumentList.Add("windows");
            startup?.AddArguments(startInfo.ArgumentList);
            if (targetWindow is not null)
            {
                startInfo.ArgumentList.Add("--hwnd");
                startInfo.ArgumentList.Add(targetWindow.Handle.ToString(System.Globalization.CultureInfo.InvariantCulture));
                startInfo.ArgumentList.Add("--window-pid");
                startInfo.ArgumentList.Add(targetWindow.Pid.ToString(System.Globalization.CultureInfo.InvariantCulture));
            }
            if (onWindow is not null)
                startInfo.ArgumentList.Add("--list-windows");
            if (probeLauncher)
                startInfo.ArgumentList.Add("--probe-launcher");
        }
        else
        {
            if (!string.IsNullOrWhiteSpace(adbPath))
            {
                startInfo.ArgumentList.Add("--adb");
                startInfo.ArgumentList.Add(adbPath);
            }
            if (!string.IsNullOrWhiteSpace(deviceSerial))
            {
                startInfo.ArgumentList.Add("--serial");
                startInfo.ArgumentList.Add(deviceSerial);
            }
        }
        startInfo.ArgumentList.Add("--task");
        startInfo.ArgumentList.Add(category);
        var daily = category == "daily";
        if (daily)
        {
            if (dailyQueue is null || !dailyQueue.Valid() || dailyQueue.Tasks.Length == 0)
                throw new ArgumentException("请选择有效的日常任务。");
            startInfo.ArgumentList.Add("--daily-tasks");
            startInfo.ArgumentList.Add(string.Join(",", dailyQueue.Tasks));
            startInfo.ArgumentList.Add("--refresh-strategy");
            startInfo.ArgumentList.Add(dailyQueue.RefreshStrategy);
            startInfo.ArgumentList.Add("--max-matches");
            startInfo.ArgumentList.Add(dailyQueue.MaxMatches.ToString());
            startInfo.ArgumentList.Add("--run-minutes");
            startInfo.ArgumentList.Add(dailyQueue.RunMinutes.ToString());
            if (dailyQueue.AutoStart && !windowsHd) startInfo.ArgumentList.Add("--auto-start");
        }
        else if (batch is not null)
        {
            startInfo.ArgumentList.Add("--batch");
            startInfo.ArgumentList.Add(string.Join(",", batch));
        }
        else if (string.Equals(category, "dungeon", StringComparison.OrdinalIgnoreCase))
        {
            startInfo.ArgumentList.Add("--profile");
            startInfo.ArgumentList.Add(solutionId);
            startInfo.ArgumentList.Add("--battle-count");
            startInfo.ArgumentList.Add(battleCount.ToString(System.Globalization.CultureInfo.InvariantCulture));
        }
        else if (!launch && !string.Equals(category, "tracker", StringComparison.OrdinalIgnoreCase))
        {
            startInfo.ArgumentList.Add("--solution");
            startInfo.ArgumentList.Add(solutionId);
        }
        if (execute)
        {
            startInfo.ArgumentList.Add("--execute");
        }
        if (skipCompleted && category == "puzzle" && batch is null)
        {
            startInfo.ArgumentList.Add("--skip-completed");
        }
        if (saveDraw)
        {
            startInfo.ArgumentList.Add("--save-draw");
        }
        if (category is "dungeon" or "tracker" && !string.IsNullOrWhiteSpace(deckCode))
        {
            startInfo.ArgumentList.Add("--deck-code");
            startInfo.ArgumentList.Add(deckCode);
        }
        if (execute)
        {
            startInfo.ArgumentList.Add("--stop-file");
            startInfo.ArgumentList.Add(stopFile);
        }

        var process = new Process { StartInfo = startInfo, EnableRaisingEvents = true };
        process.OutputDataReceived += (_, args) =>
        {
            if (args.Data is not null)
            {
                var formatted = FormatOutputLine(args.Data, out var snapshot, daily ? onDaily : null, onWindow, onProbe);
                if (snapshot is not null)
                {
                    TrackerUpdated?.Invoke(this, snapshot);
                }
                if (formatted is not null)
                {
                    onOutput(formatted);
                }
            }
        };
        process.ErrorDataReceived += (_, args) =>
        {
            if (args.Data is not null)
            {
                onOutput($"[错误] {args.Data}");
            }
        };

        try
        {
            lock (_gate)
            {
                ObjectDisposedException.ThrowIf(_disposed, this);
                if (_process is not null)
                {
                    throw new InvalidOperationException("已有任务正在运行。");
                }
                if (!process.Start())
                {
                    throw new InvalidOperationException("无法启动自动化进程。");
                }
                _process = process;
                // Give only this foreground-enabled child the right to ask for
                // focus. Python still verifies the actual foreground and hit target.
                if (windowsHd && startup?.Foreground == true)
                    AllowSetForegroundWindow(process.Id);
                _stopFile = execute ? stopFile : null;
                _stopRequested = false;
                _stopTask = null;
            }
            process.BeginOutputReadLine();
            process.BeginErrorReadLine();
            await process.WaitForExitAsync(cancellationToken);
            return process.ExitCode;
        }
        catch (OperationCanceledException)
        {
            await StopAsync();
            throw;
        }
        finally
        {
            Task? stopTask;
            lock (_gate)
            {
                stopTask = ReferenceEquals(_process, process) ? _stopTask : null;
            }
            if (stopTask is not null)
            {
                await stopTask;
            }
            lock (_gate)
            {
                if (ReferenceEquals(_process, process))
                {
                    _process = null;
                    _stopFile = null;
                }
            }
            process.Dispose();
            try
            {
                if (File.Exists(stopFile))
                {
                    File.Delete(stopFile);
                }
            }
            catch (IOException)
            {
                // A stale stop marker is harmless and uses a unique temporary name.
            }
            catch (UnauthorizedAccessException)
            {
                // Do not replace the automation result with a cleanup failure.
            }
        }
    }

    public void Stop() => _ = StopAsync();

    public Task StopAsync()
    {
        lock (_gate)
        {
            if (_process is null)
            {
                return Task.CompletedTask;
            }
            _stopRequested = true;
            return _stopTask ??= StopProcessAsync(_process, _stopFile);
        }
    }

    private async Task StopProcessAsync(Process process, string? stopFile)
    {
        var stopSignalWritten = false;
        if (!string.IsNullOrWhiteSpace(stopFile))
        {
            try
            {
                File.WriteAllText(stopFile, "stop", Encoding.UTF8);
                stopSignalWritten = true;
            }
            catch (IOException)
            {
                // The fallback below terminates the process immediately.
            }
            catch (UnauthorizedAccessException)
            {
                // The fallback below terminates the process immediately.
            }
        }

        var exited = process.WaitForExitAsync();
        if (stopSignalWritten)
        {
            await Task.WhenAny(exited, Task.Delay(TimeSpan.FromSeconds(8)));
        }
        lock (_gate)
        {
            if (ReferenceEquals(_process, process))
            {
                KillProcess(process);
            }
        }
        await exited;
    }

    private static string? FormatOutputLine(string line, out TrackerSnapshot? snapshot,
        Action<DailyEvent>? onDaily, Action<GameWindow>? onWindow, Action<string>? onProbe)
    {
        snapshot = null;
        const string prefix = "@maasvwb-event ";
        if (!line.StartsWith(prefix, StringComparison.Ordinal))
        {
            return line;
        }
        try
        {
            using var document = JsonDocument.Parse(line[prefix.Length..]);
            var root = document.RootElement;
            if (root.TryGetProperty("event", out var eventProp))
            {
                var eventType = eventProp.GetString();
                if (eventType == "window_probe" && root.TryGetProperty("message", out var summary))
                    onProbe?.Invoke(summary.GetString() ?? "");
                if (eventType == "game_window" && onWindow is not null
                    && root.TryGetProperty("hwnd", out var handle) && handle.TryGetInt64(out var hwnd) && hwnd > 0
                    && root.TryGetProperty("pid", out var process) && process.TryGetInt32(out var pid) && pid > 0)
                {
                    onWindow(new GameWindow(hwnd, pid));
                    return null;
                }
                if (onDaily is not null && root.TryGetProperty("run_id", out _))
                {
                    if (root.Deserialize<DailyEvent>(DailyEvent.Json) is { } update)
                        onDaily(update);
                }
                if (eventType == "deck_update")
                {
                    snapshot = ParseTrackerSnapshot(root);
                    return null;
                }
            }
            if (root.TryGetProperty("message", out var message))
            {
                return $"[状态] {message.GetString()}";
            }
        }
        catch (JsonException)
        {
            return $"[事件格式错误] {line}";
        }
        catch (Exception error) when (error is InvalidOperationException or FormatException or OverflowException)
        {
            return $"[事件字段错误] {line}";
        }
        return line;
    }

    private static TrackerSnapshot? ParseTrackerSnapshot(JsonElement root)
    {
        if (!root.TryGetProperty("entries", out var entriesEl) ||
            entriesEl.ValueKind != JsonValueKind.Array)
        {
            return null;
        }
        var total = root.TryGetProperty("total", out var totalEl) ? totalEl.GetInt32() : 0;
        var entries = new List<TrackerEntry>();
        foreach (var item in entriesEl.EnumerateArray())
        {
            var name = item.TryGetProperty("name", out var nameEl)
                ? nameEl.GetString() ?? string.Empty
                : string.Empty;
            var count = item.TryGetProperty("remaining", out var countEl) ? countEl.GetInt32() : 0;
            if (count > 0)
            {
                entries.Add(new TrackerEntry(name, count));
            }
        }
        return new TrackerSnapshot(entries, total,
            root.TryGetProperty("session_id", out var session) ? session.GetString() ?? "" : "",
            root.TryGetProperty("sequence", out var sequence) ? sequence.GetInt64() : 0,
            root.TryGetProperty("state", out var state) ? state.GetString() ?? "" : "",
            root.TryGetProperty("reason", out var reason) ? reason.GetString() ?? "" : "");
    }

    private static void KillProcess(Process process)
    {
        try
        {
            if (!process.HasExited)
            {
                // Kill(entireProcessTree) can leave grandchildren alive
                // behind the Windows venv Python launcher. Use the OS tree
                // terminator while the owned root process still exists.
                var startInfo = new ProcessStartInfo
                {
                    FileName = Path.Combine(Environment.SystemDirectory, "taskkill.exe"),
                    UseShellExecute = false,
                    CreateNoWindow = true,
                    RedirectStandardOutput = true,
                    RedirectStandardError = true,
                };
                startInfo.ArgumentList.Add("/PID");
                startInfo.ArgumentList.Add(process.Id.ToString(System.Globalization.CultureInfo.InvariantCulture));
                startInfo.ArgumentList.Add("/T");
                startInfo.ArgumentList.Add("/F");
                using var killer = Process.Start(startInfo)!;
                var output = killer.StandardOutput.ReadToEndAsync();
                var errors = killer.StandardError.ReadToEndAsync();
                killer.WaitForExit();
                Task.WhenAll(output, errors).GetAwaiter().GetResult();
                if (process.HasExited) return;
                process.Kill(entireProcessTree: true);
            }
        }
        catch (InvalidOperationException)
        {
            // The process may exit between HasExited and Kill.
        }
    }

    public void Dispose()
    {
        lock (_gate)
        {
            if (_disposed) return;
            _disposed = true;
            if (_process is not null)
            {
                // Desktop Exit cannot await a thread-pool stop timer.
                _stopRequested = true;
                KillProcess(_process);
            }
        }
    }
}
