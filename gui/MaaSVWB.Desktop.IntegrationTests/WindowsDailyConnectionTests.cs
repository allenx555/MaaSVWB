using System.Diagnostics;
using System.Text.Json;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static Task WindowsDailyConnection()
    {
        var previous = SettingsStore.SettingsPath;
        var context = SynchronizationContext.Current;
        try
        {
            SynchronizationContext.SetSynchronizationContext(new AvaloniaSynchronizationContext());
            foreach (var mode in new[] { "windows-single", "windows-cold", "windows-many", "windows-stop",
                "windows-manual", "windows-stop-after", "windows-unverified", "windows-input-denied",
                "windows-steam-hdr", "windows-epic-hdr" })
                Run(mode);
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(context);
            SettingsStore.SettingsPath = previous;
        }
        return Task.CompletedTask;

        static void Run(string mode)
        {
            using var fixture = new Fixture(mode);
            var catalog = Directory.CreateDirectory(Path.Combine(fixture.Root, "catalog"));
            foreach (var file in new[] { "automation_tasks.json", "puzzle_catalog.json" })
                File.Copy(Path.Combine(_source, "assets", "catalog", file), Path.Combine(catalog.FullName, file));
            // Use the standard profile so elevated test hosts cannot replace the fixture with the real Runner.
            SettingsStore.SettingsPath = Path.Combine(fixture.Root, "profile", "settings.json");
            SettingsStore.Save(new FrontendSettings
            {
                ProjectRoot = fixture.Root, PythonPath = _python, AdbPath = Path.Combine(fixture.Root, "unused.exe"),
                WindowsHd = !mode.EndsWith("-hdr"), Steam = mode == "windows-steam-hdr", Epic = mode == "windows-epic-hdr",
                WindowsStartupIndex = mode == "windows-manual" ? 0 : 2, WindowsLoginPlatform = "ios",
                WindowsStartMuMu = mode == "windows-cold" ? true : null,
                MuMuCli = Path.Combine(fixture.Root, "模拟器 目录", "mumu-cli.exe"), MuMuIndex = "0"
            });
            using var model = new MainWindowViewModel(launchOnOpen: true);
            Check(model.ProjectRoot == fixture.Root && model.PythonPath == _python && model.WindowsHd &&
                model.Windows.Count == 0 && model.SelectedWindow is null, "Expected an empty Windows fixture");
            var stopId = 0;
            var registrations = 0;
            using var keys = new DesktopShortcuts(action =>
            {
                Check(action == ShortcutAction.Stop, "Foreground hotkey did not dispatch Stop");
                model.StopCommand.Execute(null);
            }, (id, _, _) => { registrations++; stopId = id; return true; }, _ => stopId = 0);
            model.ApplyShortcuts(keys);

            void PumpUntil(Func<bool> complete)
            {
                var timer = Stopwatch.StartNew();
                while (!complete())
                {
                    Dispatcher.UIThread.RunJobs();
                    if (timer.ElapsedMilliseconds > 12000)
                        throw new TimeoutException($"{mode}: {model.StatusText} {model.LogText}");
                    Thread.Sleep(10);
                }
            }

            var window = new GameWindow(0x12345, 234);
            if (mode == "windows-input-denied")
            {
                foreach (var target in new GameWindow?[] { null, window })
                {
                    if (target is not null) model.Windows.Add(target);
                    model.SelectedWindow = target;
                    var probe = model.TestConnectionCommand.ExecuteAsync(null);
                    PumpUntil(() => probe.IsCompleted);
                    probe.GetAwaiter().GetResult();
                    Dispatcher.UIThread.RunJobs();
                    const string prompt = "请以管理员身份重启助手";
                    Check(!model.ConnectionVerified && !model.IsBusy && registrations == 0 &&
                        model.Activity.LastRequest == ("probe", "blocked") && model.ConnectionStatus.Contains(prompt)
                        && model.StatusText.Contains(prompt) && model.LogText.Contains(prompt)
                        && !model.LogText.Contains("测试通过"), $"Permission failure lost: {model.StatusText} {model.LogText}");
                }
                return;
            }
            if (mode.EndsWith("-hdr"))
            {
                var store = mode == "windows-epic-hdr" ? RunnerPlatform.Epic : RunnerPlatform.Steam;
                Check(model.International && model.Daily.Platform == store && model.Startup.Platform == store && !model.NetEaseHd && !model.Daily.HasSelection
                    && model.Startup.ForDaily() is null, $"{store} did not restore its own client policy");
                model.Windows.Add(window);
                model.SelectedWindow = window;
                var probe = model.TestConnectionCommand.ExecuteAsync(null);
                PumpUntil(() => probe.IsCompleted);
                probe.GetAwaiter().GetResult();
                Check(registrations == 0, "Read-only probe took over the keyboard");
                Dispatcher.UIThread.RunJobs();
                Check(!model.ConnectionVerified && !model.IsBusy && model.Activity.LastHdr == HdrCheck.Enabled
                    && model.Activity.LastRequest == ("probe", "blocked") && model.StatusText.Contains("关闭游戏的自动 HDR")
                    && model.LogText.Contains("[警告]") && model.LogText.Contains("已停止任务"),
                    $"{store} HDR did not block the connection: {model.StatusText} {model.LogText}");
                Check(SettingsStore.Load().SelectedPlatform == store && !SettingsStore.Load().WindowsHd,
                    $"Probe changed the {store} selection");
                return;
            }
            if (mode == "windows-manual")
            {
                // The only client reopened before Start and will disappear again before the last refresh.
                model.Windows.Add(new GameWindow(window.Handle, 123));
                model.SelectedWindow = model.Windows.Single();
            }
            var connected = false;
            model.PropertyChanged += (_, change) =>
            {
                if (change.PropertyName == nameof(model.ConnectionVerified) && model.ConnectionVerified)
                    connected = model.Daily.Heading == "测试窗口已连接" && model.SelectedWindow == window;
            };
            var run = model.Daily.Start.ExecuteAsync(null);
            Check(model.ForegroundTask && stopId != 0 && model.ForegroundStopLabel.Contains("F11"),
                "Global stop was unavailable at the start of discovery");
            var shortcut = stopId;
            if (mode is "windows-stop" or "windows-stop-after")
            {
                PumpUntil(() => run.IsCompleted || model.LogText.Contains("等待停止窗口查找"));
                Check(!run.IsCompleted && model.IsBusy, "Discovery ended before Stop");
                if (mode == "windows-stop") Check(keys.DispatchHotkey(shortcut), "Foreground Stop was not handled");
                else model.Daily.Stop.Execute(null);
            }
            PumpUntil(() => run.IsCompleted);
            run.GetAwaiter().GetResult();
            Check(!model.IsBusy && model.Daily.Idle, $"{mode} left the desktop busy");
            Check(!model.ForegroundTask && registrations == 1 && stopId == 0 && !keys.DispatchHotkey(shortcut),
                $"{mode} leaked the foreground stop shortcut");
            var trace = Path.Combine(fixture.Root, "windows-calls.jsonl");
            var calls = File.ReadLines(trace)
                .Select(line => JsonSerializer.Deserialize<JsonElement>(line)).ToArray();
            Check(calls[0].GetProperty("list_windows").GetBoolean(), $"{mode} skipped discovery");
            if (mode is "windows-many" or "windows-stop")
            {
                Check(calls.Length == 1 && model.SelectedWindow is null && !model.ConnectionVerified,
                    $"{mode} selected or started a client");
                if (mode == "windows-stop")
                {
                    Check(model.Daily.History.Single().State == "cancelled", model.StatusText);
                    return;
                }
                Check(model.Windows.Count == 2 && model.StatusText.Contains("选择"), model.StatusText);
                model.SelectedWindow = model.Windows.Single(w => w != window);
                for (var attempt = 0; attempt < 2; attempt++)
                {
                    var retry = model.Daily.Start.ExecuteAsync(null);
                    PumpUntil(() => retry.IsCompleted);
                    retry.GetAwaiter().GetResult();
                    Check(model.Windows.Single() == window && model.SelectedWindow is null &&
                        !model.ConnectionVerified && model.StatusText.Contains("选择"),
                        "A repeated Start selected the other client after the chosen window disappeared");
                }
                Check(File.ReadLines(trace).Count() == 3, "A daily command reached an unselected client");
                return;
            }

            Check(calls.Length == 3 && calls[2].GetProperty("list_windows").GetBoolean(),
                $"{mode} expected discovery, daily, then refresh");
            var daily = calls[1];
            Check(daily.GetProperty("execute").GetBoolean() && daily.GetProperty("task").GetString() == "daily",
                "Expected the daily command");
            Check(mode == "windows-manual" ? daily.GetProperty("windows_start").ValueKind == JsonValueKind.Null
                : daily.GetProperty("windows_start").GetString() == (mode == "windows-cold" ? "mumu" : "launcher")
                && daily.GetProperty("windows_login_platform").GetString() == "ios", "Lost startup route or platform");
            Check((mode == "windows-cold"
                    ? daily.GetProperty("windows_entry").GetString() == Path.Combine(fixture.Root, "模拟器 目录", "mumu-cli.exe")
                        && daily.GetProperty("mumu_index").GetInt32() == 0
                    : !daily.TryGetProperty("windows_entry", out _) && !daily.TryGetProperty("mumu_index", out _)) &&
                !daily.GetProperty("detect_mumu").GetBoolean() && !daily.GetProperty("auto_start").GetBoolean(),
                "Wrong HD MuMu override or Android flags");
            var hwnd = daily.GetProperty("hwnd");
            var pid = daily.GetProperty("window_pid");
            Check(mode == "windows-cold" ? hwnd.ValueKind == JsonValueKind.Null && pid.ValueKind == JsonValueKind.Null
                : hwnd.GetInt64() == window.Handle && pid.GetInt32() == window.Pid, $"{mode} passed the wrong target");
            Check(model.Daily.History.Single().State == "succeeded" && model.StatusText == "所选项目已完成",
                $"{mode} changed the completed daily result: {model.StatusText} {model.LogText}");
            Check(connected == (mode != "windows-unverified"), $"{mode} did not respect the connected event");
            Check(model.ConnectionVerified == (mode is "windows-single" or "windows-cold"),
                $"{mode} displayed the wrong verification state: {model.ConnectionStatus}");
            Check(mode == "windows-manual" ? model.SelectedWindow is null && model.Windows.Count == 0
                : model.SelectedWindow == window && model.Windows.Single() == window,
                $"{mode} left an incorrect selection after daily");
        }
    }
}
