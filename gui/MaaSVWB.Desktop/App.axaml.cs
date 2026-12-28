using Avalonia;
using Avalonia.Controls.ApplicationLifetimes;
using Avalonia.Markup.Xaml;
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
            var viewModel = new MainWindowViewModel(desktop.Args?.Contains("--windows") == true, launch);
            desktop.MainWindow = new MainWindow
            {
                DataContext = viewModel,
            };
            if (launch)
                desktop.MainWindow.Opened += async (_, _) =>
                    await viewModel.LaunchWindowsAsync(new("launcher",
                        Foreground: desktop.Args?.Contains("--launcher-foreground") == true));
            viewModel.ExitRequested += () => desktop.Shutdown();
            desktop.Exit += (_, _) => viewModel.Dispose();
        }

        base.OnFrameworkInitializationCompleted();
    }
}
