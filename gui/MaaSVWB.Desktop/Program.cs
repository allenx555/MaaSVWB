using Avalonia;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop;

internal static class Program
{
    [STAThread]
    public static int Main(string[] args)
    {
        bool admin = args.Contains("--windows-admin"), child = args.Contains("--require-admin");
        bool launch = args.Contains("--start-game"), foreground = args.Contains("--launcher-foreground");
        if (admin || child || launch || foreground)
        {
            if ((!admin && !args.Contains("--windows")) || (child && admin) || (foreground && !launch) ||
                args.Any(arg => arg is not ("--windows" or "--windows-admin" or "--require-admin"
                    or "--start-game" or "--launcher-foreground"))) return 2;
            try
            {
                if (child && !WindowsHdAdmin.IsElevated()) return 740;
                if (admin && WindowsHdAdmin.ShowExisting()) return launch ? 183 : 0;
                if (admin && !WindowsHdAdmin.IsElevated()) return WindowsHdAdmin.Request(launch, foreground);
                args = launch ? (foreground ? ["--windows", "--start-game", "--launcher-foreground"]
                    : ["--windows", "--start-game"]) : ["--windows"];
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or InvalidOperationException
                or System.ComponentModel.Win32Exception)
            {
                Console.Error.WriteLine(e.Message);
                return 1;
            }
        }
        return BuildAvaloniaApp().StartWithClassicDesktopLifetime(args);
    }

    public static AppBuilder BuildAvaloniaApp() => AppBuilder
        .Configure<App>()
        .UseWin32()
        .UseSkia()
        .WithInterFont()
        .LogToTrace();
}
