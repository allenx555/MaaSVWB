using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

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
    // Both selectors use these same three clients. A launch policy is local to one client.
    public static IReadOnlyList<WindowsStartupChoice> Clients { get; } =
    [
        new(0, RunnerPlatform.Android.Title(), "通过 ADB 在所选的安卓设备上启动游戏。请先打开模拟器。"),
        new(1, RunnerPlatform.Windows.Title(), "先打开网易官方启动器，助手会接管启动器或复用已有游戏。"),
        new(2, RunnerPlatform.Steam.Title(), "请登录 Steam 并将游戏设为简体中文。首次登录或账号关联请手动处理。"),
    ];

    private static readonly WindowsStartupChoice Manual = new(0, "只连接当前画面", "请先手动进入游戏");
    private static readonly WindowsStartupChoice Launcher = new(2, "官方启动器", "接管已打开的网易启动器");
    private static readonly WindowsStartupChoice SteamLauncher = new(6, "通过 Steam 启动", "只启动国际服简体中文客户端");
    private static readonly WindowsStartupChoice Running = new(1, "已打开的游戏", "从标题页进入日常");
    public bool Steam { get; }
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

    public bool CanLaunchGame => Selected == Launcher || Selected == SteamLauncher;
    public bool ShowLoginPlatform => !Steam && Selected != Manual;
    private bool _launcherForeground;
    public bool LauncherForeground { get => _launcherForeground; set => SetProperty(ref _launcherForeground, value); }
    private bool _windowsRestart;
    public bool WindowsRestart { get => _windowsRestart; set => SetProperty(ref _windowsRestart, value); }
    private bool _windowsClose;
    public bool WindowsClose { get => _windowsClose; set => SetProperty(ref _windowsClose, value); }

    public string TitleButton => Steam ? "通过 Steam 启动到标题页" : "只启动到标题页";
    public string TitleHint => Steam ? Clients[2].Description : Clients[1].Description;

    public WindowsStartupViewModel(FrontendSettings settings, bool steam = false)
    {
        Steam = steam;
        Options = steam ? [Manual, SteamLauncher] : [Manual, Running, Launcher];
        // Never reinterpret legacy entry, MuMu HD or SEVO IDs as automatic startup.
        _selected = steam ? (settings.SteamAutoStart ? SteamLauncher : Manual)
            : Options.FirstOrDefault(option => option.Id == settings.WindowsStartupIndex) ?? Manual;
        _lastRoute = steam ? SteamLauncher : _selected == Manual ? Launcher : _selected;
        _loginPlatform = LoginPlatforms.FirstOrDefault(option => !steam && option.Id == settings.WindowsLoginPlatform)
            ?? LoginPlatforms[0];
        LauncherForeground = !steam && settings.LauncherForeground;
        WindowsRestart = steam ? settings.SteamRestart : settings.WindowsRestart;
        WindowsClose = steam ? settings.SteamClose : settings.WindowsClose;
    }

    public void SaveTo(FrontendSettings settings)
    {
        if (Steam)
        {
            settings.SteamAutoStart = Selected == SteamLauncher;
            settings.SteamRestart = WindowsRestart;
            settings.SteamClose = WindowsClose;
            return;
        }
        settings.WindowsStartupIndex = Selected.Id;
        settings.WindowsLoginPlatform = LoginPlatform.Id;
        settings.LauncherForeground = LauncherForeground;
        settings.WindowsRestart = WindowsRestart;
        settings.WindowsClose = WindowsClose;
    }

    public WindowsStartup ForTitle() => Steam ? new("steam") : new("launcher", Foreground: LauncherForeground);

    public WindowsStartup? ForDaily(bool closeGame = true) => Selected.Id switch
    {
        1 => new("running", LoginPlatform: LoginPlatform.Id),
        2 => ForTitle() with { Restart = WindowsRestart, Close = WindowsClose && closeGame, LoginPlatform = LoginPlatform.Id },
        6 => ForTitle() with { Restart = WindowsRestart, Close = WindowsClose && closeGame },
        _ => null,
    };
}
