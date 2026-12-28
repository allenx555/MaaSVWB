using System.Collections.Generic;
using System.Diagnostics;
using System.Text;
using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public sealed record GameWindow(long Handle, int Pid)
{
    public override string ToString() => $"PID {Pid} · 0x{Handle:X}";

    public static GameWindow? Select(IReadOnlyList<GameWindow> windows, GameWindow? preferred) =>
        preferred is null ? windows.Count == 1 ? windows[0] : null
                          : windows.FirstOrDefault(window => window == preferred);
}

public sealed record WindowsStartup(string Route, string Entry = "", string Instance = "",
    bool Foreground = false, bool Restart = false, bool Close = false, string LoginPlatform = "current")
{
    public void AddArguments(ICollection<string> args)
    {
        if (Route is not ("running" or "launcher" or "entry" or "mumu" or "sevo"))
            throw new ArgumentException("高清版启动方式无效。");
        if (Route == "sevo" && (Foreground || Instance != ""))
            throw new ArgumentException("SEVO 独立启动不能指定前台鼠标或 MuMu 实例。");
        args.Add("--windows-start");
        args.Add(Route);
        if (LoginPlatform is not ("current" or "android" or "ios"))
            throw new ArgumentException("高清版登录平台无效。");
        if (LoginPlatform != "current")
        {
            args.Add("--windows-login-platform");
            args.Add(LoginPlatform);
        }
        if (Route == "mumu" && string.IsNullOrWhiteSpace(Entry) != string.IsNullOrWhiteSpace(Instance))
            throw new ArgumentException("请同时填写 MuMu 程序路径和实例编号，或清空两项以自动检测。");
        var manualMuMu = Route == "mumu" && !string.IsNullOrWhiteSpace(Entry);
        if (Route is "entry" or "sevo" || manualMuMu)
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
        if (manualMuMu)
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

    public async Task<IReadOnlyList<GameWindow>> FindWindowsAsync(
        (string Root, string Runner) runtime, Action<string> onOutput, CancellationToken cancellationToken)
    {
        var found = new List<GameWindow>();
        var code = await RunAsync(runtime, new(WindowsHd: true), new AutomationRequest.ListWindows(),
            onOutput, cancellationToken: cancellationToken, onWindow: found.Add);
        cancellationToken.ThrowIfCancellationRequested();
        if (WasStopped) throw new OperationCanceledException();
        if (code != 0) throw new InvalidOperationException("查找窗口失败，请检查 Runner 版本。");
        return found;
    }

    public async Task<int> RunAsync(
        (string Root, string Runner) runtime,
        RunnerTarget target,
        AutomationRequest request,
        Action<string> onOutput,
        bool saveDraw = false,
        CancellationToken cancellationToken = default,
        Action<DailyEvent>? onDaily = null,
        Action<GameWindow>? onWindow = null,
        Action<string>? onProbe = null,
        CardResourcePack? trackerPack = null)
    {
        cancellationToken.ThrowIfCancellationRequested();
        var (projectRoot, pythonPath) = runtime;
        var stopFile = Path.Combine(Path.GetTempPath(), $"maasvwb-{Guid.NewGuid():N}.stop");
        var arguments = request.BuildArguments(target, stopFile, saveDraw);
        var tracking = request is AutomationRequest.Execute { Category: "tracker" };
        var daily = request is AutomationRequest.Execute { Category: "daily" };
        var bundledRunner = string.Equals(
            Path.GetFileNameWithoutExtension(pythonPath),
            "MaaSVWB.Runner",
            StringComparison.OrdinalIgnoreCase);
        var scriptPath = Path.Combine(projectRoot, "tools", "run_android.py");
        if (!bundledRunner && !File.Exists(scriptPath))
        {
            throw new FileNotFoundException("找不到 tools/run_android.py。", scriptPath);
        }

        var startInfo = new ProcessStartInfo
        {
            FileName = pythonPath,
            WorkingDirectory = projectRoot,
            UseShellExecute = false,
            RedirectStandardInput = tracking,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8,
            StandardErrorEncoding = Encoding.UTF8,
            CreateNoWindow = true,
        };
        startInfo.Environment["PYTHONUTF8"] = "1";
        startInfo.Environment["PYTHONIOENCODING"] = "utf-8";
        startInfo.Environment["MAASVWB_ROOT"] = Path.GetFullPath(projectRoot);
        if (tracking) startInfo.Environment["MAASVWB_TRACKER_INPUT"] = "1";
        startInfo.Environment.Remove("MAASVWB_TRACKER_PACK");
        startInfo.Environment.Remove("MAASVWB_TRACKER_PACK_SHA256");
        if (tracking && trackerPack != null)
        {
            startInfo.Environment["MAASVWB_TRACKER_PACK"] = trackerPack.Path;
            startInfo.Environment["MAASVWB_TRACKER_PACK_SHA256"] = trackerPack.Sha256;
        }
        if (!bundledRunner)
        {
            if (target.WindowsHd)
            {
                // Isolated mode ignores PYTHONUTF8 and PYTHONIOENCODING.
                startInfo.ArgumentList.Add("-I");
                startInfo.ArgumentList.Add("-X");
                startInfo.ArgumentList.Add("utf8");
            }
            startInfo.ArgumentList.Add(scriptPath);
        }
        foreach (var argument in arguments) startInfo.ArgumentList.Add(argument);

        var process = new Process { StartInfo = startInfo, EnableRaisingEvents = true };
        process.OutputDataReceived += (_, args) =>
        {
            if (args.Data is not null)
            {
                var formatted = FormatOutputLine(args.Data, out var snapshot, daily ? onDaily : null, onWindow, onProbe,
                    (request as AutomationRequest.SelfCheck)?.Passed);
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
                if (target.WindowsHd && (target.Startup?.Foreground == true
                    || request is AutomationRequest.Execute { Category: not "tracker" }))
                    AllowSetForegroundWindow(process.Id);
                _stopFile = request.IsExecution ? stopFile : null;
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
        Action<DailyEvent>? onDaily, Action<GameWindow>? onWindow, Action<string>? onProbe, Action<string>? onChecked)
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
                if (eventType == "self_check" && onChecked is not null
                    && root.TryGetProperty("state", out var state) && state.GetString() == "succeeded"
                    && root.TryGetProperty("role", out var role) && role.GetString() == "runner"
                    && root.TryGetProperty("native_check", out var check) && check.GetString() == "resource_registration"
                    && root.TryGetProperty("project_root", out var path) && path.GetString() is { } project)
                    onChecked(project);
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
                    try { snapshot = TrackerSnapshot.Parse(root); }
                    catch (JsonException) { return $"[事件字段错误] {line}"; }
                    return snapshot is null ? $"[事件字段错误] {line}" : null;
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

    // Use the private child pipe only for the standalone observer. No game
    // commands or file paths are accepted on this channel.
    public bool SendTrackerEdit(TrackerEdit edit)
    {
        lock (_gate)
        {
            if (_stopRequested || _process is not { HasExited: false, StartInfo.RedirectStandardInput: true })
                return false;
            try
            {
                _process.StandardInput.WriteLine(JsonSerializer.Serialize(edit, TrackerSnapshot.Json));
                return true;
            }
            catch (Exception e) when (e is IOException or InvalidOperationException)
            {
                return false;
            }
        }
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
