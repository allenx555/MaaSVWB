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
            var launch = desktop.Args?.Contains("--start-game") == true;
            var viewModel = new MainWindowViewModel(DesktopStartup.WindowsProfile(desktop.Args ?? []), launch,
                elevated: WindowsHdAdmin.IsElevated());
            var preferences = viewModel.Preferences;
            AppearanceService.Apply(preferences.ThemeName, preferences.AccentName);
            var window = new MainWindow
            {
                DataContext = viewModel,
            };
            desktop.MainWindow = window;
            window.Configure(viewModel);
            Program.Instance?.Listen(() => Dispatcher.UIThread.Post(window.Restore));
            // Restoring from the tray raises Opened again. Activation must never re-run a task.
            window.Opened += FirstOpen;
            async void FirstOpen(object? sender, EventArgs e)
            {
                window.Opened -= FirstOpen;
                if (launch)
                    await viewModel.LaunchWindowsAsync(new("launcher",
                        Foreground: desktop.Args?.Contains("--launcher-foreground") == true));
                else if (DesktopStartup.ShouldRunDaily(desktop.Args, preferences, viewModel.StandardProfile))
                    await viewModel.RunOnLaunchAsync();
            }
            viewModel.ExitRequested += window.ExitAfterRun;
            desktop.Exit += (_, _) => viewModel.Dispose();
        }

        base.OnFrameworkInitializationCompleted();
    }
}
