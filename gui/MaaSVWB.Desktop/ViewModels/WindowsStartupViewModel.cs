using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed record ClientChoice(RunnerPlatform Platform, string Label, string Description)
{
    public int Id => (int)Platform;
    public string Title => Platform.Title();
    public override string ToString() => Title;
}

public sealed record WindowsStartupChoice(int Id, string Title, string Description)
{
    public override string ToString() => Title;
}

public sealed record WindowsLoginPlatformChoice(string Id, string Title)
{
    public override string ToString() => Title;
}

public sealed class WindowsStartupViewModel : ViewModelBase
{
    // Both selectors use the same clients. A launch policy is local to one client.
    public static IReadOnlyList<ClientChoice> Clients { get; } =
    [
        new(RunnerPlatform.Android, "安卓-后台", "通过 ADB 在所选的安卓设备上启动游戏。"),
        new(RunnerPlatform.Windows, "高清版-前台", "优先复用高清版游戏或官方启动器。两者都未打开时，启动 MuMu 并打开高清版，点击「开始游戏」。"),
        new(RunnerPlatform.Steam, "Steam-前台", "请登录 Steam 并将游戏设为简体中文。首次登录或账号关联请手动处理。"),
        new(RunnerPlatform.Epic, "Epic-前台", "请登录 Epic 游戏启动器并将游戏设为简体中文。首次登录或账号关联请手动处理。"),
    ];

    private static readonly WindowsStartupChoice Manual = new(0, "只连接当前画面", "请先手动进入游戏");
    private static readonly WindowsStartupChoice Launcher = new(2, "自动启动高清版", "通过网易官方启动器进入游戏");
    private static readonly WindowsStartupChoice Running = new(1, "已打开的游戏", "从标题页进入日常");
    public RunnerPlatform Platform { get; }
    public bool International => Platform.IsInternational();
    public IReadOnlyList<WindowsStartupChoice> Options { get; }
    public IReadOnlyList<WindowsLoginPlatformChoice> LoginPlatforms { get; } =
    [
        new("current", "沿用本次登录平台"),
        new("android", "官网安卓区"),
        new("ios", "官网 iOS 区"),
    ];

    private WindowsLoginPlatformChoice _loginPlatform;
    public WindowsLoginPlatformChoice LoginPlatform
    {
        get => _loginPlatform;
        set
        {
            if (value is not null && LoginPlatforms.Contains(value)) SetProperty(ref _loginPlatform, value);
        }
    }

    private WindowsStartupChoice _selected;
    private WindowsStartupChoice _lastRoute;
    public void SetDailyEnabled(bool enabled) => Selected = enabled ? _lastRoute : Manual;

    public WindowsStartupChoice Selected
    {
        get => _selected;
        set
        {
            if (value is null || !Options.Contains(value) || !SetProperty(ref _selected, value)) return;
            if (value != Manual) _lastRoute = value;
            OnPropertyChanged(nameof(CanLaunchGame));
            OnPropertyChanged(nameof(ShowLoginPlatform));
        }
    }

    public bool CanLaunchGame => Selected == Launcher || International && Selected != Manual;
    public bool ShowLoginPlatform => !International && Selected != Manual;
    private bool _useMuMu;
    public bool UseMuMu
    {
        get => _useMuMu;
        set
        {
            if (International || !SetProperty(ref _useMuMu, value)) return;
            OnPropertyChanged(nameof(TitleHint));
            OnPropertyChanged(nameof(TitleButton));
        }
    }
    private string _muMuCli = "", _muMuIndex = "";
    public string MuMuCli
    {
        get => _muMuCli;
        set { if (SetProperty(ref _muMuCli, value ?? "")) MuMuChanged(); }
    }
    public string MuMuIndex
    {
        get => _muMuIndex;
        set { if (SetProperty(ref _muMuIndex, value ?? "")) MuMuChanged(); }
    }
    public bool HasMuMuOverride => !string.IsNullOrWhiteSpace(MuMuCli) || !string.IsNullOrWhiteSpace(MuMuIndex);
    public string MuMuSummary => !HasMuMuOverride ? "自动检测 MuMu 程序和高清版实例"
        : string.IsNullOrWhiteSpace(MuMuCli) || string.IsNullOrWhiteSpace(MuMuIndex)
            ? "请同时填写程序路径和实例编号。" : $"手动指定 MuMu 实例 {MuMuIndex.Trim()}";
    public RelayCommand UseAutomaticMuMu { get; }
    private void MuMuChanged()
    {
        OnPropertyChanged(nameof(HasMuMuOverride));
        OnPropertyChanged(nameof(MuMuSummary));
    }
    private bool _launcherForeground;
    public bool LauncherForeground { get => _launcherForeground; set => SetProperty(ref _launcherForeground, value); }
    private bool _windowsRestart;
    public bool WindowsRestart { get => _windowsRestart; set => SetProperty(ref _windowsRestart, value); }
    private bool _windowsClose;
    public bool WindowsClose { get => _windowsClose; set => SetProperty(ref _windowsClose, value); }

