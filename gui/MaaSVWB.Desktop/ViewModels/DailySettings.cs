using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class DailyViewModel
{
    private readonly Action<bool>? _switchPlatform;
    private readonly Action? _saveStartup;
    private bool _autoStart;
    private static WindowsStartupChoice Emulator => WindowsStartupViewModel.Emulator;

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
    private bool _startEmulator, _closeEmulator;
    private string _emulatorCli = "";
    private int? _emulatorIndex, _emulatorTimeout = 120;
    public bool StartEmulator
    {
        get => Android && _startEmulator;
        set
        {
            if (!Android || !SetProperty(ref _startEmulator, value)) return;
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
        EmulatorTimeout ?? 0, CloseEmulator);
    public bool InvalidEmulator => StartEmulator && !EmulatorOptions.Valid();

    private void LoadEmulator(AndroidEmulator? emulator, bool enabled)
    {
        StartEmulator = enabled;
        if (emulator is null) return;
        EmulatorCli = emulator.Cli;
        EmulatorIndex = emulator.Index >= 0 ? emulator.Index : null;
        EmulatorTimeout = emulator.TimeoutSeconds is >= 10 and <= 300 ? emulator.TimeoutSeconds : null;
        CloseEmulator = enabled && emulator.Close;
    }
    private bool _specifyResolution, _closeGame, _restoreResolution, _exitAssistant;
    private string _resolution = DailyQueue.Sizes[0];
    public string[] Resolutions => DailyQueue.Sizes;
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
    public string ResolutionHint => Android
        ? "调整模拟器内游戏所在显示屏的尺寸。需要还原时，请在「自动关闭游戏」中勾选「恢复分辨率」。"
        : "仅调整高清版游戏窗口的客户区，不更改桌面分辨率。";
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
                RestoreResolution = false;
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
    public bool CanRestore => CloseGame && UseResolution;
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
    public string CloseSummary => !CloseGame ? "运行结束后保留游戏" :
        (OnlyNew ? "仅关闭新启动的高清版" : "全部成功后关闭游戏") +
        (CloseEmulator ? " · 关闭新启动的模拟器" : "") +
        (CanRestore && RestoreResolution ? " · 恢复分辨率" : "") + (ExitAssistant ? " · 退出助手" : "");
    public string CloseHint => Android
        ? "全部成功后关闭所选设备上的影之诗。停止或任务未完成时保留游戏和模拟器。"
        : "全部成功后请求所选高清版窗口正常退出。停止、任务未完成或需手动确认时保留游戏。";

    private void EndOptionsChanged()
    {
        RefreshEndOptions();
        SelectionChanged();
    }
    private void RefreshEndOptions()
    {
        OnPropertyChanged(nameof(UseResolution));
        OnPropertyChanged(nameof(CanRestore));
        OnPropertyChanged(nameof(ShowOnlyNew));
        OnPropertyChanged(nameof(LaunchSummary));
        OnPropertyChanged(nameof(CloseSummary));
    }
    public IReadOnlyList<WindowsStartupChoice> LaunchModes => _switchPlatform is null
        ? Android ? [Emulator] : Startup.Options
        : WindowsStartupViewModel.DailyOptions;
    public WindowsStartupChoice LaunchMode
    {
        get => Android ? Emulator : Startup.Selected;
        set
        {
            if (!Idle || value is null || value == LaunchMode || !LaunchModes.Contains(value)) return;
            var useEmulator = value == Emulator;
            if (!useEmulator) Startup.Selected = value;
            if (useEmulator != Android) _switchPlatform?.Invoke(!useEmulator);
            else LaunchChanged();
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
                if (!value) StartEmulator = false;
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

    public string LaunchSummary => !AutoStart ? "手动进入游戏主页" :
        $"{(StartEmulator ? $"MuMu 实例 {EmulatorIndex}" : LaunchMode.Title)} · {(UseResolution ? Resolution : "继续当前账号登录")}";
    public string LaunchHint => LaunchMode.Id switch
    {
        -1 => StartEmulator ? "优先复用已启动的实例，确认所选设备就绪后启动游戏。" : Emulator.Description,
        0 => "仅连接当前高清版画面。请先进入游戏主页。",
        1 => "在已打开的高清版游戏中，从标题页继续登录。",
        2 => "先打开官方高清版启动器，助手会接管启动器或复用已有游戏。",
        3 => "使用本机已验证的高清版快捷方式或程序。",
        4 => "填写 mumu-cli.exe 路径和实例编号。启动高清版时可能切换该实例的前台应用。",
        _ => "填写第三方启动器 sevo.exe 的路径。请先在 SEVO 内安装和更新高清版，再退出 SEVO。"
    };

    internal void LaunchChanged()
    {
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
            Hint = "启动设置保存失败，请检查设置目录。";
        }
    }
}
