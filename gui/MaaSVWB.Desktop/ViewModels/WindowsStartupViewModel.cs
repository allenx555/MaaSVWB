using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed record WindowsStartupChoice(int Id, string Title, string Description)
{
    public override string ToString() => Id switch
    {
        2 => "官方高清版启动器",
        5 => "第三方启动（SEVO）",
        _ => Title
    };
}

public sealed record WindowsLoginPlatformChoice(string Id, string Title)
{
    public override string ToString() => Title;
}

public sealed class WindowsStartupViewModel : ViewModelBase
{
    public static WindowsStartupChoice Emulator { get; } =
        new(-1, "MuMu 模拟器（安卓）", "通过 ADB 在所选的安卓设备上启动游戏。请先打开模拟器。");
    // The ID is stored in settings.json. Display order must never change a saved route.
    private static readonly IReadOnlyList<WindowsStartupChoice> Routes =
    [
        new(2, "官方启动器", "接管已打开的启动器"),
        new(4, "MuMu 启动高清版", "自动检测或手动指定实例"),
        new(5, "SEVO", "第三方独立启动"),
        new(0, "只连接当前画面", "默认 · 手动进入游戏"),
        new(1, "已打开的游戏", "从标题页进入日常"),
        new(3, "本机入口", "快捷方式或程序"),
    ];
    // Replacing the ComboBox source on a platform switch can feed the old selection
    // back into the new view model and immediately switch to the previous platform.
    public IReadOnlyList<WindowsStartupChoice> Options => Routes;
    public static IReadOnlyList<WindowsStartupChoice> DailyOptions { get; } = [Emulator, .. Routes];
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
    private int _lastRoute = 2;
    public void SetDailyEnabled(bool enabled) =>
        Selected = Options.Single(o => o.Id == (enabled ? _lastRoute : 0));

    public WindowsStartupChoice Selected
    {
        get => _selected;
        set
        {
            if (value is null || !SetProperty(ref _selected, value)) return;
            if (value.Id != 0) _lastRoute = value.Id;
            OnPropertyChanged(nameof(UsesLocalEntry));
            OnPropertyChanged(nameof(UsesMuMu));
            OnPropertyChanged(nameof(UsesSevo));
            OnPropertyChanged(nameof(CanLaunchGame));
            OnPropertyChanged(nameof(ShowLoginPlatform));
            OnPropertyChanged(nameof(TitleButton));
            OnPropertyChanged(nameof(TitleHint));
        }
    }

    public bool UsesLocalEntry => Selected.Id == 3;
    public bool UsesMuMu => Selected.Id == 4;
    public bool UsesSevo => Selected.Id == 5;
    public bool CanLaunchGame => Selected.Id >= 2;
    public bool ShowLoginPlatform => Selected.Id > 0;
    private string _windowsEntry = "";
    public string WindowsEntry { get => _windowsEntry; set => SetProperty(ref _windowsEntry, value ?? ""); }
    private string _sevoPath = "";
    public string SevoPath { get => _sevoPath; set => SetProperty(ref _sevoPath, value ?? ""); }
    private string _muMuCli = "";
    public string MuMuCli
    {
        get => _muMuCli;
        set { if (SetProperty(ref _muMuCli, value ?? "")) MuMuChanged(); }
    }
    private string _muMuIndex = "";
    public string MuMuIndex
    {
        get => _muMuIndex;
        set { if (SetProperty(ref _muMuIndex, value ?? "")) MuMuChanged(); }
    }
    private bool _muMuOptionsExpanded;
    public bool MuMuOptionsExpanded
    {
        get => _muMuOptionsExpanded;
        set => SetProperty(ref _muMuOptionsExpanded, value);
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

    public string TitleButton => UsesMuMu ? "通过 MuMu 启动到标题页"
        : UsesSevo ? "通过 SEVO 启动到标题页" : "只启动到标题页";
    public string TitleHint => UsesMuMu ? "优先复用已打开的游戏或官方启动器。两者都未打开时，使用上方的 MuMu 设置启动高清版。"
        : UsesSevo ? "没有游戏窗口时调用 SEVO，不操作官方启动器或 MuMu。"
        : "请先打开官方启动器。助手只接管已有游戏或官方启动器，不调用 MuMu 或本机快捷方式。";

    public WindowsStartupViewModel(FrontendSettings settings)
    {
        _selected = Options.FirstOrDefault(option => option.Id == settings.WindowsStartupIndex)
            ?? Options.Single(option => option.Id == 0);
        _loginPlatform = LoginPlatforms.FirstOrDefault(option => option.Id == settings.WindowsLoginPlatform)
            ?? LoginPlatforms.Single(option => option.Id == "current");
        if (_selected.Id != 0) _lastRoute = _selected.Id;
        WindowsEntry = settings.WindowsEntry;
        SevoPath = settings.SevoPath;
        MuMuCli = settings.MuMuCli;
        MuMuIndex = settings.MuMuIndex;
        MuMuOptionsExpanded = HasMuMuOverride;
        UseAutomaticMuMu = new RelayCommand(() =>
        {
            MuMuCli = MuMuIndex = "";
            MuMuOptionsExpanded = false;
        });
        LauncherForeground = settings.LauncherForeground;
        WindowsRestart = settings.WindowsRestart;
        WindowsClose = settings.WindowsClose;
    }

    public void SaveTo(FrontendSettings settings)
    {
        settings.WindowsStartupIndex = Selected.Id;
        settings.WindowsLoginPlatform = LoginPlatform.Id;
        settings.WindowsEntry = WindowsEntry;
        settings.SevoPath = SevoPath;
        settings.MuMuCli = MuMuCli;
        settings.MuMuIndex = MuMuIndex;
        settings.LauncherForeground = LauncherForeground;
        settings.WindowsRestart = WindowsRestart;
        settings.WindowsClose = WindowsClose;
    }

    public WindowsStartup ForTitle() => Selected.Id switch
    {
        4 => new("mumu", MuMuCli.Trim(), MuMuIndex.Trim(), Foreground: LauncherForeground),
        5 => new("sevo", SevoPath.Trim()),
        _ => new("launcher", Foreground: LauncherForeground),
    };

    public WindowsStartup? ForDaily() => Selected.Id switch
    {
        0 => null,
        1 => new("running", LoginPlatform: LoginPlatform.Id),
        3 => new("entry", WindowsEntry.Trim(), Foreground: LauncherForeground, Restart: WindowsRestart,
                 Close: WindowsClose, LoginPlatform: LoginPlatform.Id),
        _ => ForTitle() with { Restart = WindowsRestart, Close = WindowsClose, LoginPlatform = LoginPlatform.Id },
    };
}
