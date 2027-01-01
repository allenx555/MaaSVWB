using Avalonia;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop;

internal static class Program
{
    internal static DesktopInstance? Instance { get; private set; }
    [STAThread]
    public static int Main(string[] args)
    {
        // Release smoke check must run before loading preferences or activating an existing instance.
        if (args is ["--check-runtime"]) return ProjectLocator.CanLocateBundledRuntime() ? 0 : 1;
        I18n.Configure(SettingsStore.LoadLanguages().UiLocale);
        if (args is ["--apply-update"]) return DesktopUpdater.Run();
        try
        {
            try
            {
                var exit = DesktopStartup.Prepare(args, WindowsHdAdmin.IsElevated(),
                    (waitForParent, restart) =>
                    {
                        Instance = new DesktopInstance(waitForParent, restart: restart);
                        return Instance.IsFirst || Instance.RestartPending;
                    },
                    WindowsHdAdmin.Request);
                if (exit.HasValue) return exit.Value;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or InvalidOperationException
                or System.ComponentModel.Win32Exception)
            {
                Console.Error.WriteLine(e.Message);
                return 1;
            }
            return BuildAvaloniaApp().StartWithClassicDesktopLifetime(args);
        }
        finally { Instance?.Dispose(); }
    }

    public static AppBuilder BuildAvaloniaApp() => AppBuilder
        .Configure<App>()
        .UseWin32()
        .UseSkia()
        .WithInterFont()
        .LogToTrace();
}
