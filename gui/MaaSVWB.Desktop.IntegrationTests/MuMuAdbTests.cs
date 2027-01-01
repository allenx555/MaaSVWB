using System.Diagnostics;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static Task MuMuAdbDiscovery()
    {
        using var fixture = new Fixture("normal");
        string Touch(string root, string relative)
        {
            var file = Path.Combine(root, relative);
            Directory.CreateDirectory(Path.GetDirectoryName(file)!);
            File.WriteAllText(file, "fixture");
            return file;
        }

        var programs = Path.Combine(fixture.Root, "Program Files");
        var old = Path.Combine(programs, "Netease", "MuMuPlayer-12.0");
        var oldAdb = Touch(old, @"nx_device\12.0\shell\adb.exe");
        var custom = Path.Combine(fixture.Root, "自定义 目录", "Netease", "MuMu");
        var player = Touch(custom, @"nx_device\15.0\shell\MuMuNxDevice.exe");
        var active = Touch(custom, @"nx_device\15.0\shell\adb.exe");
        Touch(custom, @"nx_device\9.0\shell\adb.exe");
        Touch(custom, @"nx_device\backup\shell\adb.exe");
        Check(MuMuAdbLocator.Find([], [], [programs], true) == oldAdb, "Lost the MuMu 12 default");
        Check(MuMuAdbLocator.Find([player], [old], [], false) == active,
            "A running custom MuMu 15 installation lost to an inactive installation");
        Check(MuMuAdbLocator.Find([], [custom + "\\"], [programs], true) == active,
            "A registered custom installation was not resolved by numeric engine version");
        Check(MuMuAdbLocator.Find([player], [], [], true) == "adb",
            "An unregistered process selected an executable for an elevated session");
        var newer = Touch(custom, @"nx_device\15.1.2\shell\adb.exe");
        Check(MuMuAdbLocator.Find([player], [custom], [], true) == active &&
            MuMuAdbLocator.Find([], [custom], [], false) == newer, "Wrong active or offline engine");
        var shared = Touch(custom, @"nx_main\adb.exe");
        Check(MuMuAdbLocator.Find([player, player], [custom], [], true) == shared &&
            MuMuAdbLocator.Find([], [custom], [], false) == shared, "Shared MuMu ADB did not take precedence");
        var legacy = Path.Combine(programs, "Netease", "MuMu");
        var legacyPlayer = Touch(legacy, @"shell\MuMuPlayer.exe");
        var server = Touch(legacy, @"vmonitor\bin\adb_server.exe");
        Check(MuMuAdbLocator.Find([legacyPlayer], [], [programs], true) == server, "Lost legacy MuMu ADB");
        Check(MuMuAdbLocator.Find([], [@"\\server\MuMu", "relative", Path.Combine(custom, "..", "MuMu"),
            Path.Combine(fixture.Root, "gone")], [], false) == "adb", "Unsafe or missing paths prevented PATH fallback");
        return Task.CompletedTask;
    }

    private static Task AdbRefresh()
    {
        using var fixture = new Fixture("normal");
        var catalog = Directory.CreateDirectory(Path.Combine(fixture.Root, "catalog"));
        foreach (var file in new[] { "automation_tasks.json", "puzzle_catalog.json" })
            File.Copy(Path.Combine(_source, "assets", "catalog", file), Path.Combine(catalog.FullName, file));
        var previous = SettingsStore.SettingsPath;
        var context = SynchronizationContext.Current;
        try
        {
            SynchronizationContext.SetSynchronizationContext(new AvaloniaSynchronizationContext());
            SettingsStore.SettingsPath = Path.Combine(fixture.Root, "profile", "settings.json");
            const string serial = "127.0.0.1:5555";
            SettingsStore.Save(new FrontendSettings { ProjectRoot = fixture.Root, PythonPath = _python,
                AdbPath = "adb", DeviceSerial = serial });
            // Only our integration host answers "devices -l". Never run the machine's ADB.
            var stub = Path.Combine(AppContext.BaseDirectory, "MaaSVWB.Desktop.IntegrationTests.exe");
            var calls = 0;
            using var model = new MainWindowViewModel(launchOnOpen: true)
            {
                LocateAdb = () => { calls++; return stub; }
            };
            Check(model.ProjectRoot == fixture.Root && model.PythonPath == _python, "Expected fixture Runner");
            void Run(AsyncCommand command)
            {
                var operation = command.ExecuteAsync(null);
                var timer = Stopwatch.StartNew();
                while (!operation.IsCompleted)
                {
                    if (timer.ElapsedMilliseconds > 10000) throw new TimeoutException(model.StatusText);
                    Dispatcher.UIThread.RunJobs();
                    Thread.Sleep(10);
                }
                operation.GetAwaiter().GetResult();
            }
            Run(model.RefreshDevicesCommand);
            Check(calls == 1 && model.AdbPath == stub && model.SelectedDevice == serial && !model.ConnectionVerified,
                $"Old PATH fallback bypassed discovery or implied a successful probe: {model.StatusText}");
            Run(model.TestConnectionCommand);
            using var arguments = fixture.Arguments();
            Check(SettingsStore.ReadStored().AdbPath == "" && arguments.RootElement.GetProperty("adb").GetString() == stub,
                "Auto-detected path did not reach the Runner or was saved as an override");
            Run(model.RefreshDevicesCommand);
            Check(calls == 2, "Refresh did not search again");
            var manual = Path.Combine(fixture.Root, "另一个模拟器", "adb.exe");
            model.AdbPath = manual;
            Run(model.RefreshDevicesCommand);
            Check(model.StatusText.Contains("未找到 ADB") && model.SelectedDevice is null && model.DeviceSerial == serial,
                "A failed refresh kept the old device online, lost its serial or hid the ADB error");
            Run(model.TestConnectionCommand);
            Check(calls == 2 && SettingsStore.ReadStored().AdbPath == manual,
                "A missing manual path was silently replaced");
            model.AdbPath = "";
            Run(model.RefreshDevicesCommand);
            Check(calls == 3 && model.AdbPath == stub && model.SelectedDevice == serial,
                "Clearing the path did not re-enable discovery");
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(context);
            SettingsStore.SettingsPath = previous;
        }
        return Task.CompletedTask;
    }
}
