using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed record WindowsStartupChoice(int Id, string Title, string Description);

public sealed class WindowsStartupViewModel : ViewModelBase
{
    // The ID is stored in settings.json. Display order must never change a saved route.
    public IReadOnlyList<WindowsStartupChoice> Options { get; } =
    [
        new(2, "官方启动器", "接管已打开的启动器"),
        new(4, "MuMu", "通过指定实例启动"),
        new(5, "SEVO", "第三方独立启动"),
        new(0, "只连接当前画面", "默认 · 手动进入游戏"),
        new(1, "已打开的游戏", "从标题页进入日常"),
        new(3, "本机入口", "快捷方式或程序"),
    ];

    private WindowsStartupChoice _selected;
    public WindowsStartupChoice Selected
    {
        get => _selected;
        set
        {
            if (value is null || !SetProperty(ref _selected, value)) return;
            OnPropertyChanged(nameof(UsesLocalEntry));
            OnPropertyChanged(nameof(UsesMuMu));
            OnPropertyChanged(nameof(UsesSevo));
            OnPropertyChanged(nameof(CanLaunchGame));
            OnPropertyChanged(nameof(TitleButton));
            OnPropertyChanged(nameof(TitleHint));
        }
    }

    public bool UsesLocalEntry => Selected.Id == 3;
    public bool UsesMuMu => Selected.Id == 4;
    public bool UsesSevo => Selected.Id == 5;
    public bool CanLaunchGame => Selected.Id >= 2;
    public string WindowsEntry { get; set; }
    public string SevoPath { get; set; }
    public string MuMuCli { get; set; }
    public string MuMuIndex { get; set; }
    public bool LauncherForeground { get; set; }
    public bool WindowsRestart { get; set; }
    public bool WindowsClose { get; set; }

    public string TitleButton => UsesMuMu ? "通过 MuMu 启动到标题页"
        : UsesSevo ? "通过 SEVO 启动到标题页" : "只启动到标题页";
    public string TitleHint => UsesMuMu ? "没有游戏和官方启动器时会调用指定的 MuMu 实例，可能切换该实例的安卓前台。"
        : UsesSevo ? "没有游戏窗口时调用 SEVO，不操作官方启动器或 MuMu。"
        : "请先打开官方启动器。助手只接管已有游戏或官方启动器，不调用 MuMu 或本机快捷方式。";

    public WindowsStartupViewModel(FrontendSettings settings)
    {
        _selected = Options.FirstOrDefault(option => option.Id == settings.WindowsStartupIndex)
            ?? Options.Single(option => option.Id == 0);
        WindowsEntry = settings.WindowsEntry;
        SevoPath = settings.SevoPath;
        MuMuCli = settings.MuMuCli;
        MuMuIndex = settings.MuMuIndex;
        LauncherForeground = settings.LauncherForeground;
        WindowsRestart = settings.WindowsRestart;
        WindowsClose = settings.WindowsClose;
    }

    public void SaveTo(FrontendSettings settings)
    {
        settings.WindowsStartupIndex = Selected.Id;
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
        4 => new("mumu", MuMuCli.Trim(), MuMuIndex, Foreground: LauncherForeground),
        5 => new("sevo", SevoPath.Trim()),
        _ => new("launcher", Foreground: LauncherForeground),
    };

    public WindowsStartup? ForDaily() => Selected.Id switch
    {
        0 => null,
        1 => new("running"),
        3 => new("entry", WindowsEntry.Trim(), Foreground: LauncherForeground, Restart: WindowsRestart, Close: WindowsClose),
        _ => ForTitle() with { Restart = WindowsRestart, Close = WindowsClose },
    };
}
