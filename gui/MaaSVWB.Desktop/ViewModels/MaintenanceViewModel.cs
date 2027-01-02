using System.ComponentModel;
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
    private int? _automaticDays;
    private PublishedRelease? _latest;
    private string _updateStatus = Tr("maintenance.updatesNotCheckedYet"), _diagnostics = "", _aboutStatus = "";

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
        if (Settings.RetentionDays is < 1 or > 365) Settings.RetentionDays = MaintenanceSettings.DefaultRetentionDays;
        ApplySavedCleanup();
        if (Settings.LoadFailed) Diagnostics = Tr("maintenance.cleanupSettingsUnreadable");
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
            UpdateStatus = Tr("maintenance.channelChangedCheckAgain");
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
        set
        {
            Settings.AutoClean = value;
            if (!value) _automaticDays = null;
            OnPropertyChanged();
        }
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
    internal TimeSpan CleanupInterval { get; init; } = TimeSpan.FromMinutes(1);

    // The editor is live for manual previews. Only a successful save may enable
    // automatic deletion or change its retention period.
    internal void ApplySavedCleanup()
    {
        _automaticDays = AutoClean ? RetentionDays : null;
        if (Settings.LoadFailed && Diagnostics == Tr("maintenance.cleanupSettingsUnreadable")) Diagnostics = "";
    }

    // Run only when the desktop window opens. Loading settings alone must not trigger I/O.
    public async Task StartAsync()
    {
        if (_started || _lifetime.IsCancellationRequested) return;
        _started = true;
        var token = _lifetime.Token;
        var update = CheckOnStartup ? CheckAsync() : Task.CompletedTask;
        await RunAutomaticCleanupAsync();
        _ = RepeatCleanupAsync(token);
        await update;
    }

    private async Task RepeatCleanupAsync(CancellationToken token)
    {
        using var timer = new PeriodicTimer(CleanupInterval);
        try
        {
            while (await timer.WaitForNextTickAsync(token))
                await RunAutomaticCleanupAsync();
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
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
        UpdateStatus = Tr("hub.checking");
        try
        {
            SetLatest(await ReleaseCatalog.LatestAsync(Settings.IncludePrereleases, _lifetime.Token, _http));
            UpdateStatus = !HasRelease ? Tr("maintenance.noReleasesOnChannel")
                : HasUpdate && _latest?.Package is { } package
                    ? Tr("maintenance.packageFound", LatestVersion, RuntimeInformation.ProcessArchitecture, package.Bytes / 1048576d)
                : HasUpdate ? Tr("maintenance.packageUnavailable")
                : ReleaseTag.Parse(CurrentVersion) is null ? Tr("maintenance.buildHasNoComparableVersionCheck")
                : Tr("maintenance.noNewerReleasesOnChannel");
        }
        catch (OperationCanceledException) { UpdateStatus = Tr("maintenance.checkTimedOutTryAgainLater"); }
        catch (HttpRequestException e)
        {
            UpdateStatus = e.StatusCode is { } code
                ? Tr("maintenance.githubUnavailable", (int)code)
                : Tr("maintenance.cannotReachGithubCheckConnectionOpen");
        }
        catch (JsonException) { UpdateStatus = Tr("maintenance.cannotReadVersionInformationOpenRelease"); }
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
            Diagnostics = Tr("maintenance.waitCurrentTaskExportFinish");
            return false;
        }
        Working = true;
        return true;
    }

    internal Task RunAutomaticCleanupAsync()
    {
        // Long-running tasks generate most images. Skip files in use, not the entire run.
        if (_automaticDays is not int days || _activity.Exporting || ConfirmCleanup || Working || _lifetime.IsCancellationRequested)
            return Task.CompletedTask;
        return CleanAsync(true, days);
    }

    private async Task CleanAsync(bool delete, int? automaticDays = null)
    {
        var automatic = automaticDays.HasValue;
        if (automatic) Working = true;
        else if (!BeginWork()) return;
        using var cleanup = CancellationTokenSource.CreateLinkedTokenSource(_lifetime.Token);
        void StopForExport(object? sender, PropertyChangedEventArgs e)
        {
            if (e.PropertyName == nameof(ActivityViewModel.Exporting) && _activity.Exporting) cleanup.Cancel();
        }
        _activity.PropertyChanged += StopForExport;
        try
        {
            var days = automaticDays ?? RetentionDays;
            var token = cleanup.Token;
            if (!automatic)
                Diagnostics = delete ? Tr("maintenance.removingExpiredFiles") : Tr("maintenance.checkingExpiredFiles");
            var result = await Task.Run(() => DiagnosticRetention.Inspect(_root, days, delete, token), token);
            if (automatic) return;
            ConfirmCleanup = !delete && result.Count > 0;
            Diagnostics = (delete ? Tr("maintenance.cleaned") : Tr("maintenance.available")) + result.Summary;
        }
        catch (OperationCanceledException) { if (!automatic) Diagnostics = ""; }
        catch (Exception e) { Diagnostics = Tr("maintenance.cleanupIncomplete", e.Message); }
        finally
        {
            _activity.PropertyChanged -= StopForExport;
            Working = false;
        }
    }

    private (string Root, string Runner) Runtime => _elevated ? WindowsHdAdmin.LocalRuntime() : _runtime();

    public async Task SelfCheckAsync()
    {
        if (!BeginWork()) return;
        Diagnostics = Tr("maintenance.checkingOcrSolutionsCardsDependencies");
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
                (0, true) => (RuntimeCheck.Passed, Tr("maintenance.selfCheckPassedDependenciesResourcesCustom")),
                (0, false) => (RuntimeCheck.Incomplete, Tr("maintenance.incompleteSelfCheckProjectCheckVersion")),
                _ => (last.StartsWith(Tr("diagnostics.missingOcr"), StringComparison.Ordinal)
                    ? RuntimeCheck.MissingOcr : RuntimeCheck.Failed, Tr("maintenance.selfCheckFailedExitCode", exit, last))
            };
        }
        catch (OperationCanceledException) { _check = RuntimeCheck.Interrupted; Diagnostics = Tr("maintenance.selfCheckCancelledTimedOut"); }
        catch (Exception e) { Diagnostics = Tr("maintenance.selfCheckIncomplete", e.Message); }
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
            if (stream is null) { Diagnostics = Tr("maintenance.exportCancelled"); return; }
            await using (stream)
            {
                if (stream.CanSeek) stream.SetLength(0);
                await using var writer = new StreamWriter(stream, leaveOpen: true);
                await writer.WriteAsync(text);
            }
            Diagnostics = Tr("maintenance.shareableReportSaved");
        }
        catch (OperationCanceledException) { Diagnostics = Tr("maintenance.exportCancelled"); }
        catch (Exception) { Diagnostics = Tr("maintenance.reportExportFailedCheckFolderWrite"); }
        finally { Working = false; }
    }

    private void OpenDirectory(string path)
    {
        ResetPrompt();
        Diagnostics = "";
        try { Open(Directory.CreateDirectory(path).FullName, text => Diagnostics = text); }
        catch (Exception e) { Diagnostics = Tr("maintenance.cannotOpenFolder", e.Message); }
    }

    private static void Open(string target, Action<string> error)
    {
        try { using var process = Process.Start(new ProcessStartInfo(target) { UseShellExecute = true }); }
        catch (Exception e) { error(Tr("maintenance.cannotOpen", e.Message)); }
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
