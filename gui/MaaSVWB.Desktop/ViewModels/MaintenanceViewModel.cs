using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class MaintenanceViewModel : ViewModelBase, IDisposable
{
    private readonly string _root;
    private readonly Func<(string Root, string Runner)> _runtime;
    private readonly Func<bool> _busy;
    private readonly bool _elevated;
    private readonly ActivityViewModel _activity;
    private (string Root, string Runner)? _checkedRuntime;
    private RuntimeCheck _check;
    private DateTimeOffset? _checkedAt;
    private readonly CancellationTokenSource _lifetime = new();
    private readonly AutomationService _runner = new();
    private readonly HttpClient? _http;
    private bool _started, _checking, _working, _confirmCleanup;
    private PublishedRelease? _latest;
    private string _updateStatus = "尚未检查更新", _diagnostics = "", _aboutStatus = "";

    public MaintenanceViewModel(MaintenanceSettings? settings, string root,
        Func<(string Root, string Runner)> runtime, Func<bool> busy, bool elevated, ActivityViewModel activity,
        HttpClient? http = null)
    {
        _root = root;
        _runtime = runtime;
        _busy = busy;
        _elevated = elevated;
        _activity = activity;
        _http = http;
        Settings = settings ?? new();
        if (Settings.LogLimit is < 100 or > 10000) Settings.LogLimit = 2000;
        if (Settings.RetentionDays is < 1 or > 365) Settings.RetentionDays = 7;
        CheckNow = new(CheckAsync);
        DownloadUpdate = new(DownloadUpdateAsync);
        CancelUpdate = new(CancelUpdateCore);
        InstallUpdate = new(InstallUpdateAsync);
        OpenRelease = new(() => Open(_latest?.Page ?? ReleaseCatalog.Repository + "/releases", text => UpdateStatus = text));
        OpenProject = new(() => Open(ReleaseCatalog.Repository, text => AboutStatus = text));
        OpenHistory = new(() => Open(ReleaseCatalog.Repository + "/releases", text => AboutStatus = text));
        OpenLogs = new(() => OpenDirectory(Path.Combine(_root, "debug")));
        OpenConfig = new(() => OpenDirectory(Path.GetDirectoryName(SettingsStore.SettingsPath)!));
        SelfCheck = new(SelfCheckAsync);
        Scan = new(() => CleanAsync(false));
        Clean = new(() => ConfirmCleanup ? CleanAsync(true) : Task.CompletedTask);
        CancelCleanup = new(ResetPrompt);
    }

    public MaintenanceSettings Settings { get; }
    public string FrameworkVersion { get; } = ReleaseCatalog.FrameworkVersion();
    public string Architecture => $"Windows {RuntimeInformation.ProcessArchitecture} · {RuntimeInformation.FrameworkDescription}";
    public string LatestVersion => _latest?.Tag ?? "—";
    public string Notes => _latest?.Notes ?? "";
    public bool HasRelease => _latest is not null;
    public bool HasUpdate => _latest is not null && ReleaseTag.Parse(CurrentVersion) is { } current
        && _latest.Version.CompareTo(current) > 0;
    public string UpdateStatus { get => _updateStatus; private set => SetProperty(ref _updateStatus, value); }
    public string Diagnostics { get => _diagnostics; private set => SetProperty(ref _diagnostics, value); }
    public string AboutStatus { get => _aboutStatus; private set => SetProperty(ref _aboutStatus, value); }
    public bool Checking
    {
        get => _checking;
        private set { if (SetProperty(ref _checking, value)) UpdateButtons(); }
    }
    public bool Working { get => _working; private set => SetProperty(ref _working, value); }
    public bool ConfirmCleanup { get => _confirmCleanup; private set => SetProperty(ref _confirmCleanup, value); }
    public bool CheckOnStartup
    {
        get => Settings.CheckOnStartup;
        set { Settings.CheckOnStartup = value; OnPropertyChanged(); }
    }
    public int Channel
    {
        get => Settings.IncludePrereleases ? 1 : 0;
        set
        {
            if (value is not (0 or 1) || value == Channel || !CanCheck) return;
            Settings.IncludePrereleases = value == 1;
            OnPropertyChanged();
            SetLatest(null);
            UpdateStatus = "频道已更改，请重新检查。";
        }
    }
    public int LogLimit
    {
        get => Settings.LogLimit;
        set { Settings.LogLimit = Math.Clamp(value, 100, 10000); OnPropertyChanged(); }
    }
    public bool AutoClean
    {
        get => Settings.AutoClean;
        set { Settings.AutoClean = value; OnPropertyChanged(); }
    }
    public int RetentionDays
    {
        get => Settings.RetentionDays;
        set
        {
            if (Working || value == RetentionDays) return;
            Settings.RetentionDays = Math.Clamp(value, 1, 365);
            OnPropertyChanged();
            ResetPrompt();
        }
    }

    public AsyncCommand CheckNow { get; }
    public RelayCommand OpenRelease { get; }
    public RelayCommand OpenProject { get; }
    public RelayCommand OpenHistory { get; }
    public RelayCommand OpenLogs { get; }
    public RelayCommand OpenConfig { get; }
    public AsyncCommand SelfCheck { get; }
    public AsyncCommand Scan { get; }
    public AsyncCommand Clean { get; }
    public RelayCommand CancelCleanup { get; }

    // Run only when the desktop window opens. Loading settings alone must not trigger I/O.
    public async Task StartAsync()
    {
        if (_started || _lifetime.IsCancellationRequested) return;
        _started = true;
        var update = CheckOnStartup ? CheckAsync() : Task.CompletedTask;
        if (AutoClean)
        {
            // Initial device discovery may still be in progress. Never delay a scheduled run.
            try
            {
                var token = _lifetime.Token;
                for (var i = 0; _busy() && i < 10; i++) await Task.Delay(500, token);
                if (AutoClean && !ConfirmCleanup && !Working) await CleanAsync(true);
            }
            catch (OperationCanceledException) { }
        }
        await update;
    }

    private void SetLatest(PublishedRelease? release)
    {
        _latest = release;
        OnPropertyChanged(nameof(LatestVersion));
        OnPropertyChanged(nameof(Notes));
        OnPropertyChanged(nameof(HasRelease));
        OnPropertyChanged(nameof(HasUpdate));
        OnPropertyChanged(nameof(CanDownload));
    }

    private async Task CheckAsync()
    {
        if (!CanCheck || _lifetime.IsCancellationRequested) return;
        Checking = true;
        SetLatest(null);
        UpdateStatus = "正在查询 GitHub Releases…";
        try
        {
            SetLatest(await ReleaseCatalog.LatestAsync(Settings.IncludePrereleases, _lifetime.Token, _http));
            UpdateStatus = !HasRelease ? "未找到符合当前频道的版本。"
                : HasUpdate && _latest?.Package is { } package
                    ? $"发现新版本 {LatestVersion}，适用于 Windows {RuntimeInformation.ProcessArchitecture}，共 {package.Bytes / 1048576d:F1} MiB。"
                : HasUpdate ? "未找到与当前架构匹配且带校验值的安装包，请打开发布页。"
                : ReleaseTag.Parse(CurrentVersion) is null ? "当前构建没有可比较的版本号，请手动核对。"
                : "该频道没有更新的版本。";
        }
        catch (OperationCanceledException) { UpdateStatus = "检查超时，请稍后重试。"; }
        catch (HttpRequestException e)
        {
            UpdateStatus = e.StatusCode is { } code
                ? $"GitHub 返回 HTTP {(int)code}，请稍后重试或打开发布页。"
                : "无法连接 GitHub，请检查网络或打开发布页。";
        }
        catch (JsonException) { UpdateStatus = "无法读取版本信息，请打开发布页。"; }
        finally { Checking = false; }
    }

    private void ResetPrompt()
    {
        if (!ConfirmCleanup) return;
        ConfirmCleanup = false;
        Diagnostics = "";
    }

    private bool BeginWork()
    {
        if (Working || _lifetime.IsCancellationRequested) return false;
        ResetPrompt();
        if (_busy())
        {
            Diagnostics = "请等待当前任务或导出完成后再试。";
            return false;
        }
        Working = true;
        return true;
    }

    private async Task CleanAsync(bool delete)
    {
        if (!BeginWork()) return;
        try
        {
            var days = RetentionDays;
            var token = _lifetime.Token;
            Diagnostics = delete ? "正在清理过期文件…" : "正在检查可清理的文件…";
            var result = await Task.Run(() => DiagnosticRetention.Inspect(_root, days, delete, token), token);
            ConfirmCleanup = !delete && result.Count > 0;
            Diagnostics = (delete ? "已清理 " : "可清理 ") + result.Summary;
        }
        catch (OperationCanceledException) { }
        catch (Exception e) { Diagnostics = $"清理未完成。{e.Message}"; }
        finally { Working = false; }
    }

    private (string Root, string Runner) Runtime => _elevated ? WindowsHdAdmin.LocalRuntime() : _runtime();

    public async Task SelfCheckAsync()
    {
        if (!BeginWork()) return;
        Diagnostics = "正在检查 OCR 模型、解法、卡牌和运行依赖…";
        _check = RuntimeCheck.Unavailable;
        _checkedRuntime = null;
        try
        {
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(_lifetime.Token);
            timeout.CancelAfter(TimeSpan.FromSeconds(90));
            var passed = false;
            var last = "";
            var runtime = Runtime;
            _checkedRuntime = runtime;
            var expected = Path.TrimEndingDirectorySeparator(Path.GetFullPath(runtime.Root));
            var exit = await _runner.RunAsync(runtime, new RunnerTarget(Platform: _elevated ? RunnerPlatform.Windows : RunnerPlatform.Android),
                new AutomationRequest.SelfCheck(path => passed = expected.Equals(
                    Path.TrimEndingDirectorySeparator(path), StringComparison.OrdinalIgnoreCase)),
                line => { if (!string.IsNullOrWhiteSpace(line)) last = line[..Math.Min(500, line.Length)]; },
                cancellationToken: timeout.Token);
            (_check, Diagnostics) = (exit, passed) switch
            {
                (0, true) => (RuntimeCheck.Passed, "环境自检通过。运行依赖、资源和自定义动作均已加载。"),
                (0, false) => (RuntimeCheck.Incomplete, "未收到当前项目的完整自检结果，请检查版本和目录。"),
                _ => (last.StartsWith("[错误] OCR model is missing or empty:", StringComparison.Ordinal)
                    ? RuntimeCheck.MissingOcr : RuntimeCheck.Failed, $"环境自检失败（退出码 {exit}）。{last}")
            };
        }
        catch (OperationCanceledException) { _check = RuntimeCheck.Interrupted; Diagnostics = "自检已取消或超时。"; }
        catch (Exception e) { Diagnostics = $"自检未完成。{e.Message}"; }
        finally { _checkedAt = DateTimeOffset.UtcNow; Working = false; }
    }

    public async Task ExportReportAsync(Func<string, Task<Stream?>> open)
    {
        if (!BeginWork()) return;
        try
        {
            var now = DateTimeOffset.UtcNow;
            var (category, state) = _activity.ReportTask();
            var check = _check;
            // Never attribute an earlier success to a newly selected interpreter.
            try { if (_checkedRuntime is { } previous && previous != Runtime) check = RuntimeCheck.NotRun; }
            catch (Exception e) when (e is InvalidOperationException or IOException or UnauthorizedAccessException)
            { check = RuntimeCheck.NotRun; }
            var text = DiagnosticReport.Format(now, CurrentVersion, _activity.Daily.Platform, category, state,
                check, check == RuntimeCheck.NotRun ? null : _checkedAt,
                _activity.BrowsingHistory ? HdrCheck.Unknown : _activity.LastHdr);
            var stream = await open($"MaaSVWB-diagnostic-{now:yyyyMMdd-HHmmss}.txt");
            if (stream is null) { Diagnostics = "已取消导出。"; return; }
            await using (stream)
            {
                if (stream.CanSeek) stream.SetLength(0);
                await using var writer = new StreamWriter(stream, leaveOpen: true);
                await writer.WriteAsync(text);
            }
            Diagnostics = "已保存可分享诊断报告。";
        }
        catch (OperationCanceledException) { Diagnostics = "已取消导出。"; }
        catch (Exception) { Diagnostics = "诊断报告导出失败，请检查保存位置和写入权限。"; }
        finally { Working = false; }
    }

    private void OpenDirectory(string path)
    {
        ResetPrompt();
        Diagnostics = "";
        try { Open(Directory.CreateDirectory(path).FullName, text => Diagnostics = text); }
        catch (Exception e) { Diagnostics = $"无法打开目录。{e.Message}"; }
    }

    private static void Open(string target, Action<string> error)
    {
        try { using var process = Process.Start(new ProcessStartInfo(target) { UseShellExecute = true }); }
        catch (Exception e) { error($"无法打开。{e.Message}"); }
    }

    public void Dispose()
    {
        if (_lifetime.IsCancellationRequested) return;
        _lifetime.Cancel();
        _download?.Dispose();
        _runner.Dispose();
        _lifetime.Dispose();
    }
}
