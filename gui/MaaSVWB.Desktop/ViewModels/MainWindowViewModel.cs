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
    private string _statusText = "准备就绪";
    private bool _isBusy;
    private CancellationTokenSource? _adminRestart;
    public MainWindowViewModel(bool windowsProfile = false, bool launchOnOpen = false, bool elevated = false)
    {
        _windowsProfile = windowsProfile;
        IsElevated = elevated;
        var settings = SettingsStore.Load(windowsProfile, elevated);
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
                if (_oldLoginPath) LoginHint = "登录启动指向旧目录。保存后会改用当前助手，取消勾选则移除启动项。";
                if (registration == LoginState.Occupied) LoginHint = "同名启动项已被其他程序使用，无法设置登录启动。";
            }
            catch (Exception e) { LoginHint = $"无法读取登录启动项，{e.Message}"; }
        }
        ResetLayout = new RelayCommand(() => ResetLayoutRequested?.Invoke());
        TestNotification = new RelayCommand(() => SendNotification("测试通知，MaaSVWB 已就绪。"));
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
                "盘面解密",
                "从列表定位指定关卡，并按人工录入的固定解法自动操作。",
                "可从游戏主页或盘面解密列表开始。若停在其他关卡列表，助手会先返回主页再选关。请保持 16:9 横屏、无黑边。",
                "puzzle",
                "选择类别",
                "选择具体解密",
                "解密",
                [
                    new TaskRunMode("all_incomplete", "自动完成所有未完成的解密"),
                    new TaskRunMode("multiple", "多选盘面解密"),
                    new TaskRunMode("specific", "选择盘面解密"),
                ]),
            SolutionCatalog.Load(_catalogRoot, "puzzle"))
        {
            PuzzleRetries = settings.PuzzleRetries,
            SkipFailedPuzzles = settings.SkipFailedPuzzles
        };
        Tutorial = new TaskTabViewModel(
            this,
            new TaskDefinition(
                "对战教程",
                "识别教程对话、说明弹窗和可操作状态，自动完成已录入流程。",
                "可从游戏主页或对战教程列表开始。若停在其他关卡列表，助手会先返回主页。保持 16:9 横屏、无黑边。批量执行会重玩已完成的教程。",
                "tutorial",
                "选择系列 / 分类",
                "选择具体教程",
                "教程",
                [
                    new TaskRunMode("all_incomplete", "依次执行已录入的教程"),
                    new TaskRunMode("multiple", "多选对战教程"),
                    new TaskRunMode("specific", "选择对战教程"),
                ]),
            SolutionCatalog.Load(_catalogRoot, "tutorial"));

        AppendLog($"MaaSVWB 前端已启动，项目目录：{ProjectRoot}");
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
            saveStartup: SaveDailyStartup);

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
        StatusText = "启动设置已保存";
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
    public bool CanChangePlatform => !_windowsProfile && !IsBusy;
    public bool IsElevated { get; }
    public string WindowTitle => WindowsHdAdmin.Title(_windowsProfile, IsElevated, WindowsHd ? ClientName : null);
    public string RefreshLabel => WindowsHd ? "刷新窗口" : "刷新设备";
    public string SettingsHint => _windowsProfile
        ? "本次使用独立的 settings.windows.json，不会改动安卓版设置。"
        : "设置保存在当前 Windows 用户的 AppData/Roaming/MaaSVWB/settings.json。";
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

    private string _connectionStatus = "未连接";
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
            ? "已选择 · 未测试" : "未连接");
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
        $"目标 {DungeonBattleCount} 胜 · 失败不计入胜场";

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
            && line.Text.StartsWith("截图已保存: ", StringComparison.Ordinal));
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
            StatusText = $"没有已配置的{batchNoun}";
            AppendLog($"当前没有可检查的{batchNoun}配置。");
            return;
        }

        if (configured.Any(item => item.Category != configured[0].Category))
        {
            StatusText = "请选择同一类别的解法";
            return;
        }
        SaveSettings();
        AppendLog(puzzleListOrder
            ? $"按游戏列表从上到下查找未完成的解密，共 {configured.Length} 关。"
            : $"批量{batchNoun}共 {configured.Length} 关，按目录顺序执行，共用一次连接。");
        var puzzle = configured[0].Category == "puzzle";
        await RunAutomationAsync(new AutomationRequest.Execute(configured[0].Category,
            Batch: configured.Select(item => item.Id).ToArray(), PuzzleListOrder: puzzleListOrder,
            PuzzleRetries: puzzle ? Puzzle.PuzzleRetries : 0, SkipFailedPuzzles: puzzle && Puzzle.SkipFailedPuzzles),
            $"批量{batchNoun}");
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
                ConnectionStatus = "已连接";
            }
            else if (update.Event == "game_closed") ResetConnection("游戏已关闭");
            return;
        }
        if (update is { Event: "window_state", State: "connected", Hwnd: > 0, Pid: > 0 })
        {
            var connected = new GameWindow(update.Hwnd.Value, update.Pid.Value);
            if (!Windows.Contains(connected)) Windows.Add(connected);
            SelectedWindow = connected;
            ConnectionVerified = true;
            ConnectionStatus = "已连接";
        }
        else if (update.Event == "game_closed" || update is { Event: "window_state", State: "restarting" })
        {
            if (SelectedWindow is { } old)
                UpdateGameWindows(Windows.Where(window => window != old).ToArray());
            ResetConnection(Daily.GameClosed ? "游戏已关闭" : "正在重新连接…");
        }
    }

    private async Task RefreshDevicesAsync()
    {
        if (IsBusy) return;
        using var discovery = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        _discovering = discovery;
        _operation = "refresh";
        IsBusy = true;
        ResetConnection("正在查找…");
        try
        {
            if (WindowsHd)
            {
                StatusText = $"正在查找{ClientName}…";
                await RefreshWindowsAsync(discovery.Token);
                ResetConnection(Windows.Count > 0 && SelectedWindow is null ? "请选择窗口" : null);
                StatusText = Windows.Count == 0 ? (Startup.CanLaunchGame ? $"等待启动{ClientName}" : $"未发现{ClientName}")
                    : $"已发现 {Windows.Count} 个{ClientName}窗口";
                AppendLog(Windows.Count == 0
                    ? International ? $"未发现国际服-{_platform} 窗口，请登录 {_platform} 并启动简体中文版游戏。"
                            : "未发现游戏本体。测试连接将只读检查已打开的官方启动器。"
                    : $"{ClientName}窗口 {string.Join("，", Windows)}");
                return;
            }
            StatusText = "正在查找模拟器…";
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
                !string.IsNullOrWhiteSpace(DeviceSerial) ? "设备离线" : devices.Count == 0 ? "未发现设备" : "请选择设备");
            StatusText = selected is not null ? $"已选择 {selected}"
                : Daily.StartEmulator && AndroidEmulator.ValidSerial(DeviceSerial) ? $"设备 {DeviceSerial} 离线，开始日常时将检查 MuMu"
                : !string.IsNullOrWhiteSpace(DeviceSerial) ? $"原设备 {DeviceSerial} 已离线，请重新连接或选择设备"
                : devices.Count == 0 ? "未发现设备" : $"发现 {devices.Count} 台设备，请选择";
            AppendLog(devices.Count == 0
                ? "未发现处于 device 状态的 ADB 设备。"
                : $"发现设备：{string.Join(", ", devices)}");
        }
        catch (OperationCanceledException)
        {
            StatusText = _cancelStartup ? "已停止设备查找" : "设备查找超时";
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
                ? "未找到 ADB，请检查 adb.exe 路径" : "设备发现失败";
            ResetConnection(StatusText);
            AppendLog($"[错误] {exception.Message}");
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
            StatusText = "正在导出日志，请在导出完成后重启助手。";
            return;
        }
        using var restart = new CancellationTokenSource();
        _adminRestart = restart;
        _operation = "restart";
        StatusText = "正在等待管理员助手就绪…";
        IsBusy = true;
        var exit = false;
        try
        {
            using var handoff = new DesktopRestart();
            var result = await request(handoff, restart.Token);
            restart.Token.ThrowIfCancellationRequested();
            if (result == 1223) StatusText = "已取消管理员启动，当前窗口保持不变";
            else if (result != 0) StatusText = $"管理员启动失败，错误码 {result}";
            else if (Activity.Exporting) StatusText = "正在导出日志，已保留当前窗口。";
            else
            {
                handoff.Accept();
                exit = true;
            }
        }
        catch (OperationCanceledException) when (restart.IsCancellationRequested)
        {
            StatusText = "已取消管理员启动，当前窗口保持不变";
        }
        catch (Exception e)
        {
            StatusText = $"管理员启动失败，{e.Message}";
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
            StatusText = $"正在启动并检查{ClientName}标题页…";
            ForegroundTask = new AutomationRequest.Launch().UsesForeground(new(Platform: _platform, Startup: startup));
            var (code, scene) = await _automation.LaunchAsync(Runtime, _platform, startup, IsElevated,
                AppendLog, state => Activity.LastHdr = state);
            var stopped = _automation.WasStopped;
            if (!ShowHdrWarning(stopped))
            {
                Activity.LastRequest = ("launch", stopped || code == 130 ? "cancelled"
                    : code != 0 ? "failed" : scene is null ? "unknown" : "succeeded");
                StatusText = stopped || code == 130 ? "已停止启动" : scene ?? "未确认游戏已就绪，请查看日志";
            }
            else Activity.LastRequest = ("launch", "blocked");
            AppendLog(StatusText);
            if (!stopped) await RefreshWindowsAsync();
        }
        catch (Exception e)
        {
            StatusText = $"{ClientName}启动检查失败，{e.Message}";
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
        ResetConnection("自动 HDR 已开启");
        StatusText = "请关闭游戏的自动 HDR，重启游戏后再运行。";
        return true;
    }

    private async Task TestConnectionAsync()
    {
        SaveSettings();
        await RunAutomationAsync(new AutomationRequest.Probe(), "连接与截图测试");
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
            StatusText = "请先选择安卓设备。";
            AppendLog(StatusText);
            if (category == "daily") Daily.End(-1, false);
            NotifyTask(category, false);
            return;
        }
        if (WindowsHd && !windowsDaily && SelectedWindow is null && (execute || International || Windows.Count != 0))
        {
            StatusText = Windows.Count == 0 ? "请刷新窗口" : "请选择游戏窗口";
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
        if (!execute) ResetConnection("正在测试…");
        else if (!WindowsHd && category == "daily") ResetConnection("正在连接…");
        StatusText = execute ? $"正在执行：{displayName}" : "正在测试连接";
        AppendLog(string.Empty);
        AppendLog($"[{DateTime.Now:HH:mm:ss}] {(execute ? "开始任务" : "连接测试")}：{displayName}");
        try
        {
            ForegroundTask = request.UsesForeground(new(Platform: _platform, Startup: startup));
            if (windowsDaily)
            {
                ResetConnection("正在刷新窗口…");
                AppendLog("正在刷新游戏窗口");
                await RefreshDailyWindowsAsync();
                if (SelectedWindow is null && Windows.Count != 0)
                    throw new InvalidOperationException("请在连接设置中选择游戏窗口。");
                if (SelectedWindow is null && startup is null or { Route: "running" })
                    throw new InvalidOperationException("未发现游戏窗口，请打开游戏或选择自动启动方式。");
                ResetConnection(SelectedWindow is null ? "正在启动游戏…" : "正在连接…");
                AppendLog(SelectedWindow is null ? "未发现游戏窗口，按日常启动设置启动游戏。"
                    : $"正在连接游戏窗口 {SelectedWindow}");
            }
            string? probe = null;
            var batch = request is AutomationRequest.Execute { Batch: not null } ? new DailyProgress() : null;
            var target = WindowsHd ? new RunnerTarget(Platform: _platform, Window: SelectedWindow, Startup: startup)
                                   : new RunnerTarget(ResolveAdbPath(), DeviceSerial);
            var exitCode = await _automation.RunAsync(Runtime, target, request, AppendLog, SaveDraw,
                onDaily: update => Dispatcher.UIThread.Invoke(() => ApplyDailyEvent(update)),
                onBatch: batch is null ? null : update => batch.Accept(update),
                onProbe: summary => probe = summary, trackerPack: Tracker.ActivePack,
                onHdr: state => Activity.LastHdr = state);
            if (category == "daily")
            {
                var stopped = _automation.WasStopped;
                if (!Daily.GameClosed && (!ConnectionVerified || stopped || exitCode == 130))
                    ResetConnection(stopped || exitCode == 130 ? "连接已停止" : "未确认连接");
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
                        if (Activity.Exporting) AppendLog("日志正在导出，已保留助手窗口。");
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
                        if (!Daily.GameClosed) ResetConnection("未确认连接");
                        AppendLog(error is OperationCanceledException
                            ? _cancelStartup ? "已停止刷新游戏窗口" : "刷新游戏窗口超时"
                            : $"刷新游戏窗口失败：{error.Message}");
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
                if (!execute) ResetConnection("测试已停止");
                StatusText = "任务已停止";
                AppendLog("任务已停止。");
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
                ConnectionStatus = !ConnectionVerified ? "连接失败" :
                    WindowsHd && SelectedWindow is null ? "启动器测试通过" : "连接测试通过";
                StatusText = ConnectionVerified ? probe ?? ConnectionStatus : $"连接失败（退出码 {exitCode}）";
                AppendLog(ConnectionVerified ? ConnectionStatus : $"[错误] {StatusText}");
                return;
            }
            // Use only this run's matching result. Argument errors also exit with 2.
            var batchResult = batch?.MatchesExit(exitCode) == true ? batch.Final : null;
            var skipped = request is AutomationRequest.Execute { SkipFailedPuzzles: true }
                ? batchResult?.Items?.Values.Count(item => item?.State == "partial") ?? 0 : 0;
            if (exitCode == 2 && skipped > 0)
            {
                Activity.LastRequest = ("puzzle", "partial");
                StatusText = $"执行结束，已跳过 {skipped} 个失败关卡";
                AppendLog(StatusText);
                NotifyTask(category, false);
                return;
            }
            StatusText = batchResult is { State: "failed" or "blocked" } ? batchResult.Message
                : exitCode == 0 ? "执行完成" : $"执行失败（退出码 {exitCode}）";
            NotifyTask(category, exitCode == 0);
            AppendLog(exitCode == 0 ? "任务正常结束。" : $"[错误] 进程退出码：{exitCode}");
        }
        catch (OperationCanceledException) when (windowsDaily)
        {
            var reason = _cancelStartup ? "已停止刷新游戏窗口" : "刷新游戏窗口超时";
            Activity.LastRequest = ("daily", _cancelStartup ? "cancelled" : "failed");
            ResetConnection(reason);
            AppendLog(reason);
            StatusText = Daily.End(_cancelStartup ? 130 : -1, _cancelStartup, reason);
        }
        catch (Exception exception)
        {
            Activity.LastRequest = (category ?? "probe", "failed");
            AppendLog($"[错误] {exception.Message}");
            if (!execute || category == "daily") ResetConnection("连接失败");
            StatusText = category == "daily" ? Daily.End(-1, false, exception.Message) : execute ? "执行失败" : ConnectionStatus;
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
        await RunAutomationAsync(new AutomationRequest.Execute("daily", DailyQueue: queue), "日常任务");
    }

    private async Task RunDungeonAsync()
    {
        if (!HasDungeonProfiles) return;
        SaveSettings();
        await RunAutomationAsync(DungeonRequest, $"地城试炼（目标 {DungeonBattleCount} 场胜利）");
    }

    private async Task RunTrackerAsync(string code)
    {
        SaveSettings();
        await RunAutomationAsync(new AutomationRequest.Execute("tracker", DeckCode: code), "独立记牌（只读监听）");
    }

    private void Stop()
    {
        _ = RequestStopAsync();
        StatusText = "正在停止…";
        AppendLog("已请求停止当前任务。");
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
            ? "设置已保存" : "项目目录已保存，请重启助手以加载新目录。";
    }

    private void AppendLog(string line)
    {
        var time = DateTimeOffset.Now;
        var daily = Daily;
        daily.RecordLog(line);
        Dispatcher.UIThread.Post(() =>
        {
            if (Daily == daily) Activity.Append(time, line);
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
            tracker.Value.End("应用关闭");
            tracker.Value.StopResourceUpdates();
            tracker.Value.SavePreferences();
        }
        _automation.Dispose();
    }
}
