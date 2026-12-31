using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
using Avalonia.Threading;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using MaaSVWB.Desktop.Views;

namespace MaaSVWB.Desktop;

public partial class App : Application
{
    public override void Initialize() => AvaloniaXamlLoader.Load(this);

    public override void OnFrameworkInitializationCompleted()
    {
        if (ApplicationLifetime is IClassicDesktopStyleApplicationLifetime desktop)
        {
            var notice = UpdateNotice.Take(desktop.Args ?? [], AppContext.BaseDirectory);
            var launch = desktop.Args?.Contains("--start-game") == true;
            var restarting = Program.Instance?.RestartPending == true;
            var viewModel = new MainWindowViewModel(DesktopStartup.WindowsProfile(desktop.Args ?? []), launch || restarting,
                elevated: WindowsHdAdmin.IsElevated());
            var preferences = viewModel.Preferences;
            AppearanceService.Apply(preferences.ThemeName, preferences.AccentName);
            var window = new MainWindow();
            // Finish loading the local runtime, catalogs and window before asking the old desktop
            // to exit. Device discovery and all interactive services still require the mutex.
            if (restarting && !Program.Instance!.TakeOver())
            {
                viewModel.Dispose();
                Dispatcher.UIThread.Post(() => desktop.Shutdown(1));
                base.OnFrameworkInitializationCompleted();
                return;
            }
            window.DataContext = viewModel;
            desktop.MainWindow = window;
            window.Configure(viewModel);
            Program.Instance?.Listen(() => Dispatcher.UIThread.Post(window.Restore));
            // Restoring from the tray raises Opened again. Activation must never re-run a task.
            window.Opened += FirstOpen;
            async void FirstOpen(object? sender, EventArgs e)
            {
                window.Opened -= FirstOpen;
                if (notice != null)
                    await window.ShowUpdateNoticeAsync(notice);
                else if (launch)
                    await viewModel.LaunchWindowsAsync(new("launcher",
                        Foreground: desktop.Args?.Contains("--launcher-foreground") == true));
                else if (restarting)
                    await viewModel.RefreshDevicesCommand.ExecuteAsync(null);
                else if (DesktopStartup.ShouldRunDaily(desktop.Args, preferences, viewModel.StandardProfile))
                    await viewModel.RunOnLaunchAsync();
            }
            viewModel.ExitRequested += window.ExitAfterRun;
            desktop.Exit += (_, _) => viewModel.Dispose();
        }

        base.OnFrameworkInitializationCompleted();
    }
}
