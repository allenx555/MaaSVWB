using System.Collections.ObjectModel;
using System.Diagnostics;
using System.IO.Pipes;
using System.Security.Principal;
using System.Text;
using System.Text.Json;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static Task ControlDesktop()
    {
        // Drive the production dispatcher, script, commands and stop marker. Never load the user's settings
        // or run device discovery. The only Runner here is the test child in the temporary project.
        using var fixture = new Fixture("graceful");
        var catalog = Directory.CreateDirectory(Path.Combine(fixture.Root, "catalog"));
        foreach (var file in new[] { "automation_tasks.json", "puzzle_catalog.json" })
            File.Copy(Path.Combine(_source, "assets", "catalog", file), Path.Combine(catalog.FullName, file));
        var previous = SettingsStore.SettingsPath;
        var context = SynchronizationContext.Current;
        try
        {
            SettingsStore.SettingsPath = Path.Combine(fixture.Root, "profile", "settings.json");
            SettingsStore.Save(new FrontendSettings { ProjectRoot = fixture.Root, PythonPath = _python,
                DeviceSerial = "fixture-serial", AdbPath = Path.Combine(fixture.Root, "unused.exe") });
            SynchronizationContext.SetSynchronizationContext(new AvaloniaSynchronizationContext());
            using var model = new MainWindowViewModel(launchOnOpen: true);
            Check(model.ProjectRoot == fixture.Root && model.PythonPath == _python, "Expected fixture Runner");
            model.ConfigureControl(() => false);
            Check(model.ControlStatus.Contains("已开启"), model.ControlStatus);

            void PumpUntil(Func<bool> complete, string step, int timeoutSeconds = 8)
            {
                var timeout = TimeSpan.FromSeconds(timeoutSeconds);
                var timer = Stopwatch.StartNew();
                while (!complete())
                {
                    if (timer.Elapsed >= timeout)
                        throw new TimeoutException($"{step} timed out after {timeoutSeconds}s (GUI: {model.StatusText})");
                    Dispatcher.UIThread.RunJobs();
                    Thread.Sleep(10);
                }
            }
            JsonElement Invoke(params string[] args)
            {
                var start = new ProcessStartInfo("powershell.exe")
                {
                    UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
                    RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8
                };
                foreach (var arg in new[] { "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                    Path.Combine(AppContext.BaseDirectory, "control.ps1"), "-InstanceId", Environment.ProcessId.ToString() }
                    .Concat(args)) start.ArgumentList.Add(arg);
                using var client = Process.Start(start)!;
                var output = client.StandardOutput.ReadToEndAsync();
                var error = client.StandardError.ReadToEndAsync();
                try
                {
                    // Windows PowerShell starts and compiles the pipe helper before the script's own I/O timeouts.
                    PumpUntil(() => client.HasExited && output.IsCompleted && error.IsCompleted,
                        $"control.ps1 {string.Join(' ', args)}", timeoutSeconds: 20);
                }
                finally { if (!client.HasExited) client.Kill(); }
                Check(output.Result.Length > 0, error.Result);
                var result = JsonSerializer.Deserialize<JsonElement>(output.Result);
                Check(result.GetProperty("ok").GetBoolean() == (client.ExitCode == 0), output.Result);
                return result;
            }
            var started = Invoke("start", "daily");
            Check(started.GetProperty("ok").GetBoolean() && model.IsBusy, started.ToString());
            PumpUntil(() => model.Activity.Lines.Any(x => x.Message == "子进程就绪"), "Runner startup");
            using var arguments = fixture.Arguments();
            Check(arguments.RootElement.GetProperty("daily_tasks").GetString() ==
                string.Join(",", model.Daily.Snapshot().Tasks), "Control bypassed the desktop daily selection");
            Check(Invoke("status").GetProperty("task").GetString() == "daily", "Lost running task");
            Check(!Invoke("start", "dungeon").GetProperty("ok").GetBoolean(), "Accepted concurrent job");
            Check(Invoke("logs").GetProperty("lines").EnumerateArray().Any(x =>
                x.GetProperty("message").GetString() == "子进程就绪"), "Client missed live GUI log");
            Check(Invoke("stop").GetProperty("stopping").GetBoolean(), "GUI did not accept stop");
            PumpUntil(() => !model.IsBusy, "Runner shutdown");
            Check(Invoke("history").GetProperty("runs")[0].GetProperty("state").GetString() == "cancelled",
                "Stop did not reach the child or was recorded as success");
            model.Liquefy.Automatic = true;
            model.Liquefy.Acknowledged = true;
            Check(!Invoke("start", "liquefy").GetProperty("ok").GetBoolean() && !model.IsBusy,
                "Local control was able to submit a destructive request");
            model.Liquefy.Preview = true;
            Check(Invoke("status").GetProperty("selection").GetProperty("liquefy").GetProperty("previewAvailable").GetBoolean(),
                "Desktop preview status missing");
            File.WriteAllText(Path.Combine(fixture.Root, "mode.txt"), "liquefy");
            Check(Invoke("start", "liquefy").GetProperty("accepted").GetBoolean(), "Preview command was rejected");
            PumpUntil(() => !model.IsBusy, "Preview completion");
            using var preview = fixture.Arguments();
            Check(preview.RootElement.GetProperty("select_for_preview").GetBoolean() &&
                !preview.RootElement.GetProperty("auto_liquefy").GetBoolean(), "Control request was not preview-only");
            model.Preferences.LocalControl = false;
            model.ConfigureControl(() => false);
            Check(!Invoke("status").GetProperty("ok").GetBoolean(), "Disabled endpoint still accessible");
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(context);
            SettingsStore.SettingsPath = previous;
        }
        return Task.CompletedTask;
    }

    private static async Task LocalControl()
    {
        var lines = new ObservableCollection<ActivityLine>
        {
            new("12:34:55", "旧日志", "normal"),
            new("12:34:56", "任务准备", "accent")
        };
        var calls = new List<ControlRequest>();
        object Execute(ControlRequest request)
        {
            calls.Add(request);
            return new { ok = true, command = request.Command, task = request.Task };
        }
        using var server = new LocalControlServer(lines, Execute, (f, _) => Task.FromResult(f()));
        async Task<StreamReader> Open(string request)
        {
            var pipe = new NamedPipeClientStream(".", server.PipeName, PipeDirection.InOut,
                PipeOptions.Asynchronous, TokenImpersonationLevel.Identification);
            try
            {
                await pipe.ConnectAsync(3000);
                await pipe.WriteAsync(Encoding.UTF8.GetBytes(request + "\n"));
                return new StreamReader(pipe, Encoding.UTF8);
            }
            catch { pipe.Dispose(); throw; }
        }
        static async Task<JsonElement> Read(StreamReader reader) =>
            JsonSerializer.Deserialize<JsonElement>(await reader.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(3))
                ?? throw new EndOfStreamException("Control connection closed without a response"));
        async Task<JsonElement> Send(string request)
        {
            using var reader = await Open(request);
            return await Read(reader);
        }

        var recent = await Send("""{"command":"logs"}""");
        Check(recent.GetProperty("lines").GetArrayLength() == 2, "Default log snapshot missed visible entries");
        using (var follow = await Open("""{"command":"logs","tail":1,"follow":true}"""))
        {
            var snapshot = (await Read(follow)).GetProperty("lines");
            Check(snapshot.GetArrayLength() == 1 && snapshot[0].GetProperty("message").GetString() == "任务准备",
                "Log tail did not return the last visible entry");
            foreach (var invalid in new[]
            {
                "{", """{"command":"unknown"}""", """{"command":"start"}""",
                """{"command":"start","task":"shell"}""", """{"command":"start","task":"daily","path":"x"}""",
                """{"command":"start","task":"liquefy","automatic":true}""",
                """{"command":"status","command":"stop"}""", """{"command":"stop","follow":true}""",
                """{"command":"logs","tail":-1}""", """{"command":"logs","tail":10001}"""
            })
            {
                var reply = await Send(invalid);
                Check(!reply.GetProperty("ok").GetBoolean() && !string.IsNullOrEmpty(reply.GetProperty("error").GetString()),
                    $"Invalid request accepted: {invalid}");
            }
            Check(calls.Count == 0, "An invalid request reached the GUI");
            foreach (var request in new[]
            {
                """{"command":"status"}""", """{"command":"start","task":"daily"}""", """{"command":"stop"}"""
            })
                Check((await Send(request)).GetProperty("ok").GetBoolean(), $"Command blocked by follower: {request}");
            Check(calls is [{ Command: "status" }, { Command: "start", Task: "daily" }, { Command: "stop" }],
                "Commands were lost, repeated or dispatched to the wrong task");
            lines.RemoveAt(0);
            lines.Add(new("12:34:57", "已停止", "warning"));
            var update = (await Read(follow)).GetProperty("lines");
            Check(update.GetArrayLength() == 1 && update[0].GetProperty("message").GetString() == "已停止",
                "Follow replayed a trimmed entry or missed the new line");
            lines.Clear();
            Check((await Read(follow)).GetProperty("reset").GetBoolean(), "Log reset was not forwarded");
        }

        // More than the concurrent follower limit, with no new logs to reveal disconnected clients.
        const string subscribe = """{"command":"logs","tail":0,"follow":true}""";
        for (var i = 0; i < 12; i++)
        {
            var response = await Send(subscribe);
            Check(response.GetProperty("ok").GetBoolean() && response.GetProperty("lines").GetArrayLength() == 0,
                $"Idle follower leaked a slot: {response}");
        }
        var readers = new List<StreamReader>();
        try
        {
            for (var i = 0; i < 8; i++)
            {
                var reader = await Open(subscribe);
                readers.Add(reader);
                Check((await Read(reader)).GetProperty("ok").GetBoolean(), $"Subscription {i} failed");
            }
            Check(!(await Send(subscribe)).GetProperty("ok").GetBoolean(), "Unbounded log subscriptions");
            Check((await Send("""{"command":"status"}""")).GetProperty("ok").GetBoolean(),
                "No command slot at the subscription limit");
        }
        finally { readers.ForEach(reader => reader.Dispose()); }
        using var pending = await Open(subscribe);
        Check((await Read(pending)).GetProperty("ok").GetBoolean(), "Could not follow before shutdown");
        server.Dispose();
        Check(await pending.ReadLineAsync().WaitAsync(TimeSpan.FromSeconds(3)) is null, "Follower survived GUI shutdown");
    }
}
