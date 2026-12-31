using System.Collections.Generic;
using System.Diagnostics;
using System.Globalization;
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

public sealed record WindowsStartup(string Route, bool Foreground = false, bool Restart = false,
    bool Close = false, string LoginPlatform = "current", string MuMuCli = "", string MuMuIndex = "")
{
    public void AddArguments(ICollection<string> args)
    {
        if (Route is not ("running" or "launcher" or "mumu" or "steam" or "epic"))
            throw new ArgumentException("不支持该 Windows 启动方式。");
        if ((Route is "steam" or "epic") && (Foreground || LoginPlatform != "current"))
            throw new ArgumentException("国际服不使用国服启动器和登录平台。");
        args.Add("--windows-start");
        args.Add(Route);
        if (MuMuCli != "" || MuMuIndex != "")
        {
            if (Route != "mumu" || !AndroidEmulator.ValidCli(MuMuCli) ||
                !int.TryParse(MuMuIndex, NumberStyles.None, CultureInfo.InvariantCulture, out var index))
                throw new ArgumentException("请同时填写本机 mumu-cli.exe 完整路径和有效的实例编号，或清空两项自动检测。");
            args.Add("--windows-entry");
            args.Add(MuMuCli);
            args.Add("--mumu-index");
            args.Add(index.ToString(CultureInfo.InvariantCulture));
        }
        if (LoginPlatform is not ("current" or "android" or "ios"))
            throw new ArgumentException("高清版登录平台无效。");
        if (LoginPlatform != "current")
        {
            args.Add("--windows-login-platform");
            args.Add(LoginPlatform);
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
    private EventWaitHandle? _stopFallback;
    private volatile string? _stopPhase;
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

    public async Task<(int Code, string? Scene)> LaunchAsync(
        (string Root, string Runner) runtime, RunnerPlatform platform, WindowsStartup startup,
        bool elevated, Action<string> onOutput, Action<HdrCheck> onHdr)
    {
        using var log = WindowsHdAdmin.CreateLaunchLog(runtime.Root, platform);
        void Write(string message)
        {
            lock (log) log.WriteLine($"[{DateTime.Now:HH:mm:ss}] {message}");
            onOutput(message);
        }
        Write($"{platform.Title()} elevated={elevated} foreground={startup.Foreground} route={startup.Route}");
        string? scene = null;
        var code = await RunAsync(runtime, new(Platform: platform, Startup: startup),
            new AutomationRequest.Launch(), Write, onProbe: message => scene = message, onHdr: onHdr);
        Write($"exit={code}");
        return (code, scene);
    }

    public async Task<IReadOnlyList<GameWindow>> FindWindowsAsync(
        (string Root, string Runner) runtime, Action<string> onOutput, CancellationToken cancellationToken,
        RunnerPlatform platform = RunnerPlatform.Windows)
    {
        var found = new List<GameWindow>();
        var code = await RunAsync(runtime, new(Platform: platform), new AutomationRequest.ListWindows(),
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
        CardResourcePack? trackerPack = null, Action<HdrCheck>? onHdr = null, Action<LiquefyEvent>? onLiquefy = null)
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
        var stopName = $@"Local\MaaSVWB.Stop.{Guid.NewGuid():N}";
        using var fallback = request.IsExecution ? new EventWaitHandle(false, EventResetMode.ManualReset, stopName) : null;
        startInfo.Environment.Remove("MAASVWB_STOP_EVENT");
        if (fallback != null) startInfo.Environment["MAASVWB_STOP_EVENT"] = stopName;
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
            if (target.IsPc)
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
                    (request as AutomationRequest.SelfCheck)?.Passed, onHdr,
                    request is AutomationRequest.Execute { Category: "liquefy" } ? onLiquefy : null);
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
                if (request.UsesForeground(target))
                    AllowSetForegroundWindow(process.Id);
                _stopFile = request.IsExecution ? stopFile : null;
                _stopFallback = fallback;
                _stopPhase = null;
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
                    _stopFallback = null;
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
        if (!string.IsNullOrWhiteSpace(stopFile))
        {
            try
            {
                File.WriteAllText(stopFile, "stop", Encoding.UTF8);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                _stopFallback?.Set();
            }
        }

        var exited = process.WaitForExitAsync();
        // A hung Runner cannot extend its budget by repeating a progress event.
        var elapsed = Stopwatch.StartNew();
        var deadline = TimeSpan.FromSeconds(8);
        while (stopFile != null && !process.HasExited)
        {
            if (_stopPhase == "cleaned") deadline = TimeSpan.FromSeconds(Math.Min(deadline.TotalSeconds, elapsed.Elapsed.TotalSeconds + 2));
            else if (_stopPhase == "cleaning") deadline = TimeSpan.FromSeconds(60);
            else if (_stopPhase == "stopping") deadline = TimeSpan.FromSeconds(15);
            if (elapsed.Elapsed >= deadline) break;
            await Task.WhenAny(exited, Task.Delay(100)).ConfigureAwait(false);
        }
        lock (_gate)
        {
            if (ReferenceEquals(_process, process))
            {
                KillProcess(process);
            }
        }
        await Task.WhenAny(exited, Task.Delay(TimeSpan.FromSeconds(3))).ConfigureAwait(false);
    }

    private string? FormatOutputLine(string line, out TrackerSnapshot? snapshot,
        Action<DailyEvent>? onDaily, Action<GameWindow>? onWindow, Action<string>? onProbe, Action<string>? onChecked,
        Action<HdrCheck>? onHdr, Action<LiquefyEvent>? onLiquefy)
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
                if (eventType == "control" && root.TryGetProperty("state", out var phase))
                {
                    // The stop monitor can report after the main thread began cleanup.
                    _stopPhase = phase.GetString() switch
                    {
                        "stopping" => _stopPhase ?? "stopping",
                        "cleaning" when _stopPhase != "cleaned" => "cleaning",
                        "cleaned" => "cleaned",
                        _ => _stopPhase
                    };
                }
                if (eventType == "windows_hdr" && root.TryGetProperty("state", out var hdr))
                    onHdr?.Invoke(hdr.GetString() switch
                    {
                        "enabled" => HdrCheck.Enabled, "auto_off" => HdrCheck.AutoOff,
                        "display_off" => HdrCheck.DisplayOff, _ => HdrCheck.Unknown
                    });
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
                if (eventType == "liquefy" && onLiquefy is not null &&
                    root.Deserialize<LiquefyEvent>(LiquefyEvent.Json) is { State: not null, Message: not null } progress)
                    onLiquefy(progress);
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
                if (killer.WaitForExit(3000)) Task.WhenAll(output, errors).Wait(1000);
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
        Task stop;
        lock (_gate)
        {
            if (_disposed) return;
            _disposed = true;
            stop = StopAsync();
        }
        // The desktop exit callback is synchronous. Keep the same bounded stop protocol.
        stop.GetAwaiter().GetResult();
    }
}
