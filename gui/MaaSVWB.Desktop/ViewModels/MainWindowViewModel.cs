using System.Collections.ObjectModel;
using System.Linq;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class MainWindowViewModel : ViewModelBase, IDisposable
{
    private readonly AutomationService _automation = new();
    private readonly bool _windowsProfile;
    private RunnerPlatform _platform;
    private readonly WindowsStartupViewModel _hdStartup;
    private readonly WindowsStartupViewModel _steamStartup;
    private readonly WindowsStartupViewModel _epicStartup;
    private readonly Lazy<TrackerViewModel> _cnTracker;
    private readonly Lazy<TrackerViewModel> _steamTracker;
    private readonly Lazy<TrackerViewModel> _epicTracker;
    private GameWindow? _selectedWindow;
    private GameWindow? _missingWindow;
    private readonly string _catalogRoot;
    private string _projectRoot;
    private string _pythonPath;
    private string _configuredAdbPath;
    private string? _detectedAdbPath;
    private string _deviceSerial;
    private bool _saveDraw;
    private int _dungeonBattleCount;
    private string _logText = string.Empty;
    private string _taskLogNotice = string.Empty;
    private readonly Queue<(DateTimeOffset Time, string Text)> _logLines = new();
    private DateTimeOffset _platformSince;
    private bool _logRefreshPending;
    private string _statusText = Tr("mainWindow.ready");
    private bool _isBusy;
    private CancellationTokenSource? _adminRestart;
    public MainWindowViewModel(bool windowsProfile = false, bool launchOnOpen = false, bool elevated = false)
    {
        _windowsProfile = windowsProfile;
        IsElevated = elevated;
        var settings = SettingsStore.Load(windowsProfile, elevated);
        Language = SettingsStore.LoadLanguages();
        _platform = windowsProfile ? RunnerPlatform.Windows : settings.SelectedPlatform;
        _hdStartup = new WindowsStartupViewModel(settings);
        _steamStartup = new WindowsStartupViewModel(settings, RunnerPlatform.Steam);
        _epicStartup = new WindowsStartupViewModel(settings, RunnerPlatform.Epic);
        _projectRoot = settings.ProjectRoot;
        _pythonPath = settings.PythonPath;
        _catalogRoot = _projectRoot;
        _configuredAdbPath = settings.AdbPath ?? "";
        _deviceSerial = settings.DeviceSerial;
        _saveDraw = settings.SaveDraw;
        _dungeonBattleCount = Math.Clamp(settings.DungeonBattleCount, 1, 99);
        DungeonProfiles = DungeonProfile.Load(_catalogRoot);
        RefreshDevicesCommand = new AsyncCommand(RefreshDevicesAsync, () => !IsBusy);
        TestConnectionCommand = new AsyncCommand(TestConnectionAsync, () => !IsBusy);
        RestartWindowsAdminCommand = new AsyncCommand(() => RestartWindowsAdminAsync(WindowsHdAdmin.RequestRestartAsync));
        LaunchWindowsCommand = new AsyncCommand(() => LaunchWindowsAsync(Startup.ForTitle()));
        DungeonRunCommand = new AsyncCommand(RunDungeonAsync, () => !IsBusy && HasDungeonProfiles);
        StopCommand = new RelayCommand(Stop, () => IsBusy);
        Daily = CreateDailyView();
        Activity = new ActivityViewModel(Daily, _catalogRoot);
        Activity.PropertyChanged += (_, args) =>
        {
            if (args.PropertyName == nameof(Activity.Exporting)) OnPropertyChanged(nameof(CanExportTaskLog));
        };
        Preferences = settings.Preferences;
        Layout = settings.Layout;
        _initialSerial = DeviceSerial;
        _initialPlatform = PlatformIndex;
        if (StandardProfile)
        {
            try
            {
                var registration = DesktopStartup.Registration();
                _oldLoginPath = registration == LoginState.Moved;
                _loginStartup = registration is LoginState.Current or LoginState.Moved;
                if (_oldLoginPath) LoginHint = Tr("mainWindow.signStartupPointsOldFolderSave");
                if (registration == LoginState.Occupied) LoginHint = Tr("mainWindow.anotherAppUsesStartupNameCannot");
            }
            catch (Exception e) { LoginHint = Tr("mainWindow.cannotReadSignStartupSettings", e.Message); }
        }
        ResetLayout = new RelayCommand(() => ResetLayoutRequested?.Invoke());
        TestNotification = new RelayCommand(() => SendNotification(Tr("mainWindow.testNotificationMaasvwbReady")));
        Maintenance = new(settings.Maintenance, _catalogRoot, () => Runtime, () => IsBusy || Activity.Exporting, IsElevated, Activity)
        {
            WindowsProfile = windowsProfile
        };
        Activity.LogLimit = Maintenance.LogLimit;
        Maintenance.PropertyChanged += (_, args) =>
        {
            if (args.PropertyName == nameof(Maintenance.LogLimit)) Activity.LogLimit = Maintenance.LogLimit;
        };
        foreach (var startup in new[] { _hdStartup, _steamStartup, _epicStartup })
            startup.PropertyChanged += (_, change) =>
            {
                if (WindowsHd && Startup == startup &&
                    change.PropertyName is nameof(Startup.Selected) or nameof(Startup.UseMuMu))
                    Daily.LaunchChanged();
            };
        SaveSettingsCommand = new RelayCommand(ApplySettings);
        ClearLogCommand = new RelayCommand(() =>
        {
            _logLines.Clear();
            LogText = string.Empty;
            TaskLogNotice = string.Empty;
        });
        Lazy<TrackerViewModel> CreateTracker(RunnerPlatform profile, string deckCode) =>
            new(() => new TrackerViewModel(_catalogRoot, deckCode, TrackerStore.ForProfile(profile),
                RunTrackerAsync, Stop, _automation.SendTrackerEdit));
        _cnTracker = CreateTracker(windowsProfile ? RunnerPlatform.Windows : RunnerPlatform.Android, settings.TrackerDeckCode);
        _steamTracker = CreateTracker(RunnerPlatform.Steam, settings.SteamTrackerDeckCode);
        _epicTracker = CreateTracker(RunnerPlatform.Epic, settings.EpicTrackerDeckCode);

        Puzzle = new TaskTabViewModel(
            this,
            new TaskDefinition(
                Tr("desktopOptions.puzzles"),
                Tr("mainWindow.locateStageListFollowItsRecorded"),
                Tr("mainWindow.openPuzzleListGameLandscapeWithout"),
                "puzzle",
                Tr("mainWindow.chooseCategory"),
                Tr("mainWindow.choosePuzzle"),
                Tr("mainWindow.puzzles"),
                [
                    new TaskRunMode("all_incomplete", Tr("mainWindow.solveAllUnfinishedPuzzles")),
                    new TaskRunMode("multiple", Tr("mainWindow.multiPuzzles")),
                    new TaskRunMode("specific", Tr("mainWindow.selectPuzzle")),
                ]),
            SolutionCatalog.Load(_catalogRoot, "puzzle"))
        {
            PuzzleRetries = settings.PuzzleRetries,
            SkipFailedPuzzles = settings.SkipFailedPuzzles
        };
        Tutorial = new TaskTabViewModel(
            this,
            new TaskDefinition(
                Tr("desktopOptions.battleTutorials"),
                Tr("mainWindow.followTutorialDialogueInstructionsAvailableActions"),
                Tr("mainWindow.openBattleTutorialListLandscapeWithout"),
                "tutorial",
                Tr("mainWindow.seriesGroup"),
                Tr("mainWindow.chooseTutorial"),
                Tr("diagnosticReport.tutorial"),
                [
                    new TaskRunMode("all_incomplete", Tr("mainWindow.playAllRecordedTutorialsOrder")),
                    new TaskRunMode("multiple", Tr("mainWindow.multiTutorials")),
                    new TaskRunMode("specific", Tr("mainWindow.selectTutorial")),
                ]),
            SolutionCatalog.Load(_catalogRoot, "tutorial"));

        AppendLog(Tr("mainWindow.maasvwbStartedProjectFolder", ProjectRoot));
        // The Runner checks this exact target under its device lock, even if ADB is initially offline.
        var startMuMu = StandardProfile && Preferences.RunDailyOnLaunch && Daily.RestoredList &&
            Daily.HasSelection && Daily.StartEmulator && !Daily.InvalidEmulator && AndroidEmulator.ValidSerial(DeviceSerial);
        _discovery = launchOnOpen || startMuMu ? Task.CompletedTask : RefreshDevicesAsync();
    }

    public TaskTabViewModel Puzzle { get; }
    public TaskTabViewModel Tutorial { get; }
    public TaskTabViewModel SelectedSolutionTask => TutorialSelected ? Tutorial : Puzzle;

    private bool _tutorialSelected;
    public bool TutorialSelected
    {
        get => _tutorialSelected;
        set
        {
            if (SetProperty(ref _tutorialSelected, value))
                OnPropertyChanged(nameof(SelectedSolutionTask));
        }
    }

    public DailyViewModel Daily { get; private set; }
    public ActivityViewModel Activity { get; }
    public event Action? ExitRequested;

    internal bool CanRestartForUpdate => !IsBusy && !Activity.Exporting && Daily.Schedule?.Idle != false &&
        !new[] { _cnTracker, _steamTracker, _epicTracker }.Any(t => t.IsValueCreated && t.Value.UpdatingResources);

    private (string Root, string Runner) Runtime => ProjectLocator.ActiveRuntime(_catalogRoot, ProjectRoot, PythonPath);

    private DailyViewModel CreateDailyView() =>
        new(_catalogRoot, RunDailyAsync, StopCommand, platform: _platform, target: () =>
        {
            var runtime = Runtime;
            return new ScheduleTarget(runtime.Root, runtime.Runner, ResolveAdbPath(), DeviceSerial);
        }, startup: Startup, switchPlatform: _windowsProfile ? null : SwitchDailyPlatform,
            saveStartup: SaveDailyStartup, gameLocale: () => Language.Game(_platform));

    private void SwitchDailyPlatform(int index)
    {
        PlatformIndex = index;
        if (PlatformIndex != index) return;
        Daily.Configure(null, startup: true);
        Daily.AutoStart = true;
    }

    private void SaveClients(FrontendSettings settings)
    {
        settings.WindowsHd = NetEaseHd;
        settings.Steam = _platform == RunnerPlatform.Steam;
        settings.Epic = _platform == RunnerPlatform.Epic;
        _hdStartup.SaveTo(settings);
        _steamStartup.SaveTo(settings);
        _epicStartup.SaveTo(settings);
    }

    private void SaveDailyStartup()
    {
        var settings = SettingsStore.ReadStored(_windowsProfile);
        SaveClients(settings);
        SettingsStore.Save(settings, _windowsProfile);
        StatusText = Tr("mainWindow.startupSettingsSaved");
    }

    public ObservableCollection<string> Devices { get; } = [];

    public IReadOnlyList<ClientChoice> Platforms => WindowsStartupViewModel.Clients;
    public ObservableCollection<GameWindow> Windows { get; } = [];
    public bool WindowsHd => _platform != RunnerPlatform.Android;
    public bool NetEaseHd => _platform == RunnerPlatform.Windows;
    public bool International => _platform.IsInternational();
    private string ClientName => Platforms[PlatformIndex].Title;
    public WindowsStartupViewModel Startup => _platform switch
    {
        RunnerPlatform.Steam => _steamStartup,
        RunnerPlatform.Epic => _epicStartup,
        _ => _hdStartup
    };
    public Languages Language { get; }
    public string[] GameNames => [.. I18n.Packs.Games.Values];
    public int GameIndex
    {
        get => Array.IndexOf(I18n.Packs.Games.Keys.ToArray(), Language.Game(_platform));
        set
        {
            if ((uint)value < GameNames.Length && !IsBusy)
                Language.GameLocales[_platform.CliValue()] = I18n.Packs.Games.Keys.ElementAt(value);
        }
    }
    public bool CanChangePlatform => !_windowsProfile && !IsBusy;
    public bool IsElevated { get; }
    public string WindowTitle => WindowsHdAdmin.Title(_windowsProfile, IsElevated, WindowsHd ? ClientName : null);
    public string RefreshLabel => WindowsHd ? Tr("mainWindow.refreshWindows") : Tr("mainWindow.refreshDevices");
    public string SettingsHint => _windowsProfile
        ? Tr("mainWindow.windowUsesSettingsWindowsJsonKeeps")
        : Tr("mainWindow.settingsSavedUnderAppdataRoamingMaasvwb");
    public int PlatformIndex
    {
        get => (int)_platform;
        set
        {
            var old = CurrentTracker;
            if (!CanChangePlatform || value < 0 || value >= Platforms.Count
                || !SetProperty(ref _platform, (RunnerPlatform)value)) return;
            SelectedWindow = null;
            _missingWindow = null;
            Windows.Clear();
            ResetConnection();
            var next = CurrentTracker;
            if (old != next)
            {
                if (old.IsValueCreated) old.Value.SavePreferences();
                if (!next.IsValueCreated) _ = next.Value.StartResourcesAsync();
                OnPropertyChanged(nameof(Tracker));
            }
            Daily = CreateDailyView();
            Activity.ChangePlatform(Daily);
            _platformSince = DateTimeOffset.Now;
            TaskLogNotice = "";
            OnPropertyChanged(nameof(Daily));
            OnPropertyChanged(nameof(WindowsHd));
            OnPropertyChanged(nameof(International));
            OnPropertyChanged(nameof(NetEaseHd));
            OnPropertyChanged(nameof(GameIndex));
            OnPropertyChanged(nameof(Startup));
            OnPropertyChanged(nameof(WindowTitle));
            OnPropertyChanged(nameof(RefreshLabel));
            _ = RefreshDevicesAsync();
        }
    }

    public GameWindow? SelectedWindow
    {
        get => _selectedWindow;
        set
        {
            if (value is not null) _missingWindow = null;
            if (SetProperty(ref _selectedWindow, value) && WindowsHd) ResetConnection();
        }
    }

    private string _connectionStatus = Tr("mainWindow.disconnected");
    private bool _connectionVerified;
    public string ConnectionStatus
    {
        get => _connectionStatus;
        private set => SetProperty(ref _connectionStatus, value);
    }
    public bool ConnectionVerified
    {
        get => _connectionVerified;
        private set => SetProperty(ref _connectionVerified, value);
    }

    // Discovery alone does not establish that we can capture the selected game.
    private void ResetConnection(string? status = null)
    {
        ConnectionVerified = false;
        ConnectionStatus = status ?? ((WindowsHd ? SelectedWindow is not null : SelectedDevice is not null)
            ? Tr("mainWindow.selectedUntested") : Tr("mainWindow.disconnected"));
    }

    private Lazy<TrackerViewModel> CurrentTracker => _platform switch
    {
        RunnerPlatform.Steam => _steamTracker,
        RunnerPlatform.Epic => _epicTracker,
        _ => _cnTracker
    };
    public TrackerViewModel Tracker => CurrentTracker.Value;

    public string ProjectRoot
    {
        get => _projectRoot;
        set => SetProperty(ref _projectRoot, value);
    }

    public string PythonPath
    {
        get => _pythonPath;
        set => SetProperty(ref _pythonPath, value);
    }

    public string AdbPath
    {
        get => _detectedAdbPath ?? _configuredAdbPath;
        set
        {
            if (value == AdbPath) return;
            _detectedAdbPath = null;
            _configuredAdbPath = value ?? "";
            OnPropertyChanged();
            if (!WindowsHd) ResetConnection();
        }
    }

    internal Func<string> LocateAdb { get; init; } = ProjectLocator.FindAdb;

    // Refresh can discover a player started after the desktop. A cold daily launch
    // and a new schedule also need the resolved path when discovery was skipped.
    private string ResolveAdbPath(bool refresh = false)
    {
        if (MuMuAdbLocator.IsAutomatic(_configuredAdbPath) && (refresh || !File.Exists(_detectedAdbPath)))
            SetProperty(ref _detectedAdbPath, LocateAdb(), nameof(AdbPath));
        return AdbPath;
    }

    public string DeviceSerial
    {
        get => _deviceSerial;
        set
        {
            if (SetProperty(ref _deviceSerial, value ?? string.Empty))
            {
                OnPropertyChanged(nameof(SelectedDevice));
                if (!WindowsHd) ResetConnection();
            }
        }
    }

    // Clearing the ComboBox during a refresh must not erase the saved target.
    public string? SelectedDevice
    {
        get => Devices.FirstOrDefault(device => device == DeviceSerial);
        set
        {
            if (!IsBusy && value is not null) DeviceSerial = value;
        }
    }

    public bool SaveDraw
    {
        get => _saveDraw;
        set => SetProperty(ref _saveDraw, value);
    }

    public int DungeonBattleCount
    {
        get => _dungeonBattleCount;
        set
        {
            var normalized = Math.Clamp(value, 1, 99);
            if (SetProperty(ref _dungeonBattleCount, normalized))
            {
                OnPropertyChanged(nameof(DungeonBattleCountText));
            }
        }
    }

    public string DungeonBattleCountText =>
        Tr("mainWindow.targetWinsLossesDoNotCount", DungeonBattleCount);

    public IReadOnlyList<DungeonProfile> DungeonProfiles { get; }
    public bool HasDungeonProfiles => DungeonProfile.SupportsAutomaticSelection(DungeonProfiles);
    internal AutomationRequest.Execute DungeonRequest =>
        new("dungeon", BattleCount: DungeonBattleCount, PreferredDeck: Daily.PreferredDeck);

    public string LogText
    {
        get => _logText;
        private set
        {
            var couldExport = CanExportTaskLog;
            if (SetProperty(ref _logText, value) && couldExport != CanExportTaskLog)
                OnPropertyChanged(nameof(CanExportTaskLog));
        }
    }

    public string TaskLogNotice
    {
        get => _taskLogNotice;
        internal set => SetProperty(ref _taskLogNotice, value);
    }

    public bool CanExportTaskLog => !Activity.Exporting && !string.IsNullOrWhiteSpace(LogText);

    internal DiagnosticExport? CaptureTaskLog()
    {
        if (!CanExportTaskLog) return null;
        if (_logRefreshPending) RefreshLogText();
        // The task pane retains raw text across client changes. Only collect pictures
        // for the current client, starting at its first retained log line.
        var first = _logLines.FirstOrDefault(line => line.Time >= _platformSince);
        var finished = IsBusy ? DateTimeOffset.Now : _logLines.Last().Time;
        if (first.Text is null) return new(null, _platform, _logLines.Peek().Time, finished, LogText);
        var probe = _logLines.LastOrDefault(line => line.Time >= _platformSince
            && line.Text.StartsWith(Tr("log.screenshotSaved"), StringComparison.Ordinal));
        return new(_catalogRoot, _platform, first.Time, finished, LogText, probe.Text is null ? null : probe.Time);
    }

    public string StatusText
    {
        get => _statusText;
        private set => SetProperty(ref _statusText, value);
    }

    public bool IsBusy
    {
        get => _isBusy;
        private set
        {
            if (SetProperty(ref _isBusy, value))
            {
                Daily.Idle = !value;
                OnPropertyChanged(nameof(CanChangePlatform));
                RefreshDevicesCommand.RaiseCanExecuteChanged();
                TestConnectionCommand.RaiseCanExecuteChanged();
                DungeonRunCommand.RaiseCanExecuteChanged();
                Tracker.IsBusy = value;
                StopCommand.RaiseCanExecuteChanged();
            }
        }
    }

    public AsyncCommand RefreshDevicesCommand { get; }

    public AsyncCommand TestConnectionCommand { get; }
    public AsyncCommand RestartWindowsAdminCommand { get; }
    public AsyncCommand LaunchWindowsCommand { get; }

    public AsyncCommand DungeonRunCommand { get; }

    public RelayCommand StopCommand { get; }

    public RelayCommand SaveSettingsCommand { get; }

    public RelayCommand ClearLogCommand { get; }

    public Task RunTaskAsync(string category, string solutionId, string displayName)
    {
        SaveSettings();
        return RunAutomationAsync(new AutomationRequest.Execute(category, SolutionId: solutionId,
            PuzzleRetries: category == "puzzle" ? Puzzle.PuzzleRetries : 0), displayName);
    }

    public async Task RunBatchAsync(
        IEnumerable<SolutionItem> solutions,
        string batchNoun,
        bool puzzleListOrder = false)
    {
        var configured = solutions.Where(solution => solution.HasScript).ToArray();
        if (configured.Length == 0)
        {
            StatusText = Tr("mainWindow.noConfigured", batchNoun);
            AppendLog(Tr("mainWindow.noConfigurationAvailableCheck", batchNoun));
            return;
        }

        if (configured.Any(item => item.Category != configured[0].Category))
        {
            StatusText = Tr("mainWindow.chooseSolutionsSameType");
            return;
        }
        SaveSettings();
        var puzzle = configured[0].Category == "puzzle";
        AppendLog(puzzle
            ? Tr("mainWindow.scanPuzzlesInOrder", configured.Length)
            : Tr("mainWindow.runStagesUsingOneConnection", configured.Length, batchNoun));
        await RunAutomationAsync(new AutomationRequest.Execute(configured[0].Category,
            Batch: configured.Select(item => item.Id).ToArray(), PuzzleListOrder: puzzleListOrder,
            PuzzleRetries: puzzle ? Puzzle.PuzzleRetries : 0, SkipFailedPuzzles: puzzle && Puzzle.SkipFailedPuzzles),
            Tr("mainWindow.batch", batchNoun));
    }

    private async Task RefreshWindowsAsync(CancellationToken cancellationToken = default)
    {
        var found = await _automation.FindWindowsAsync(Runtime, AppendLog, cancellationToken, _platform);
        UpdateGameWindows(found);
    }

    private void UpdateGameWindows(IReadOnlyList<GameWindow> found)
    {
        // A lone client can reopen with a new PID. If a selection disappears among
        // several clients, subsequent refreshes must not switch to the survivor.
        var preferred = _missingWindow ?? (found.Count == 1 && Windows.Count <= 1 ? null : SelectedWindow);
        foreach (var removed in Windows.Except(found).ToArray()) Windows.Remove(removed);
        foreach (var added in found.Except(Windows).ToArray()) Windows.Add(added);
        SelectedWindow = GameWindow.Select(Windows, preferred);
        _missingWindow = Windows.Count > 0 && SelectedWindow is null ? preferred : null;
    }

    private async Task RefreshDailyWindowsAsync()
    {
        using var discovery = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        _discovering = discovery;
        _cancelStartup = false;
        try
        {
            await RefreshWindowsAsync(discovery.Token);
            discovery.Token.ThrowIfCancellationRequested();
        }
        finally { _discovering = null; }
    }

    private void ApplyDailyEvent(DailyEvent update)
    {
        if (!Daily.Apply(update)) return;
        if (!WindowsHd)
        {
            if (update is { Event: "window_state", State: "android_connected" })
            {
                if (!Devices.Contains(DeviceSerial)) Devices.Add(DeviceSerial);
                OnPropertyChanged(nameof(SelectedDevice));
                ConnectionVerified = true;
                ConnectionStatus = Tr("mainWindow.connected");
            }
            else if (update.Event == "game_closed") ResetConnection(Tr("mainWindow.gameClosed"));
            return;
        }
        if (update is { Event: "window_state", State: "connected", Hwnd: > 0, Pid: > 0 })
        {
            var connected = new GameWindow(update.Hwnd.Value, update.Pid.Value);
            if (!Windows.Contains(connected)) Windows.Add(connected);
            SelectedWindow = connected;
            ConnectionVerified = true;
            ConnectionStatus = Tr("mainWindow.connected");
        }
        else if (update.Event == "game_closed" || update is { Event: "window_state", State: "restarting" })
        {
            if (SelectedWindow is { } old)
                UpdateGameWindows(Windows.Where(window => window != old).ToArray());
            ResetConnection(Daily.GameClosed ? Tr("mainWindow.gameClosed") : Tr("mainWindow.reconnecting"));
        }
    }

    private async Task RefreshDevicesAsync()
    {
        if (IsBusy) return;
        using var discovery = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        _discovering = discovery;
        _operation = "refresh";
        IsBusy = true;
        ResetConnection(Tr("mainWindow.searching"));
        try
        {
            if (WindowsHd)
            {
                StatusText = Tr("mainWindow.looking", ClientName);
                await RefreshWindowsAsync(discovery.Token);
                ResetConnection(Windows.Count > 0 && SelectedWindow is null ? Tr("mainWindow.selectWindow") : null);
                StatusText = Windows.Count == 0 ? (Startup.CanLaunchGame ? Tr("mainWindow.waitingStart", ClientName) : Tr("mainWindow.notFound", ClientName))
                    : Tr("mainWindow.foundWindows", Windows.Count, ClientName);
                AppendLog(Windows.Count == 0
                    ? International ? Tr("mainWindow.storeNotFound", _platform)
                            : Tr("mainWindow.gameNotFoundConnectionTestWill")
                    : Tr("mainWindow.windows", ClientName, string.Join("，", Windows)));
                return;
            }
            StatusText = Tr("mainWindow.lookingEmulators");
            var devices = await AdbService.FindDevicesAsync(ResolveAdbPath(refresh: true), discovery.Token);
            var selected = AdbService.SelectDevice(devices, DeviceSerial);
            Devices.Clear();
            foreach (var device in devices)
            {
                Devices.Add(device);
            }
            if (selected is not null) DeviceSerial = selected;
            OnPropertyChanged(nameof(SelectedDevice));
            ResetConnection(selected is not null ? null :
                !string.IsNullOrWhiteSpace(DeviceSerial) ? Tr("mainWindow.deviceOffline") : devices.Count == 0 ? Tr("mainWindow.noDevices") : Tr("mainWindow.selectDevice"));
            StatusText = selected is not null ? Tr("mainWindow.selected", selected)
                : Daily.StartEmulator && AndroidEmulator.ValidSerial(DeviceSerial) ? Tr("mainWindow.deviceOfflineMumuWillBeChecked", DeviceSerial)
                : !string.IsNullOrWhiteSpace(DeviceSerial) ? Tr("mainWindow.deviceOfflineReconnectChooseAnotherDevice", DeviceSerial)
                : devices.Count == 0 ? Tr("mainWindow.noDevices") : Tr("mainWindow.foundDevicesSelectOne", devices.Count);
            AppendLog(devices.Count == 0
                ? Tr("mainWindow.noAdbDevicesDeviceState")
                : Tr("mainWindow.foundDevices", string.Join(", ", devices)));
        }
        catch (OperationCanceledException)
        {
            StatusText = _cancelStartup ? Tr("mainWindow.deviceSearchStopped") : Tr("mainWindow.deviceSearchTimedOut");
            _cancelStartup = true;
            ResetConnection(StatusText);
            AppendLog(StatusText);
        }
        catch (Exception exception)
        {
            _cancelStartup = true;
            if (!WindowsHd)
            {
                Devices.Clear();
                OnPropertyChanged(nameof(SelectedDevice));
            }
            StatusText = !WindowsHd && exception is System.ComponentModel.Win32Exception { NativeErrorCode: 2 or 3 }
                ? Tr("mainWindow.adbMissing") : Tr("mainWindow.deviceSearchFailed");
            ResetConnection(StatusText);
            AppendLog(Tr("log.errorLine", exception.Message));
        }
        finally
        {
            _discovering = null;
            IsBusy = false;
        }
    }

    internal async Task RestartWindowsAdminAsync(Func<DesktopRestart, CancellationToken, Task<int>> request)
    {
        if (!NetEaseHd || IsBusy || IsElevated) return;
        if (Activity.Exporting)
        {
            StatusText = Tr("mainWindow.exportBusy");
            return;
        }
        using var restart = new CancellationTokenSource();
        _adminRestart = restart;
        _operation = "restart";
        StatusText = Tr("mainWindow.waitingAdmin");
        IsBusy = true;
        var exit = false;
        try
        {
            using var handoff = new DesktopRestart();
            var result = await request(handoff, restart.Token);
            restart.Token.ThrowIfCancellationRequested();
            if (result == 1223) StatusText = Tr("mainWindow.administratorLaunchCancelledCurrentWindowUnchanged");
            else if (result != 0) StatusText = Tr("mainWindow.adminFailed", result);
            else if (Activity.Exporting) StatusText = Tr("mainWindow.exportKept");
            else
            {
                handoff.Accept();
                exit = true;
            }
        }
        catch (OperationCanceledException) when (restart.IsCancellationRequested)
        {
            StatusText = Tr("mainWindow.administratorLaunchCancelledCurrentWindowUnchanged");
        }
        catch (Exception e)
        {
            StatusText = Tr("mainWindow.administratorLaunchFailed", e.Message);
        }
        finally
        {
            _adminRestart = null;
            IsBusy = false;
        }
        if (exit) ExitRequested?.Invoke();
        else AppendLog(StatusText);
    }

    public async Task LaunchWindowsAsync(WindowsStartup startup)
    {
        if (!WindowsHd || IsBusy) return;
        _operation = "launch";
        IsBusy = true;
        Activity.LastRequest = ("launch", "failed");
        Activity.LastHdr = HdrCheck.Unknown;
        try
        {
            StatusText = Tr("mainWindow.startingCheckingTitleScreen", ClientName);
            ForegroundTask = new AutomationRequest.Launch().UsesForeground(new(Platform: _platform, Startup: startup));
            var (code, scene) = await _automation.LaunchAsync(Runtime, _platform, startup, IsElevated,
                AppendLog, state => Activity.LastHdr = state, Language.Game(_platform));
            var stopped = _automation.WasStopped;
            if (!ShowHdrWarning(stopped))
            {
                Activity.LastRequest = ("launch", stopped || code == 130 ? "cancelled"
                    : code != 0 ? "failed" : scene is null ? "unknown" : "succeeded");
                StatusText = stopped || code == 130 ? Tr("mainWindow.launchStopped") : scene ?? Tr("mainWindow.gameReadinessUnconfirmedCheckLog");
            }
            else Activity.LastRequest = ("launch", "blocked");
            AppendLog(StatusText);
            if (!stopped) await RefreshWindowsAsync();
        }
        catch (Exception e)
        {
            StatusText = Tr("mainWindow.startupCheckFailed", ClientName, e.Message);
            AppendLog(StatusText);
        }
        finally
        {
            ForegroundTask = false;
            IsBusy = false;
        }
    }

    private bool ShowHdrWarning(bool stopped)
    {
        if (stopped || Activity.LastHdr != HdrCheck.Enabled) return false;
        ResetConnection(Tr("mainWindow.autoHdrOn"));
        StatusText = Tr("mainWindow.turnOffAutoHdrGameRestart");
        return true;
    }

    private async Task TestConnectionAsync()
    {
        SaveSettings();
        await RunAutomationAsync(new AutomationRequest.Probe(), Tr("mainWindow.connectionCaptureTest"));
    }

    private async Task RunAutomationAsync(AutomationRequest request, string displayName)
    {
        if (IsBusy) return;
        var execute = request.IsExecution;
        var category = (request as AutomationRequest.Execute)?.Category;
        Activity.LastRequest = (category ?? "probe", "blocked");
        Activity.LastHdr = HdrCheck.Unknown;
        var exitAfterClose = request is AutomationRequest.Execute { Category: "daily", DailyQueue.CloseGame: true }
            && Daily.ExitAssistant;
        var windowsDaily = WindowsHd && category == "daily";
        var startup = windowsDaily ? Startup.ForDaily(request is AutomationRequest.Execute { DailyQueue.CloseGame: true }) : null;
        if (!WindowsHd && execute && string.IsNullOrWhiteSpace(DeviceSerial))
        {
            StatusText = Tr("automationRequest.selectAndroidDeviceFirst");
            AppendLog(StatusText);
            if (category == "daily") Daily.End(-1, false);
            NotifyTask(category, false);
            return;
        }
        if (WindowsHd && !windowsDaily && SelectedWindow is null && (execute || International || Windows.Count != 0))
        {
            StatusText = Windows.Count == 0 ? Tr("mainWindow.refreshWindowsFirst") : Tr("mainWindow.selectGameWindow");
            AppendLog(StatusText);
            if (execute) NotifyTask(category, false);
            return;
        }

        var tracking = execute && category is "tracker" or "dungeon";
        void OnTrackerUpdated(object? sender, TrackerSnapshot snapshot) =>
            Dispatcher.UIThread.Invoke(() => Tracker.Apply(snapshot));
        if (tracking)
        {
            Tracker.Begin(category == "tracker");
            _automation.TrackerUpdated += OnTrackerUpdated;
        }
        _operation = category ?? "probe";
        IsBusy = true;
        if (!execute) ResetConnection(Tr("mainWindow.testing"));
        else if (!WindowsHd && category == "daily") ResetConnection(Tr("mainWindow.connecting"));
        StatusText = execute ? Tr("mainWindow.running", displayName) : Tr("mainWindow.testingConnection");
        AppendLog(string.Empty);
        AppendLog($"[{DateTime.Now:HH:mm:ss}] {(execute ? Tr("activity.startingTask") : Tr("diagnosticReport.connectionTest"))}：{displayName}");
        try
        {
            ForegroundTask = request.UsesForeground(new(Platform: _platform, Startup: startup));
            if (windowsDaily)
            {
                ResetConnection(Tr("mainWindow.refreshingWindows"));
                AppendLog(Tr("mainWindow.refreshingGameWindows"));
                await RefreshDailyWindowsAsync();
                if (SelectedWindow is null && Windows.Count != 0)
                    throw new InvalidOperationException(Tr("mainWindow.selectGameWindowConnectionSettings"));
                if (SelectedWindow is null && startup is null or { Route: "running" })
                    throw new InvalidOperationException(Tr("mainWindow.noGameWindowFoundOpenGame"));
                ResetConnection(SelectedWindow is null ? Tr("mainWindow.startingGame") : Tr("mainWindow.connecting"));
                AppendLog(SelectedWindow is null ? Tr("mainWindow.noGameWindowFoundUsingDaily")
                    : Tr("mainWindow.connectingGameWindow", SelectedWindow));
            }
            string? probe = null;
            var batch = request is AutomationRequest.Execute { Batch: not null } ? new DailyProgress() : null;
            var target = WindowsHd ? new RunnerTarget(Platform: _platform, Window: SelectedWindow, Startup: startup)
                                   : new RunnerTarget(ResolveAdbPath(), DeviceSerial);
            var exitCode = await _automation.RunAsync(Runtime, target with { GameLocale = Language.Game(_platform) }, request, AppendLog, SaveDraw,
                onDaily: update => Dispatcher.UIThread.Invoke(() => ApplyDailyEvent(update)),
                onBatch: batch is null ? null : update => batch.Accept(update),
                onProbe: summary => probe = summary, trackerPack: Tracker.ActivePack,
                onHdr: state => Activity.LastHdr = state, onEventLine: AppendLog);
            if (category == "daily")
            {
                var stopped = _automation.WasStopped;
                if (!Daily.GameClosed && (!ConnectionVerified || stopped || exitCode == 130))
                    ResetConnection(stopped || exitCode == 130 ? Tr("mainWindow.connectionStopped") : Tr("mainWindow.connectionUnconfirmed"));
                StatusText = Daily.End(exitCode, stopped);
                ShowHdrWarning(stopped);
                Activity.LastRequest = null; // Daily.End records the verified outcome in history.
                AppendLog(StatusText);
                if (!stopped && exitCode != 130)
                    NotifyTask(category, Daily.History.FirstOrDefault()?.State == "succeeded");
                if (exitAfterClose && Daily.CanExitAfterRun(exitCode, stopped))
                {
                    // Complete the result/history writes and unwind the busy state before desktop shutdown.
                    Dispatcher.UIThread.Post(() =>
                    {
                        if (Activity.Exporting) AppendLog(Tr("mainWindow.exportProgressAppWillStayOpen"));
                        else if (!IsBusy) ExitRequested?.Invoke();
                    });
                }
                else if (windowsDaily && !stopped && exitCode != 130)
                {
                    // A client can exit outside the Runner, including in connect-only mode.
                    // Cancelling this last check must not change the completed daily result.
                    var result = StatusText;
                    try { await RefreshDailyWindowsAsync(); }
                    catch (Exception error)
                    {
                        if (!Daily.GameClosed) ResetConnection(Tr("mainWindow.connectionUnconfirmed"));
                        AppendLog(error is OperationCanceledException
                            ? _cancelStartup ? Tr("mainWindow.windowRefreshStopped") : Tr("mainWindow.windowRefreshTimedOut")
                            : Tr("mainWindow.windowRefreshFailed", error.Message));
                    }
                    finally { StatusText = result; }
                }
                return;
            }
            if (ShowHdrWarning(_automation.WasStopped))
            {
                Activity.LastRequest = (category ?? "probe", "blocked");
                if (execute) NotifyTask(category, false);
                return;
            }
            Activity.LastRequest = (category ?? "probe", _automation.WasStopped || exitCode == 130
                ? "cancelled" : exitCode == 0 ? "succeeded" : "failed");
            if (_automation.WasStopped || exitCode == 130)
            {
                if (!execute) ResetConnection(Tr("mainWindow.testStopped"));
                StatusText = Tr("diagnosticReport.taskStopped");
                AppendLog(Tr("mainWindow.taskStopped"));
                return;
            }
            if (!execute)
            {
                if (exitCode == 3 && !string.IsNullOrWhiteSpace(probe))
                {
                    // The Runner already logged the reason. Keep the action visible in both status areas.
                    Activity.LastRequest = ("probe", "blocked");
                    ResetConnection(probe);
                    StatusText = probe;
                    return;
                }
                ConnectionVerified = exitCode == 0;
                ConnectionStatus = !ConnectionVerified ? Tr("mainWindow.connectionFailed") :
                    WindowsHd && SelectedWindow is null ? Tr("mainWindow.launcherTestPassed") : Tr("mainWindow.connectionTestPassed");
                StatusText = ConnectionVerified ? probe ?? ConnectionStatus : Tr("mainWindow.connectionFailedExitCode", exitCode);
                AppendLog(ConnectionVerified ? ConnectionStatus : Tr("log.errorLine", StatusText));
                return;
            }
            // Use only this run's matching result. Argument errors also exit with 2.
            var batchResult = batch?.MatchesExit(exitCode) == true ? batch.Final : null;
            var skipped = request is AutomationRequest.Execute { SkipFailedPuzzles: true }
                ? batchResult?.Items?.Values.Count(item => item?.State == "partial") ?? 0 : 0;
            if (exitCode == 2 && skipped > 0)
            {
                Activity.LastRequest = ("puzzle", "partial");
                StatusText = Tr("mainWindow.skippedPuzzles", skipped);
                AppendLog(StatusText);
                NotifyTask(category, false);
                return;
            }
            StatusText = batchResult is { State: "failed" or "blocked" } ? batchResult.DisplayMessage
                : exitCode == 0 ? Tr("mainWindow.runComplete") : Tr("mainWindow.runFailedExitCode", exitCode);
            NotifyTask(category, exitCode == 0);
            AppendLog(exitCode == 0 ? Tr("mainWindow.taskFinishedNormally") : Tr("mainWindow.errorProcessExitedWithCode", exitCode));
        }
        catch (OperationCanceledException) when (windowsDaily)
        {
            var reason = _cancelStartup ? Tr("mainWindow.windowRefreshStopped") : Tr("mainWindow.windowRefreshTimedOut");
            Activity.LastRequest = ("daily", _cancelStartup ? "cancelled" : "failed");
            ResetConnection(reason);
            AppendLog(reason);
            StatusText = Daily.End(_cancelStartup ? 130 : -1, _cancelStartup, reason);
        }
        catch (Exception exception)
        {
            Activity.LastRequest = (category ?? "probe", "failed");
            AppendLog(Tr("log.errorLine", exception.Message));
            if (!execute || category == "daily") ResetConnection(Tr("mainWindow.connectionFailed"));
            StatusText = category == "daily" ? Daily.End(-1, false, exception.Message) : execute ? Tr("diagnosticReport.runFailed") : ConnectionStatus;
            if (execute) NotifyTask(category, false);
        }
        finally
        {
            ForegroundTask = false;
            if (tracking)
            {
                _automation.TrackerUpdated -= OnTrackerUpdated;
                Tracker.End(StatusText);
            }
            IsBusy = false;
        }
    }

    private async Task RunDailyAsync(DailyQueue queue)
    {
        SaveSettings();
        await RunAutomationAsync(new AutomationRequest.Execute("daily", DailyQueue: queue), Tr("daily.dailyTasks"));
    }

    private async Task RunDungeonAsync()
    {
        if (!HasDungeonProfiles) return;
        SaveSettings();
        await RunAutomationAsync(DungeonRequest, Tr("mainWindow.dungeonTargetWins", DungeonBattleCount));
    }

    private async Task RunTrackerAsync(string code)
    {
        SaveSettings();
        await RunAutomationAsync(new AutomationRequest.Execute("tracker", DeckCode: code), Tr("mainWindow.trackerReadOnly"));
    }

    private void Stop()
    {
        _ = RequestStopAsync();
        StatusText = Tr("mainWindow.stopping");
        AppendLog(Tr("mainWindow.stopRequestedCurrentTask"));
    }

    private Task RequestStopAsync()
    {
        _adminRestart?.Cancel();
        CancelDiscovery();
        return _automation.StopAsync();
    }

    private void SaveSettings(bool savePreferences = false)
    {
        var settings = SettingsStore.ReadStored(_windowsProfile);
        if (savePreferences)
        {
            settings.Preferences = Preferences;
            settings.Maintenance = Maintenance.Settings;
            if (!Preferences.RememberWindow) settings.Layout = null;
        }
        // An elevated session always uses the local Runner. Keep the user's ordinary runtime intact.
        if (!IsElevated)
            (settings.ProjectRoot, settings.PythonPath) =
                ProjectLocator.RuntimeForSettings(ProjectRoot, PythonPath, _catalogRoot);
        // Keep automatic detection enabled across emulator upgrades and moves.
        settings.AdbPath = _detectedAdbPath is null ? _configuredAdbPath : "";
        settings.DeviceSerial = DeviceSerial;
        settings.SaveDraw = SaveDraw;
        settings.PuzzleRetries = Puzzle.PuzzleRetries;
        settings.SkipFailedPuzzles = Puzzle.SkipFailedPuzzles;
        settings.DungeonBattleCount = DungeonBattleCount;
        if (_cnTracker.IsValueCreated) settings.TrackerDeckCode = _cnTracker.Value.DeckCode;
        if (_steamTracker.IsValueCreated) settings.SteamTrackerDeckCode = _steamTracker.Value.DeckCode;
        if (_epicTracker.IsValueCreated) settings.EpicTrackerDeckCode = _epicTracker.Value.DeckCode;
        SaveClients(settings);
        SettingsStore.Save(settings, _windowsProfile);
        Tracker.SavePreferences();
        StatusText = string.Equals(ProjectRoot, _catalogRoot, StringComparison.OrdinalIgnoreCase)
            ? Tr("mainWindow.settingsSaved") : Tr("mainWindow.projectFolderSavedRestartLoadNew");
    }

    private void AppendLog(string line) => AppendLog(line, null);

    private void AppendLog(string line, string? level)
    {
        var time = DateTimeOffset.Now;
        var daily = Daily;
        daily.RecordLog(line);
        Dispatcher.UIThread.Post(() =>
        {
            if (Daily == daily) Activity.Append(time, line, level);
            _logLines.Enqueue((time, line));
            while (_logLines.Count > Activity.LogLimit) _logLines.Dequeue();
            // Lay out the task log once for a burst of lines, including a complete traceback.
            if (_logRefreshPending) return;
            _logRefreshPending = true;
            Dispatcher.UIThread.Post(RefreshLogText);
        });
    }

    private void RefreshLogText()
    {
        if (!_logRefreshPending) return;
        _logRefreshPending = false;
        if (_logLines.Count > 0)
            LogText = string.Join(Environment.NewLine, _logLines.Select(line => line.Text)) + Environment.NewLine;
    }

    public void Dispose()
    {
        CloseControl();
        _adminRestart?.Cancel();
        CancelDiscovery();
        Maintenance.Dispose();
        foreach (var tracker in new[] { _cnTracker, _steamTracker, _epicTracker })
        {
            if (!tracker.IsValueCreated) continue;
            tracker.Value.End(Tr("mainWindow.appClosed"));
            tracker.Value.StopResourceUpdates();
            tracker.Value.SavePreferences();
        }
        _automation.Dispose();
    }
}
