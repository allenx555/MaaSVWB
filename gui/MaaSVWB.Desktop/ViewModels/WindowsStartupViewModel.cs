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
        new(RunnerPlatform.Android, Tr("windowsStartup.androidBackground"), Tr("windowsStartup.startGameViaAdbOnSelected")),
        new(RunnerPlatform.Windows, Tr("windowsStartup.hdForeground"), Tr("windowsStartup.reuseHdGameOfficialLauncherNeither")),
        new(RunnerPlatform.Steam, Tr("windowsStartup.steamForeground"), Tr("windowsStartup.signSteamSetGameSimplifiedChinese")),
        new(RunnerPlatform.Epic, Tr("windowsStartup.epicForeground"), Tr("windowsStartup.epicHint")),
    ];

    private static readonly WindowsStartupChoice Manual = new(0, Tr("windowsStartup.connectOnly"), Tr("windowsStartup.openGameFirst"));
    private static readonly WindowsStartupChoice Launcher = new(2, Tr("windowsStartup.autoStartHd"), Tr("windowsStartup.useOfficialNeteaseLauncher"));
    private static readonly WindowsStartupChoice Running = new(1, Tr("windowsStartup.openGame"), Tr("windowsStartup.continueFromTitle"));
    public RunnerPlatform Platform { get; }
    public bool International => Platform.IsInternational();
    public IReadOnlyList<WindowsStartupChoice> Options { get; }
    public IReadOnlyList<WindowsLoginPlatformChoice> LoginPlatforms { get; } =
    [
        new("current", Tr("windowsStartup.currentLoginPlatform")),
        new("android", Tr("windowsStartup.officialAndroid")),
        new("ios", Tr("windowsStartup.officialIos")),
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
    public string MuMuSummary => !HasMuMuOverride ? Tr("windowsStartup.detectMumuHdInstanceAutomatically")
        : string.IsNullOrWhiteSpace(MuMuCli) || string.IsNullOrWhiteSpace(MuMuIndex)
            ? Tr("windowsStartup.provideBothProgramPathInstanceId") : Tr("windowsStartup.useMumuInstance", MuMuIndex.Trim());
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

    public string TitleButton => International ? Tr("windowsStartup.storeTitle", Platform) : UseMuMu ? Tr("windowsStartup.launchTitleViaMumu") : Tr("windowsStartup.launchTitleOnly");
    public string TitleHint => International ? Clients[(int)Platform].Description : UseMuMu ? Clients[1].Description
        : Tr("windowsStartup.openHdOfficialNeteaseLauncherApp");

    public WindowsStartupViewModel(FrontendSettings settings, RunnerPlatform platform = RunnerPlatform.Windows)
    {
        Platform = platform;
        UseAutomaticMuMu = new RelayCommand(() => MuMuCli = MuMuIndex = "");
        if (International)
        {
            _lastRoute = new(6, Tr("windowsStartup.viaStore", Platform), Tr("windowsStartup.launchGlobalGameSimplifiedChinese"));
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
