using System.ComponentModel;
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
    private DesktopShortcuts? _shortcuts;
    private bool _foregroundTask;
    private string _foregroundStopLabel = Tr("tracker.stop");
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

    public bool ForegroundTask
    {
        get => _foregroundTask;
        private set { if (SetProperty(ref _foregroundTask, value)) UpdateForegroundStop(); }
    }
    public string ForegroundStopLabel
    {
        get => _foregroundStopLabel;
        private set => SetProperty(ref _foregroundStopLabel, value);
    }

    internal void ApplyShortcuts(DesktopShortcuts shortcuts)
    {
        ShortcutStatus = shortcuts.Apply(Preferences);
        _shortcuts = shortcuts;
        if (ForegroundTask) UpdateForegroundStop();
    }

    private void UpdateForegroundStop()
    {
        if (_shortcuts is null) return;
        var (key, message) = _shortcuts.SetForegroundStop(ForegroundTask);
        ForegroundStopLabel = key == null ? Tr("tracker.stop") : Tr("mainWindow.stopWithKey", key);
        if (ForegroundTask) AppendLog(message);
    }

    private void ApplySettings()
    {
        try
        {
            DesktopShortcuts.Parse(Preferences);
            if (StandardProfile && Preferences.RunDailyOnLaunch)
            {
                if (!Daily.HasSelection || Daily.InvalidEmulator || !WindowsHd && string.IsNullOrWhiteSpace(DeviceSerial))
                    throw new InvalidOperationException(Tr("desktopOptions.selectDailyTasksConfirmDeviceSettings"));
                Daily.SelectionChanged();
                if (Daily.HasHint) throw new InvalidOperationException(Daily.Hint);
            }
            SaveSettings(savePreferences: true);
            SettingsStore.SaveLanguages(Language);
            Maintenance.ApplySavedCleanup();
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
                    LoginHint = Tr("desktopOptions.couldNotSaveSignStartup", error.Message);
                    StatusText = Tr("desktopOptions.otherSettingsSaved", LoginHint);
                }
            }
        }
        catch (Exception error)
        {
            StatusText = Tr("desktopOptions.couldNotSaveSettings", error.Message);
            if (error is FormatException) ShortcutStatus = error.Message;
        }
    }

    public void SaveLayout(WindowLayout? layout)
    {
        try
        {
            SettingsStore.SaveLayout(layout, _windowsProfile);
        }
        catch (Exception error) { StatusText = Tr("desktopOptions.couldNotSaveWindowLayout", error.Message); }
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
            StatusText = Tr("desktopOptions.dailyTasksDidNotStartCheck");
            AppendLog(StatusText);
            return;
        }
        Daily.Start.Execute(null);
    }

    public async Task StopAndWaitAsync()
    {
        await RequestStopAsync();
        if (!IsBusy) return;
        // Wait for the UI continuation to commit the terminal state and history.
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        while (IsBusy) await Task.Delay(40, timeout.Token);
    }

    private void CancelDiscovery()
    {
        _cancelStartup = true;
        _discovering?.Cancel();
    }

    private void NotifyTask(string? category, bool success)
    {
        if (!Preferences.ShouldNotify(success)) return;
        var name = category switch
        {
            "daily" => Tr("mainWindow.daily"), "puzzle" => Tr("desktopOptions.puzzles"), "tutorial" => Tr("desktopOptions.battleTutorials"),
            "dungeon" => Tr("catalog.dungeon_once.label"), "tracker" => Tr("mainWindow.tracker"), _ => Tr("common.task")
        };
        SendNotification(Tr(success ? "notice.completed" : "notice.incomplete", name));
    }

    private void SendNotification(string message)
    {
        try
        {
            DesktopNotification.Show(message);
            NoticeStatus = Tr("desktopOptions.requestedWindowsNotification");
        }
        catch (Exception error) when (error is Win32Exception or IOException or InvalidOperationException)
        {
            NoticeStatus = Tr("desktopOptions.notificationFailed", error.Message);
            AppendLog(NoticeStatus);
        }
    }
}
