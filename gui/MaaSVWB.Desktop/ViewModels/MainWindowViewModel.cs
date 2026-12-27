using System.Collections.ObjectModel;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class MainWindowViewModel : ViewModelBase, IDisposable
{
    private readonly AutomationService _automation = new();
    private readonly bool _windowsProfile;
    private int _platformIndex;
    private GameWindow? _selectedWindow;
    private string _projectRoot;
    private string _pythonPath;
    private string _adbPath;
    private string _deviceSerial;
    private bool _saveDraw;
    private int _dungeonBattleCount;
    private string _logText = string.Empty;
    private string _statusText = "准备就绪";
    private bool _isBusy;
    private int _ownDeckTotal;
    private string _trackerDeckCode;
    private string _trackerParseStatus = string.Empty;
    private string _trackerStatus = "牌组预览，尚未开始监听";
    private bool _trackingActive;
    private string _trackerSessionId = string.Empty;
    private long _trackerSequence;

    public MainWindowViewModel(bool windowsProfile = false, bool launchOnOpen = false)
    {
        _windowsProfile = windowsProfile;
        ElevatedHd = windowsProfile && WindowsHdAdmin.IsElevated();
        var settings = SettingsStore.Load(windowsProfile);
        _platformIndex = windowsProfile || settings.WindowsHd ? 1 : 0;
        Startup = new WindowsStartupViewModel(settings);
        _projectRoot = settings.ProjectRoot;
        _pythonPath = settings.PythonPath;
        if (ElevatedHd) (_projectRoot, _pythonPath) = WindowsHdAdmin.LocalRuntime();
        _adbPath = settings.AdbPath;
        _deviceSerial = settings.DeviceSerial;
        _saveDraw = settings.SaveDraw;
        _dungeonBattleCount = Math.Clamp(settings.DungeonBattleCount, 1, 99);
        _trackerDeckCode = settings.TrackerDeckCode;

        RefreshDevicesCommand = new AsyncCommand(RefreshDevicesAsync, () => !IsBusy);
        TestConnectionCommand = new AsyncCommand(TestConnectionAsync, () => !IsBusy);
        OpenWindowsAdminCommand = new RelayCommand(OpenWindowsAdmin);
        LaunchWindowsCommand = new AsyncCommand(() => LaunchWindowsAsync(Startup.ForTitle()));
        DungeonRunCommand = new AsyncCommand(RunDungeonAsync, () => !IsBusy);
        TrackerRunCommand = new AsyncCommand(RunTrackerAsync, () => !IsBusy);
        StopCommand = new RelayCommand(Stop, () => IsBusy);
        Daily = CreateDailyView();
        SaveSettingsCommand = new RelayCommand(SaveSettings);
        ClearLogCommand = new RelayCommand(() => LogText = string.Empty);
        ParseDeckCodeCommand = new RelayCommand(RebuildInitialTracker, () => !IsBusy);

        Puzzle = new TaskTabViewModel(
            this,
            new TaskDefinition(
                "盘面解密",
                "从列表定位指定关卡，并按人工录入的固定解法自动操作。",
                "请使用 1280×720 横屏画面，停在盘面解密列表。程序会识别分类、关卡名称和决定按钮，然后进入盘面执行解法。",
                "puzzle",
                "选择类别",
                "选择具体解密",
                "解密",
                [
                    new TaskRunMode("all_incomplete", "自动完成所有未完成的解密"),
                    new TaskRunMode("specific", "选择盘面解密"),
                ]),
            SolutionCatalog.Load(ProjectRoot, "puzzle"));
        Tutorial = new TaskTabViewModel(
            this,
            new TaskDefinition(
                "对战教程",
                "识别教程对话、说明弹窗和可操作状态，自动完成已录入流程。",
                "请使用 1280×720 横屏画面，进入对应教程。程序会在内部跳过对话和说明弹窗，识别可操作状态后继续执行。",
                "tutorial",
                "选择系列 / 分类",
                "选择具体教程",
                "教程",
                [
                    new TaskRunMode("all_incomplete", "自动完成所有未完成的教程"),
                    new TaskRunMode("specific", "选择对战教程"),
                ]),
            SolutionCatalog.Load(ProjectRoot, "tutorial"));

        AppendLog($"MaaSVWB 前端已启动，项目目录：{ProjectRoot}");
        _automation.TrackerUpdated += OnTrackerUpdated;
        RebuildInitialTracker();
        if (!launchOnOpen) _ = RefreshDevicesAsync();
    }

    public TaskTabViewModel Puzzle { get; }

    public DailyViewModel Daily { get; private set; }

    private DailyViewModel CreateDailyView() =>
        new(ProjectRoot, RunDailyAsync, StopCommand, windowsHd: WindowsHd,
            target: () => new ScheduleTarget(ProjectRoot, PythonPath, AdbPath, DeviceSerial));

    public TaskTabViewModel Tutorial { get; }

    public ObservableCollection<string> Devices { get; } = [];

    public IReadOnlyList<string> Platforms { get; } = ["安卓模拟器", "Windows 高清版"];
    public ObservableCollection<GameWindow> Windows { get; } = [];
    public bool WindowsHd => PlatformIndex == 1;
    public WindowsStartupViewModel Startup { get; }
    public bool CanChangePlatform => !_windowsProfile && !IsBusy;
    public bool ElevatedHd { get; }
    public string WindowTitle => ElevatedHd ? WindowsHdAdmin.WindowTitle
        : WindowsHd ? "MaaSVWB · Windows 高清版" : "MaaSVWB";
    public string RefreshLabel => WindowsHd ? "刷新窗口" : "刷新设备";
    public string SettingsHint => _windowsProfile
        ? "本次使用独立的 settings.windows.json，不会改动安卓版设置。"
        : "设置保存在当前 Windows 用户的 AppData/Roaming/MaaSVWB/settings.json。";
    public int PlatformIndex
    {
        get => _platformIndex;
        set
        {
            if (!CanChangePlatform || value is not (0 or 1) || !SetProperty(ref _platformIndex, value)) return;
            Daily = CreateDailyView();
            OnPropertyChanged(nameof(Daily));
            OnPropertyChanged(nameof(WindowsHd));
            OnPropertyChanged(nameof(WindowTitle));
            OnPropertyChanged(nameof(RefreshLabel));
            _ = RefreshDevicesAsync();
        }
    }

    public GameWindow? SelectedWindow
    {
        get => _selectedWindow;
        set => SetProperty(ref _selectedWindow, value);
    }

    public ObservableCollection<TrackerEntry> OwnDeckEntries { get; } = [];

    public int OwnDeckTotal
    {
        get => _ownDeckTotal;
        private set => SetProperty(ref _ownDeckTotal, value);
    }

    public string TrackerParseStatus
    {
        get => _trackerParseStatus;
        private set => SetProperty(ref _trackerParseStatus, value);
    }

    public string TrackerDeckCode
    {
        get => _trackerDeckCode;
        set
        {
            if (!IsBusy && SetProperty(ref _trackerDeckCode, value ?? string.Empty))
                RebuildInitialTracker();
        }
    }

    public string ProjectRoot
    {
        get => _projectRoot;
        set => SetProperty(ref _projectRoot, value);
    }

    public bool CanEditTracker => !IsBusy;

    public string TrackerStatus
    {
        get => _trackerStatus;
        private set => SetProperty(ref _trackerStatus, value);
    }

    public string PythonPath
    {
        get => _pythonPath;
        set => SetProperty(ref _pythonPath, value);
    }

    public string AdbPath
    {
        get => _adbPath;
        set => SetProperty(ref _adbPath, value);
    }

    public string DeviceSerial
    {
        get => _deviceSerial;
        set
        {
            if (SetProperty(ref _deviceSerial, value ?? string.Empty))
                OnPropertyChanged(nameof(SelectedDevice));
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
        $"目标完成 {DungeonBattleCount} 场胜利；失败不会计入战斗次数";

    public string DungeonRecommendedDeckCode =>
        "2.5.e3ls.e3ls.e3ls.d6jm.d6jm.d6jm.fPCm.fPCm.fPCm.eSAM.eSAM.eSAM." +
        "cLuw.cLuw.eeNc.eeNc.eeNc.f0oG.f0oG.f0oG.fPCw.fPCw.fPCw.fnd6.fnd6." +
        "fnd6.fndG.fndG.fndG.ckrU.ckrU.ckrU.eGFs.eGFs.eGFs.ckJ6.ckJ6.ckoq." +
        "d7D0.d7D0";

    public string LogText
    {
        get => _logText;
        private set => SetProperty(ref _logText, value);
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
                TrackerRunCommand.RaiseCanExecuteChanged();
                ParseDeckCodeCommand.RaiseCanExecuteChanged();
                OnPropertyChanged(nameof(CanEditTracker));
                StopCommand.RaiseCanExecuteChanged();
            }
        }
    }

    public AsyncCommand RefreshDevicesCommand { get; }

    public AsyncCommand TestConnectionCommand { get; }
    public RelayCommand OpenWindowsAdminCommand { get; }
    public AsyncCommand LaunchWindowsCommand { get; }

    public AsyncCommand DungeonRunCommand { get; }
    public AsyncCommand TrackerRunCommand { get; }

    public RelayCommand StopCommand { get; }

    public RelayCommand SaveSettingsCommand { get; }

    public RelayCommand ClearLogCommand { get; }

    public RelayCommand ParseDeckCodeCommand { get; }

    public async Task<bool> RunTaskAsync(
        string category,
        string solutionId,
        string displayName,
        bool skipCompleted = false)
    {
        SaveSettings();
        return await RunAutomationAsync(
            category,
            solutionId,
            displayName,
            execute: true,
            skipCompleted);
    }

    public async Task RunBatchAsync(
        IEnumerable<SolutionItem> solutions,
        string batchNoun)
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
        AppendLog($"从列表依次运行 {configured.Length} 个{batchNoun}，共用一次连接。");
        await RunAutomationAsync(configured[0].Category, "", $"批量{batchNoun}", execute: true,
            skipCompleted: false, batch: configured.Select(item => item.Id).ToArray());
    }

    private async Task RefreshWindowsAsync()
    {
        var previous = SelectedWindow;
        SelectedWindow = null;
        Windows.Clear();
        var found = new List<GameWindow>();
        var code = await _automation.RunAsync(ProjectRoot, PythonPath, "", "", "puzzle", "",
            false, false, false, AppendLog, windowsHd: true, onWindow: found.Add);
        if (code != 0) throw new InvalidOperationException("查找窗口失败，请检查 Runner 版本。");
        foreach (var window in found) Windows.Add(window);
        SelectedWindow = found.Count == 1 ? found[0] : found.FirstOrDefault(w => w == previous);
    }

    private async Task RefreshDevicesAsync()
    {
        if (IsBusy) return;
        IsBusy = true;
        try
        {
            if (WindowsHd)
            {
                StatusText = "正在查找高清版…";
                await RefreshWindowsAsync();
                StatusText = Windows.Count == 0 ? (Startup.CanLaunchGame ? "等待启动高清版" : "未发现高清版")
                    : $"已发现 {Windows.Count} 个高清版窗口";
                AppendLog(Windows.Count == 0
                    ? "未发现游戏本体。测试连接将只读检查已打开的官方启动器。"
                    : $"高清版窗口：{string.Join("，", Windows)}");
                return;
            }
            StatusText = "正在查找模拟器…";
            var devices = await AdbService.FindDevicesAsync(AdbPath);
            var selected = AdbService.SelectDevice(devices, DeviceSerial);
            Devices.Clear();
            foreach (var device in devices)
            {
                Devices.Add(device);
            }
            if (selected is not null) DeviceSerial = selected;
            OnPropertyChanged(nameof(SelectedDevice));
            StatusText = selected is not null ? $"已选择 {selected}"
                : !string.IsNullOrWhiteSpace(DeviceSerial) ? $"原设备 {DeviceSerial} 已离线，请重新连接或选择设备"
                : devices.Count == 0 ? "未发现设备" : $"发现 {devices.Count} 台设备，请选择";
            AppendLog(devices.Count == 0
                ? "未发现处于 device 状态的 ADB 设备。"
                : $"发现设备：{string.Join(", ", devices)}");
        }
        catch (Exception exception)
        {
            StatusText = "设备发现失败";
            AppendLog($"[错误] {exception.Message}");
        }
        finally
        {
            IsBusy = false;
        }
    }

    private void OpenWindowsAdmin()
    {
        if (!WindowsHd || IsBusy || ElevatedHd) return;
        try
        {
            StatusText = WindowsHdAdmin.ShowExisting() ? "高清版管理员窗口已打开，请在该窗口中操作"
                : WindowsHdAdmin.Request() == 1223 ? "已取消管理员启动，当前窗口保持不变"
                : "已请求打开独立的高清版管理员窗口";
        }
        catch (Exception e)
        {
            StatusText = $"管理员启动失败，{e.Message}";
        }
        AppendLog(StatusText);
    }

    public async Task LaunchWindowsAsync(WindowsStartup startup)
    {
        if (!WindowsHd || IsBusy) return;
        IsBusy = true;
        try
        {
            StatusText = "正在启动并检查高清版标题页…";
            string? scene = null;
            using var log = WindowsHdAdmin.CreateLaunchLog(ProjectRoot);
            void Write(string message)
            {
                lock (log) log.WriteLine($"[{DateTime.Now:HH:mm:ss}] {message}");
                AppendLog(message);
            }
            Write($"Windows HD elevated={ElevatedHd} foreground={startup.Foreground} route={startup.Route}");
            var code = await _automation.RunAsync(ProjectRoot, PythonPath, "", "", "launch", "",
                true, false, false, Write, windowsHd: true, onProbe: message => scene = message,
                startup: startup);
            Write($"exit={code}");
            var stopped = _automation.WasStopped;
            StatusText = stopped || code == 130 ? "已停止启动" : scene ?? "未确认游戏已就绪，请查看日志";
            AppendLog(StatusText);
            if (!stopped) await RefreshWindowsAsync();
        }
        catch (Exception e)
        {
            StatusText = $"高清版启动检查失败，{e.Message}";
            AppendLog(StatusText);
        }
        finally { IsBusy = false; }
    }

    private async Task TestConnectionAsync()
    {
        SaveSettings();
        await RunAutomationAsync(
            "puzzle",
            "",
            "连接与截图测试",
            execute: false,
            skipCompleted: false);
    }

    private async Task<bool> RunAutomationAsync(
        string category,
        string solutionId,
        string displayName,
        bool execute,
        bool skipCompleted,
        int battleCount = 1,
        DailyQueue? dailyQueue = null,
        string[]? batch = null)
    {
        if (IsBusy)
        {
            return false;
        }
        var startup = WindowsHd && execute && category == "daily" ? Startup.ForDaily() : null;
        if (!WindowsHd && execute && string.IsNullOrWhiteSpace(DeviceSerial))
        {
            if (category == "daily") Daily.End(-1, false);
            StatusText = "请先选择安卓设备。";
            AppendLog(StatusText);
            return false;
        }
        if (WindowsHd && SelectedWindow is null && ((execute && startup is null) || Windows.Count != 0))
        {
            if (category == "daily") Daily.End(-1, false);
            StatusText = Windows.Count == 0 ? "请刷新窗口" : "请选择高清版窗口";
            AppendLog(StatusText);
            return false;
        }

        OwnDeckEntries.Clear();
        OwnDeckTotal = 0;
        RebuildInitialTracker();
        _trackingActive = execute && category is "tracker" or "dungeon";
        _trackerSessionId = string.Empty;
        _trackerSequence = 0;
        TrackerStatus = _trackingActive ? "正在连接，等待对局识别…" : "牌组预览，未监听";
        IsBusy = true;
        StatusText = execute ? $"正在执行：{displayName}" : "正在测试连接";
        AppendLog(string.Empty);
        AppendLog($"[{DateTime.Now:HH:mm:ss}] {(execute ? "开始任务" : "连接测试")}：{displayName}");
        try
        {
            string? probe = null;
            var exitCode = await _automation.RunAsync(
                ProjectRoot,
                PythonPath,
                AdbPath,
                DeviceSerial,
                category,
                solutionId,
                execute,
                skipCompleted,
                SaveDraw,
                AppendLog,
                battleCount,
                deckCode: !execute || category == "daily" || string.IsNullOrWhiteSpace(TrackerDeckCode) ? null : TrackerDeckCode,
                dailyQueue: dailyQueue,
                onDaily: update => Dispatcher.UIThread.Invoke(() => Daily.Apply(update)),
                windowsHd: WindowsHd,
                targetWindow: WindowsHd ? SelectedWindow : null,
                onProbe: summary => probe = summary,
                batch: batch,
                startup: startup);
            if (category == "daily")
            {
                var stopped = _automation.WasStopped;
                StatusText = Daily.End(exitCode, stopped);
                AppendLog(StatusText);
                if (startup is not null && !stopped)
                {
                    try { await RefreshWindowsAsync(); }
                    catch (Exception error) { AppendLog($"刷新高清版窗口失败：{error.Message}"); }
                }
                return exitCode == 0 && !stopped && Daily.Succeeded;
            }
            if (_automation.WasStopped || exitCode == 130)
            {
                StatusText = "任务已停止";
                AppendLog("任务已停止。");
                return false;
            }
            StatusText = exitCode == 0 ? (execute ? "执行完成" : probe ?? "连接成功") : $"执行失败（退出码 {exitCode}）";
            AppendLog(exitCode == 0 ? "任务正常结束。" : $"[错误] 进程退出码：{exitCode}");
            return exitCode == 0;
        }
        catch (Exception exception)
        {
            StatusText = category == "daily" ? Daily.End(-1, false) : "执行失败";
            AppendLog($"[错误] {exception.Message}");
            return false;
        }
        finally
        {
            _trackingActive = false;
            TrackerStatus = $"{StatusText}；当前列表为预览或最后一次估计，已不再更新";
            IsBusy = false;
        }
    }

    private async Task RunDailyAsync(DailyQueue queue)
    {
        SaveSettings();
        await RunAutomationAsync("daily", "queue", "日常任务", execute: true,
            skipCompleted: false, dailyQueue: queue);
    }

    private async Task RunDungeonAsync()
    {
        SaveSettings();
        await RunAutomationAsync(
            "dungeon",
            "aggro_nightmare",
            $"地城试炼（目标 {DungeonBattleCount} 场胜利）",
            execute: true,
            skipCompleted: false,
            battleCount: DungeonBattleCount);
    }

    private async Task RunTrackerAsync()
    {
        var code = ExtractDeckCode(TrackerDeckCode);
        if (code is null || code.Split('.').Length - 2 != 40)
        {
            TrackerStatus = "请先输入完整的 40 张牌组码";
            return;
        }
        SaveSettings();
        await RunAutomationAsync("tracker", "", "独立记牌（只读监听）",
            execute: true, skipCompleted: false);
    }

    private void Stop()
    {
        _automation.Stop();
        StatusText = "正在停止…";
        AppendLog("已请求停止当前任务。");
    }

    private void SaveSettings()
    {
        var (root, runner) = ProjectLocator.RuntimeForSettings(ProjectRoot, PythonPath);
        var settings = new FrontendSettings
        {
            ProjectRoot = root,
            PythonPath = runner,
            AdbPath = AdbPath,
            DeviceSerial = DeviceSerial,
            WindowsHd = WindowsHd,
            SaveDraw = SaveDraw,
            DungeonBattleCount = DungeonBattleCount,
            TrackerDeckCode = TrackerDeckCode,
        };
        Startup.SaveTo(settings);
        SettingsStore.Save(settings, _windowsProfile);
        StatusText = "设置已保存";
    }

    private void AppendLog(string line)
    {
        Dispatcher.UIThread.Post(() =>
        {
            LogText += string.IsNullOrEmpty(line) ? Environment.NewLine : line + Environment.NewLine;
        });
    }

    private static readonly Regex DeckCodePattern =
        new(@"\d+\.\d+(?:\.[A-Za-z0-9_-]+)+", RegexOptions.Compiled);

    private static string? ExtractDeckCode(string raw)
    {
        var m = DeckCodePattern.Match(raw);
        return m.Success ? m.Value : null;
    }

    // The card catalog ships in two layouts: the dev tree keeps it under
    // assets/battle/, while the packaged install/ places it directly under
    // battle/ (see tools/install.py). Also fall back to the app directory so
    // the tracker works even if ProjectRoot is unset or points elsewhere.
    private string? ResolveCatalogPath(string? root)
    {
        var roots = new[] { root, AppContext.BaseDirectory };
        foreach (var baseDir in roots)
        {
            if (string.IsNullOrWhiteSpace(baseDir))
                continue;
            var packaged = Path.Combine(baseDir, "battle", "card_catalog.json");
            if (File.Exists(packaged))
                return packaged;
            var dev = Path.Combine(baseDir, "assets", "battle", "card_catalog.json");
            if (File.Exists(dev))
                return dev;
        }
        return null;
    }

    private void RebuildInitialTracker()
    {
        if (IsBusy) return;
        TrackerStatus = "牌组预览，尚未开始监听";
        var code = _trackerDeckCode;
        var root = _projectRoot;
        if (string.IsNullOrWhiteSpace(code))
        {
            Dispatcher.UIThread.Post(() => { OwnDeckEntries.Clear(); OwnDeckTotal = 0; TrackerParseStatus = string.Empty; });
            return;
        }
        var canonical = ExtractDeckCode(code);
        if (canonical is null)
        {
            Dispatcher.UIThread.Post(() => { OwnDeckEntries.Clear(); OwnDeckTotal = 0; TrackerParseStatus = "未检测到有效牌组码"; });
            return;
        }
        try
        {
            // The catalog only maps short IDs to display names; parsing works without
            // it (falling back to the raw short ID), so a missing file is non-fatal.
            var codeToName = new Dictionary<string, string>();
            var catalogPath = ResolveCatalogPath(root);
            var catalogFound = catalogPath is not null;
            if (catalogFound)
            {
                using var stream = File.OpenRead(catalogPath!);
                using var doc = JsonDocument.Parse(stream);
                if (doc.RootElement.TryGetProperty("cards", out var cardsEl))
                {
                    foreach (var card in cardsEl.EnumerateArray())
                    {
                        if (card.TryGetProperty("deck_code_id", out var cid) &&
                            card.TryGetProperty("name", out var nm))
                        {
                            var shortId = cid.GetString();
                            var name = nm.GetString();
                            if (shortId != null && name != null)
                                codeToName[shortId] = name;
                        }
                    }
                }
            }
            var parts = canonical.Split('.');
            var start = parts.Length >= 2
                && int.TryParse(parts[0], out _)
                && int.TryParse(parts[1], out _) ? 2 : 0;
            var counts = new Dictionary<string, int>();
            for (var i = start; i < parts.Length; i++)
            {
                var shortId = parts[i];
                if (string.IsNullOrEmpty(shortId)) continue;
                var display = codeToName.TryGetValue(shortId, out var n) ? n : shortId;
                counts[display] = counts.TryGetValue(display, out var c) ? c + 1 : 1;
            }
            var entries = counts
                .OrderBy(kv => kv.Key)
                .Select(kv => new TrackerEntry(kv.Key, kv.Value))
                .ToList();
            var total = entries.Sum(e => e.Count);
            var kinds = entries.Count;
            var status = catalogFound
                ? $"已解析 {total} 张牌 / {kinds} 种"
                : $"已解析 {total} 张牌 / {kinds} 种（未找到卡牌数据，仅显示牌组码）";
            Dispatcher.UIThread.Post(() =>
            {
                OwnDeckEntries.Clear();
                foreach (var entry in entries)
                    OwnDeckEntries.Add(entry);
                OwnDeckTotal = total;
                TrackerParseStatus = status;
            });
        }
        catch
        {
            Dispatcher.UIThread.Post(() => TrackerParseStatus = "解析出错，请检查牌组码格式");
        }
    }

    private void OnTrackerUpdated(object? sender, TrackerSnapshot snapshot)
    {
        Dispatcher.UIThread.Post(() =>
        {
            if (!_trackingActive) return;
            if (_trackerSessionId == snapshot.SessionId && snapshot.Sequence <= _trackerSequence)
                return;
            _trackerSessionId = snapshot.SessionId;
            _trackerSequence = snapshot.Sequence;
            OwnDeckEntries.Clear();
            foreach (var entry in snapshot.Entries)
            {
                OwnDeckEntries.Add(entry);
            }
            OwnDeckTotal = snapshot.Total;
            TrackerStatus = $"{snapshot.Reason} · 更新于 {DateTime.Now:HH:mm:ss}";
        });
    }

    public void Dispose()
    {
        _automation.TrackerUpdated -= OnTrackerUpdated;
        _automation.Dispose();
    }
}
