using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class DailyViewModel
{
    private readonly Action<int>? _switchPlatform;
    private readonly Action? _saveStartup;
    private bool _autoStart;

    public RelayCommand ConfigureStartup { get; }
    public RelayCommand ConfigureClose { get; }
    public RelayCommand SaveStartup { get; }
    public DailyItem? Editing { get; private set; }
    public bool StartupExpanded { get; private set; }
    public bool CloseExpanded { get; private set; }

    internal void Configure(DailyItem? item, bool startup = false, bool close = false)
    {
        var old = Editing;
        Editing = item;
        StartupExpanded = startup;
        CloseExpanded = close;
        old?.ExpansionChanged();
        item?.ExpansionChanged();
        OnPropertyChanged(nameof(StartupExpanded));
        OnPropertyChanged(nameof(CloseExpanded));
    }

    public WindowsStartupViewModel Startup { get; }
    private int _recoveryAttempts = 2;
    private bool _returnHome = true;
    public int[] RecoveryLimits { get; } = [0, 1, 2, 3, 4, 5];
    public int RecoveryAttempts
    {
        get => _recoveryAttempts;
        set { if (RecoveryLimits.Contains(value) && SetProperty(ref _recoveryAttempts, value)) SelectionChanged(); }
    }
    public bool ReturnHome
    {
        get => _returnHome;
        set { if (SetProperty(ref _returnHome, value)) SelectionChanged(); }
    }

    // These options are Android-only. In particular, never re-use the HD
    // shortcut's path, instance number or permission to switch applications.
    private bool _preferEmulator = true, _closeEmulator;
    private string _emulatorCli = "";
    private int? _emulatorIndex, _emulatorTimeout = 120;
    public bool StartEmulator
    {
        get => Android && AutoStart && _preferEmulator;
        set
        {
            if (!Android || value == StartEmulator) return;
            _preferEmulator = value;
            if (value) AutoStart = true;
            else CloseEmulator = false;
            LaunchChanged();
            SelectionChanged();
        }
    }
    public string EmulatorCli
    {
        get => _emulatorCli;
        set { if (SetProperty(ref _emulatorCli, value ?? "")) SelectionChanged(); }
    }
    public int? EmulatorIndex
    {
        get => _emulatorIndex;
        set { if (SetProperty(ref _emulatorIndex, value)) SelectionChanged(); }
    }
    public int? EmulatorTimeout
    {
        get => _emulatorTimeout;
        set { if (SetProperty(ref _emulatorTimeout, value)) SelectionChanged(); }
    }
    public bool CloseEmulator
    {
        get => _closeEmulator;
        set { if (SetProperty(ref _closeEmulator, value && StartEmulator && CloseGame)) EndOptionsChanged(); }
    }
    private AndroidEmulator EmulatorOptions => new(EmulatorCli.Trim(), EmulatorIndex ?? -1,
        EmulatorTimeout ?? 0, CloseEmulator, string.IsNullOrWhiteSpace(EmulatorCli) && EmulatorIndex is null);
    public bool InvalidEmulator => StartEmulator && !EmulatorOptions.Valid();

    private void LoadEmulator(AndroidEmulator? emulator, bool enabled)
    {
        _preferEmulator = enabled;
        if (emulator is not null)
        {
            EmulatorCli = emulator.Cli;
            EmulatorIndex = emulator.Index >= 0 ? emulator.Index : null;
            EmulatorTimeout = emulator.TimeoutSeconds is >= 10 and <= 300 ? emulator.TimeoutSeconds : null;
        }
        CloseEmulator = enabled && emulator?.Close == true;
        LaunchChanged();
    }
    private bool _specifyResolution, _closeGame, _exitAssistant;
    private bool _restoreResolution = true;
    private string _resolution;
    public string[] Resolutions => DailyQueue.SizesFor(!Android);
    public bool SpecifyResolution
    {
        get => _specifyResolution;
        set { if (SetProperty(ref _specifyResolution, value)) EndOptionsChanged(); }
    }
    public string Resolution
    {
        get => _resolution;
        set { if (Resolutions.Contains(value) && SetProperty(ref _resolution, value)) EndOptionsChanged(); }
    }
    public bool UseResolution => AutoStart && SpecifyResolution;
    public string ResolutionHint =>
        Tr("dailySettings.keepOtherSizesSwitchSelectedResolution", string.Join("、", Resolutions).Replace('x', '×')) +
        (Android ? Tr("dailySettings.onlyEmulatorDisplayRunningGameAdjusted") : Tr("dailySettings.onlyGameWindowResizedDesktopResolution"));
    public bool CloseGame
    {
        get => _closeGame;
        set
        {
            if (!SetProperty(ref _closeGame, value)) return;
            if (!value)
            {
                ExitAssistant = false;
                CloseEmulator = false;
                OnlyNew = false;
            }
            EndOptionsChanged();
        }
    }

    // Keep the old WindowsClose permission narrow on upgrade. The new switch
    // can also close an existing client, but only when explicitly selected.
    public bool OnlyNew
    {
        get => !Android && Startup.WindowsClose;
        set
        {
            if (Android || value == Startup.WindowsClose || _changing) return;
            Startup.WindowsClose = value;
            EndOptionsChanged();
            SaveLaunchSettings();
        }
    }
    public bool ShowOnlyNew => !Android && (Startup.CanLaunchGame || OnlyNew);
    public bool RestoreResolution
    {
        get => _restoreResolution;
        set { if (SetProperty(ref _restoreResolution, value)) EndOptionsChanged(); }
    }
    public bool ExitAssistant
    {
        get => _exitAssistant;
        set { if (SetProperty(ref _exitAssistant, value)) EndOptionsChanged(); }
    }
    public string CloseSummary => (!CloseGame ? Tr("dailySettings.keepGameOpen") :
        OnlyNew ? Tr("dailySettings.onlyCloseGamesLaunchedByRun") : Tr("dailySettings.closeGameOnSuccess")) +
        (UseResolution && RestoreResolution ? Tr("dailySettings.restoreResolution") : "") +
        (CloseEmulator ? Tr("dailySettings.closeNewlyStartedEmulator") : "") +
        (ExitAssistant ? Tr("dailySettings.exitApp") : "");
    public string CloseHint => Android
        ? Tr("dailySettings.closeGameOnSelectedDeviceAfter")
        : Tr("dailySettings.requestNormalExitAfterAllTasks");

    private void EndOptionsChanged()
    {
        RefreshEndOptions();
        SelectionChanged();
    }
    private void RefreshEndOptions()
    {
        OnPropertyChanged(nameof(UseResolution));
        OnPropertyChanged(nameof(ShowOnlyNew));
        OnPropertyChanged(nameof(LaunchSummary));
        OnPropertyChanged(nameof(CloseSummary));
    }
    public IReadOnlyList<ClientChoice> LaunchModes => _switchPlatform is null
        ? [LaunchMode] : WindowsStartupViewModel.Clients;
    public ClientChoice LaunchMode
    {
        get => WindowsStartupViewModel.Clients[(int)Platform];
        set
        {
            // A hidden TabStrip briefly selects Android while binding its items.
            // Only the expanded picker may replace the client's saved daily queue.
            if (!StartupExpanded || !Idle || value is null || value == LaunchMode || !LaunchModes.Contains(value)) return;
            _switchPlatform?.Invoke(value.Id);
            SaveLaunchSettings();
        }
    }

    public bool AutoStart
    {
        get => Android ? _autoStart : Startup.Selected.Id != 0;
        set
        {
            if (value == AutoStart) return;
            if (Android)
            {
                _autoStart = value;
                if (!value) CloseEmulator = false;
                SelectionChanged();
            }
            else
            {
                Startup.SetDailyEnabled(value);
                SaveLaunchSettings();
            }
            LaunchChanged();
        }
    }

    private string LaunchTarget => !StartEmulator ? LaunchMode.Title :
        EmulatorIndex is null ? Tr("dailySettings.detectMumu") : Tr("dailySettings.mumuInstance", EmulatorIndex);
    public string LaunchSummary => !AutoStart ? Tr("dailySettings.openHomeScreenManually") :
        $"{LaunchTarget} · " +
        (UseResolution ? Tr("dailySettings.useUnsupported", Resolution) : Tr("dailySettings.continueWithCurrentAccount"));
    public string LaunchHint => StartEmulator ? Tr("dailySettings.trySelectedDeviceFirstConnectionFails")
        : !AutoStart ? Tr("dailySettings.connectOpenGameOnlyGoHome")
        : !Android && Startup.Selected.Id == 1 ? Tr("dailySettings.continueLoginFromTitleScreenOpen")
        : Android ? LaunchMode.Description : Startup.TitleHint;

    internal void LaunchChanged()
    {
        OnPropertyChanged(nameof(StartEmulator));
        OnPropertyChanged(nameof(LaunchMode));
        OnPropertyChanged(nameof(LaunchHint));
        OnPropertyChanged(nameof(AutoStart));
        RefreshEndOptions();
    }

    private void SaveLaunchSettings()
    {
        try { _saveStartup?.Invoke(); }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Hint = Tr("dailySettings.couldNotSaveStartupSettingsCheck");
        }
    }
}
