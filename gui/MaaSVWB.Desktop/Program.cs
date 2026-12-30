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
        bool admin = args.Contains("--windows-admin"), child = args.Contains("--require-admin");
        bool launch = args.Contains("--start-game"), foreground = args.Contains("--launcher-foreground");
        var profile = admin || args.Contains("--windows");
        var settings = SettingsStore.ReadStored(profile);
        try
        {
            var elevated = WindowsHdAdmin.IsElevated();
            if (profile)
            {
                if ((child && admin) || (foreground && !launch) ||
                    args.Any(arg => arg is not ("--windows" or "--windows-admin" or "--require-admin"
                        or "--start-game" or "--launcher-foreground"))) return 2;
                if (child && !elevated) return 740;
                if (admin && WindowsHdAdmin.ShowExisting()) return launch ? 183 : 0;
                if (admin && !elevated) return WindowsHdAdmin.Request(launch, foreground);
                args = launch ? (foreground ? ["--windows", "--start-game", "--launcher-foreground"]
                    : ["--windows", "--start-game"]) : ["--windows"];
            }
            else
            {
                var exit = DesktopStartup.PrepareMainWindow(args, settings, elevated,
                    () => WindowsHdAdmin.ShowExisting(windowsProfile: false),
                    () => WindowsHdAdmin.Request(windowsProfile: false));
                if (exit.HasValue) return exit.Value;
            }
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or InvalidOperationException
            or System.ComponentModel.Win32Exception)
        {
            Console.Error.WriteLine(e.Message);
            return 1;
        }
        if (settings.Preferences.SingleInstance)
        {
            Instance = new DesktopInstance(profile);
            if (!Instance.IsFirst)
            {
                Instance.Dispose();
                return launch ? 183 : 0;
            }
        }
        try { return BuildAvaloniaApp().StartWithClassicDesktopLifetime(args); }
        finally { Instance?.Dispose(); }
    }

    public static AppBuilder BuildAvaloniaApp() => AppBuilder
        .Configure<App>()
        .UseWin32()
        .UseSkia()
        .WithInterFont()
        .LogToTrace();
}