    public string TitleButton => International ? $"通过 {Platform} 启动到标题页" : UseMuMu ? "通过 MuMu 启动到标题页" : "只启动到标题页";
    public string TitleHint => International ? Clients[(int)Platform].Description : UseMuMu ? Clients[1].Description
        : "请先打开高清版游戏或网易官方启动器。助手会复用游戏，或点击启动器的「开始游戏」。";

    public WindowsStartupViewModel(FrontendSettings settings, RunnerPlatform platform = RunnerPlatform.Windows)
    {
        Platform = platform;
        UseAutomaticMuMu = new RelayCommand(() => MuMuCli = MuMuIndex = "");
        if (International)
        {
            _lastRoute = new(6, $"通过 {Platform} 启动", "只启动国际服简体中文客户端");
            Options = [Manual, _lastRoute];
            _loginPlatform = LoginPlatforms[0];
            var epic = platform == RunnerPlatform.Epic;
            _selected = (epic ? settings.EpicAutoStart : settings.SteamAutoStart) ? _lastRoute : Manual;
            WindowsRestart = epic ? settings.EpicRestart : settings.SteamRestart;
            WindowsClose = epic ? settings.EpicClose : settings.SteamClose;
            return;
        }
        Options = [Manual, Running, Launcher];
        // Old HD route 4 is now a step within automatic HD startup. Keep launcher-only profiles opt-in.
        _selected = settings.WindowsStartupIndex == 4 ? Launcher
            : Options.FirstOrDefault(option => option.Id == settings.WindowsStartupIndex) ?? Manual;
        _lastRoute = _selected == Manual ? Launcher : _selected;
        _loginPlatform = LoginPlatforms.FirstOrDefault(option => option.Id == settings.WindowsLoginPlatform)
            ?? LoginPlatforms[0];
        UseMuMu = settings.WindowsStartMuMu ?? settings.WindowsStartupIndex is 0 or 4;
        MuMuCli = settings.MuMuCli;
        MuMuIndex = settings.MuMuIndex;
        LauncherForeground = settings.LauncherForeground ||
            settings.WindowsStartMuMu is null && settings.WindowsStartupIndex == 0;
        WindowsRestart = settings.WindowsRestart;
        WindowsClose = settings.WindowsClose;
    }

    public void SaveTo(FrontendSettings settings)
    {
        if (Platform == RunnerPlatform.Epic)
        {
            settings.EpicAutoStart = Selected != Manual;
            settings.EpicRestart = WindowsRestart;
            settings.EpicClose = WindowsClose;
            return;
        }
        if (Platform == RunnerPlatform.Steam)
        {
            settings.SteamAutoStart = Selected != Manual;
            settings.SteamRestart = WindowsRestart;
            settings.SteamClose = WindowsClose;
            return;
        }
        settings.WindowsStartupIndex = Selected.Id;
        settings.WindowsStartMuMu = UseMuMu;
        settings.MuMuCli = MuMuCli;
        settings.MuMuIndex = MuMuIndex;
        settings.WindowsLoginPlatform = LoginPlatform.Id;
        settings.LauncherForeground = LauncherForeground;
        settings.WindowsRestart = WindowsRestart;
        settings.WindowsClose = WindowsClose;
    }

    public WindowsStartup ForTitle() => International ? new(Platform.CliValue())
        : UseMuMu ? new("mumu", Foreground: LauncherForeground, MuMuCli: MuMuCli.Trim(), MuMuIndex: MuMuIndex.Trim())
        : new("launcher", Foreground: LauncherForeground);

    public WindowsStartup? ForDaily(bool closeGame = true) => Selected.Id switch
    {
        1 => new("running", LoginPlatform: LoginPlatform.Id),
        2 => ForTitle() with { Restart = WindowsRestart, Close = WindowsClose && closeGame, LoginPlatform = LoginPlatform.Id },
        6 => ForTitle() with { Restart = WindowsRestart, Close = WindowsClose && closeGame },
        _ => null,
    };
}
