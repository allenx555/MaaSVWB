using System.Windows.Input;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Primitives;
using Avalonia.Layout;
using Avalonia.Media;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class MainWindow : Window
{
    private MainWindowViewModel _model = null!;
    private DesktopShortcuts? _keys;
    private TrayIcon? _tray;
    private WindowLayout? _normal;
    private bool _exiting, _prompting;
    public MainWindow()
    {
        InitializeComponent();
        DeckHubPanel.TrackerRequested += () => WorkspaceTabs.SelectedItem = TrackerTab;
    }

    internal void Configure(MainWindowViewModel model)
    {
        _model = model;
        var prefs = model.Preferences;
        if (prefs.RememberWindow && model.Layout is { } layout &&
            layout.Width is >= 900 and <= 16000 && layout.Height is >= 620 and <= 16000 &&
            Screens.ScreenFromPoint(new PixelPoint(layout.X + 100, layout.Y + 16)) is { } screen)
        {
            var area = screen.WorkingArea;
            WindowStartupLocation = WindowStartupLocation.Manual;
            Width = Math.Max(MinWidth, Math.Min(layout.Width, area.Width / screen.Scaling));
            Height = Math.Max(MinHeight, Math.Min(layout.Height, area.Height / screen.Scaling));
            Position = new(Math.Clamp(layout.X, area.X, Math.Max(area.X, area.Right - (int)(Width * screen.Scaling))),
                Math.Clamp(layout.Y, area.Y, Math.Max(area.Y, area.Bottom - (int)(Height * screen.Scaling))));
            _normal = layout;
            if (layout.Maximized) WindowState = WindowState.Maximized;
        }
        model.ResetLayoutRequested += ResetLayout;
        model.Maintenance.RestartForUpdate = apply =>
        {
            if (_exiting || _prompting || !model.CanRestartForUpdate) return false;
            apply();
            ExitAfterRun();
            return true;
        };
        model.PreferencesSaved += ApplyDesktopSettings;
        prefs.PropertyChanged += (_, e) =>
        {
            if (e.PropertyName is nameof(prefs.Theme) or nameof(prefs.Accent))
                AppearanceService.Apply(prefs.ThemeName, prefs.AccentName);
        };
        Opened += (_, _) =>
        {
            if (_keys != null) return;
            _keys = new(this, HandleShortcut);
            ApplyDesktopSettings();
            RememberNormal();
            _ = model.Maintenance.StartAsync();
            _ = model.Tracker.StartResourcesAsync();
            if (model.Daily.Schedule is { } schedule) _ = schedule.CheckPathsAsync();
        };
        PositionChanged += (_, _) => RememberNormal();
        SizeChanged += (_, _) => RememberNormal();
        Closing += ClosingWindow;
        Closed += (_, _) =>
        {
            _model.CloseControl();
            _keys?.Dispose();
            _tray?.Dispose();
            if (_normal is not null) model.SaveLayout(_normal with { Maximized = WindowState == WindowState.Maximized });
        };
    }

    private void RememberNormal()
    {
        if (IsVisible && WindowState == WindowState.Normal && Bounds.Width >= MinWidth && Bounds.Height >= MinHeight)
            _normal = new(Position.X, Position.Y, Bounds.Width, Bounds.Height, false);
    }

    private void ResetLayout()
    {
        WindowState = WindowState.Normal;
        Width = 1120;
        Height = 760;
        if ((Screens.ScreenFromWindow(this) ?? Screens.Primary) is { } screen)
        {
            var area = screen.WorkingArea;
            Width = Math.Clamp(area.Width / screen.Scaling, MinWidth, Width);
            Height = Math.Clamp(area.Height / screen.Scaling, MinHeight, Height);
            Position = new(area.X + Math.Max(0, (area.Width - (int)(Width * screen.Scaling)) / 2),
                area.Y + Math.Max(0, (area.Height - (int)(Height * screen.Scaling)) / 2));
        }
    }

    private void ApplyDesktopSettings()
    {
        if (_keys is null) return;
        _model.ConfigureControl(() => _exiting || _prompting);
        try { _model.ApplyShortcuts(_keys); }
        catch (FormatException e) { _model.ShortcutStatus = e.Message; }
        if (_model.Preferences.MinimizeToTray && _tray is null)
        {
            var show = new NativeMenuItem(Tr("mainWindow.showApp"));
            var quit = new NativeMenuItem(Tr("mainWindow.exit"));
            show.Click += (_, _) => Restore();
            quit.Click += (_, _) => { Restore(); RequestExit(); };
            _tray = new TrayIcon { Icon = Icon, ToolTipText = _model.WindowTitle,
                Menu = new NativeMenu { show, quit }, IsVisible = true };
            _tray.Clicked += (_, _) => Restore();
        }
        else if (!_model.Preferences.MinimizeToTray)
        {
            _tray?.Dispose();
            _tray = null;
        }
    }

    internal void Restore()
    {
        if (_exiting) return;
        if (!IsVisible) Show();
        if (WindowState == WindowState.Minimized) WindowState = WindowState.Normal;
        Activate();
    }

    private ICommand? CurrentStartCommand => WorkspaceTabs.SelectedContent switch
    {
        DailyView => _model.Daily.Start,
        TaskTabView => _model.SelectedSolutionTask.RunCommand,
        DungeonView => _model.DungeonRunCommand,
        TrackerView => _model.Tracker.StartCommand,
        _ => null
    };

    private void HandleShortcut(ShortcutAction action)
    {
        if (_exiting || _prompting && action != ShortcutAction.Stop) return;
        switch (action)
        {
            case ShortcutAction.Stop:
                if (_model.IsBusy) _model.StopCommand.Execute(null);
                break;
            case ShortcutAction.Start:
                if (!_model.IsBusy && CurrentStartCommand is { } start && start.CanExecute(null))
                    start.Execute(null);
                break;
            case ShortcutAction.Overlay: TrackerPanel.ToggleOverlay(this, _model.Tracker); break;
            case ShortcutAction.Through: _model.Tracker.ClickThrough = !_model.Tracker.ClickThrough; break;
        }
    }

    private void ClosingWindow(object? sender, WindowClosingEventArgs e)
    {
        if (_exiting || e.CloseReason is WindowCloseReason.OSShutdown or WindowCloseReason.ApplicationShutdown) return;
        if (_tray is null && !_model.IsBusy && !_model.Activity.Exporting && !_prompting) return;
        e.Cancel = true;
        if (_prompting) return;
        if (_tray is not null) Hide();
        else Avalonia.Threading.Dispatcher.UIThread.Post(RequestExit);
    }

    internal void ExitAfterRun()
    {
        if (!_prompting && !_model.IsBusy && !_model.Activity.Exporting) { _exiting = true; Close(); }
    }

    private async void RequestExit()
    {
        if (_prompting || _exiting) return;
        _prompting = true;
        try
        {
            if (_model.Activity.Exporting)
            {
                await Ask(Tr("mainWindow.waitLogExportFinishBeforeExiting"), false);
                return;
            }
            if (_model.IsBusy && _model.Preferences.ConfirmExit &&
                !await Ask(Tr("mainWindow.exitingWillStopCurrentTaskStop"), true)) return;
            if (_model.IsBusy) await _model.StopAndWaitAsync().WaitAsync(TimeSpan.FromSeconds(15));
            if (_model.Activity.Exporting || _model.IsBusy) return;
            _exiting = true;
            Close();
        }
        catch (Exception) { await Ask(Tr("mainWindow.stopUnconfirmedAppWillStayOpen"), false); }
        finally { _prompting = false; }
    }

    internal async Task ShowUpdateNoticeAsync(UpdateNotice notice)
    {
        var dialog = new Window { Title = "MaaSVWB 更新公告", Width = 520, SizeToContent = SizeToContent.Height,
            CanResize = false, WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false };
        var page = new Button { Content = "查看发布页", Classes = { "secondary" } };
        var done = new Button { Content = "知道了", IsDefault = true, IsCancel = true, Classes = { "primary" } };
        var error = new TextBlock { Classes = { "hint" }, IsVisible = false };
        page.Click += (_, _) => MaintenanceViewModel.OpenAnnouncement(notice, message =>
        {
            error.Text = message;
            error.IsVisible = true;
        });
        done.Click += (_, _) => dialog.Close();
        dialog.Content = new StackPanel { Margin = new Thickness(22), Spacing = 16, Children =
        {
            new StackPanel { Spacing = 4, Children =
            {
                new TextBlock { Classes = { "sectionTitle" }, Text = "更新完成" },
                new TextBlock { Text = $"{notice.Previous}  →  {notice.Tag}", TextWrapping = TextWrapping.Wrap }
            }},
            new Border { Classes = { "panel" }, Child = new ScrollViewer
            {
                MaxHeight = 300, HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled,
                Content = new SelectableTextBlock { Text = notice.Notes, TextWrapping = TextWrapping.Wrap }
            }},
            error,
            new StackPanel { Spacing = 10, Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right, Children = { page, done } }
        }};
        _prompting = true;
        try { await dialog.ShowDialog(this); }
        finally { _prompting = false; }
    }

    private Task<bool> Ask(string message, bool canQuit)
    {
        var dialog = new Window { Title = Tr("mainWindow.exitMaasvwb"), Width = 388, SizeToContent = SizeToContent.Height,
            CanResize = false, WindowStartupLocation = WindowStartupLocation.CenterOwner, ShowInTaskbar = false };
        var cancel = new Button { Content = canQuit ? Tr("activity.cancel") : Tr("mainWindow.ok"), IsCancel = true, Classes = { "secondary" } };
        var quit = new Button { Content = Tr("mainWindow.stopExit"), IsVisible = canQuit, Classes = { "primary" } };
        cancel.Click += (_, _) => dialog.Close(false);
        quit.Click += (_, _) => dialog.Close(true);
        dialog.Content = new StackPanel { Margin = new Thickness(22), Spacing = 22, Children =
        {
            new TextBlock { Text = message, TextWrapping = TextWrapping.Wrap },
            new StackPanel { Spacing = 10, Orientation = Orientation.Horizontal,
                HorizontalAlignment = HorizontalAlignment.Right, Children = { cancel, quit } }
        }};
        return dialog.ShowDialog<bool>(this);
    }
}
