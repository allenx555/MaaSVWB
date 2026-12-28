using System.ComponentModel;
using System.Windows.Input;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class MainWindowViewModel
{
    private readonly Task _discovery;
    private CancellationTokenSource? _discovering;
    private bool _cancelStartup, _startupHandled;
    private readonly string _initialSerial;
    private readonly int _initialPlatform;
    private bool _loginStartup, _loginChanged, _oldLoginPath;
    private string _loginHint = "";
    public string LoginHint { get => _loginHint; private set => SetProperty(ref _loginHint, value); }
    private string _shortcutStatus = "", _noticeStatus = "";
    public DesktopPreferences Preferences { get; }
    public MaintenanceViewModel Maintenance { get; }
    public WindowLayout? Layout { get; }
    public bool StandardProfile => !_windowsProfile;
    public bool LoginStartup
    {
        get => _loginStartup;
        set { if (SetProperty(ref _loginStartup, value)) _loginChanged = true; }
    }
    public string ShortcutStatus { get => _shortcutStatus; set => SetProperty(ref _shortcutStatus, value); }
    public string NoticeStatus { get => _noticeStatus; private set => SetProperty(ref _noticeStatus, value); }
    public RelayCommand TestNotification { get; }
    public event Action? PreferencesSaved;
    public event Action? ResetLayoutRequested;
    public RelayCommand ResetLayout { get; }

    private void ApplySettings()
    {
        try
        {
            DesktopShortcuts.Parse(Preferences);
            if (StandardProfile && Preferences.RunDailyOnLaunch)
            {
                if (!Daily.HasSelection || Daily.InvalidEmulator || !WindowsHd && string.IsNullOrWhiteSpace(DeviceSerial))
                    throw new InvalidOperationException("启用自动执行前，请选择日常任务并确认设备设置。");
                Daily.SelectionChanged();
                if (Daily.HasHint) throw new InvalidOperationException(Daily.Hint);
            }
            SaveSettings(savePreferences: true);
            PreferencesSaved?.Invoke();
            if (StandardProfile && (_loginChanged || _oldLoginPath))
            {
                try
                {
                    DesktopStartup.SetRegistered(LoginStartup);
                    _loginChanged = _oldLoginPath = false;
                    LoginHint = "";
                }
                catch (Exception error)
                {
                    LoginHint = $"登录启动项保存失败，{error.Message}";
                    StatusText = $"其他设置已保存。{LoginHint}";
                }
            }
        }
        catch (Exception error)
        {
            StatusText = $"设置保存失败，{error.Message}";
            if (error is FormatException) ShortcutStatus = error.Message;
        }
    }

    public void SaveLayout(WindowLayout? layout)
    {
        try
        {
            SettingsStore.SaveLayout(layout, _windowsProfile);
        }
        catch (Exception error) { StatusText = $"窗口布局保存失败，{error.Message}"; }
    }

    public async Task RunOnLaunchAsync()
    {
        if (_startupHandled) return;
        _startupHandled = true;
        var original = Daily;
        await _discovery;
        if (_cancelStartup || IsBusy || original != Daily || _windowsProfile || !Preferences.RunDailyOnLaunch) return;
        // Startup must never acquire a different device via the interactive single-device fallback.
        if (_initialPlatform != PlatformIndex || !WindowsHd && (string.IsNullOrWhiteSpace(_initialSerial)
                || DeviceSerial != _initialSerial) || !Daily.RestoredList || !Daily.HasSelection || Daily.InvalidEmulator)
        {
            StatusText = "启动后未执行日常，请核对已保存的设备和任务列表。";
            AppendLog(StatusText);
            return;
        }
        Daily.Start.Execute(null);
    }

    public async Task StopAndWaitAsync()
    {
        CancelDiscovery();
        if (!IsBusy) return;
        await _automation.StopAsync();
        // Wait for the UI continuation to commit the terminal state and history.
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        while (IsBusy) await Task.Delay(40, timeout.Token);
    }

    private void CancelDiscovery()
    {
        _cancelStartup = true;
        _discovering?.Cancel();
    }

    public ICommand? StartForTab(int tab) => tab switch
    {
        0 => Daily.Start, 1 => Puzzle.RunCommand, 2 => Tutorial.RunCommand,
        3 => DungeonRunCommand, 4 => Tracker.StartCommand, _ => null
    };

    private void NotifyTask(string? category, bool success)
    {
        if (!Preferences.ShouldNotify(success)) return;
        var name = category switch
        {
            "daily" => "日常", "puzzle" => "盘面解密", "tutorial" => "对战教程",
            "dungeon" => "地城试炼", "tracker" => "记牌器", _ => "任务"
        };
        SendNotification(name + (success ? "已完成" : "未全部完成，请查看运行结果。"));
    }

    private void SendNotification(string message)
    {
        try
        {
            DesktopNotification.Show(message);
            NoticeStatus = "已请求发送 Windows 通知";
        }
        catch (Exception error) when (error is Win32Exception or IOException or InvalidOperationException)
        {
            NoticeStatus = $"通知请求失败，{error.Message}";
            AppendLog(NoticeStatus);
        }
    }
}
