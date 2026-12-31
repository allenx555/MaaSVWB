using System.Diagnostics;
using System.Text.Json;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static Task AndroidColdStart()
    {
        using var fixture = new Fixture("android-cold");
        var catalog = Directory.CreateDirectory(Path.Combine(fixture.Root, "catalog"));
        foreach (var file in new[] { "automation_tasks.json", "puzzle_catalog.json" })
            File.Copy(Path.Combine(_source, "assets", "catalog", file), Path.Combine(catalog.FullName, file));
        var previous = SettingsStore.SettingsPath;
        var context = SynchronizationContext.Current;
        try
        {
            SynchronizationContext.SetSynchronizationContext(new AvaloniaSynchronizationContext());
            var folder = Path.Combine(fixture.Root, "profile");
            SettingsStore.SettingsPath = Path.Combine(folder, "settings.json");
            const string serial = "127.0.0.1:16416";
            SettingsStore.Save(new FrontendSettings
            {
                ProjectRoot = fixture.Root, PythonPath = _python, DeviceSerial = serial,
                AdbPath = Path.Combine(fixture.Root, "missing-adb.exe"), Preferences = new() { RunDailyOnLaunch = true }
            });
            var queue = new DailyQueue(["login_rewards"], "never", 1, 10, AutoStart: true);
            File.WriteAllText(Path.Combine(folder, "daily-queue.json"),
                JsonSerializer.Serialize(new DailyListState(queue.Tasks, queue), DailyEvent.Json));
            using var model = new MainWindowViewModel();
            Check(model.ProjectRoot == fixture.Root && model.PythonPath == _python && model.SelectedDevice is null &&
                !model.ConnectionVerified, "Expected an offline MuMu fixture");
            var start = model.RunOnLaunchAsync();
            var timer = Stopwatch.StartNew();
            while (!start.IsCompleted || model.IsBusy)
            {
                Dispatcher.UIThread.RunJobs();
                if (timer.ElapsedMilliseconds > 10000) throw new TimeoutException(model.StatusText);
                Thread.Sleep(10);
            }
            start.GetAwaiter().GetResult();
            using var arguments = fixture.Arguments();
            Check(arguments.RootElement.GetProperty("detect_mumu").GetBoolean() &&
                arguments.RootElement.GetProperty("serial").GetString() == serial && model.SelectedDevice == serial &&
                model.ConnectionVerified && model.Daily.History.Single().State == "succeeded", model.LogText);
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(context);
            SettingsStore.SettingsPath = previous;
        }
        return Task.CompletedTask;
    }

    private static async Task AndroidDailyOptions()
    {
        using var fixture = new Fixture("normal");
        var target = new ScheduleTarget(fixture.Root, _python, "", "127.0.0.1:16416");
        var cli = Path.Combine(fixture.Root, "MuMu 模拟器", "mumu-cli.exe");
        int starts = 0;
        DailyViewModel Open(bool hd = false) => new(_source, _ => { starts++; return Task.CompletedTask; },
            new RelayCommand(() => { }), fixture.Root, platform: hd ? RunnerPlatform.Windows : RunnerPlatform.Android, target: () => target);
        var original = JsonSerializer.Deserialize<DailyQueue>(
            """{"tasks":["park_key"],"refresh_strategy":"never","max_matches":1,"run_minutes":10,"auto_start":true}""",
            DailyEvent.Json);
        Check(original is { Emulator: null, RecoveryAttempts: 2, Finish: "home", DeckFormat: "unlimited", DeckName: "快梦" }
            && original.Valid(),
            "An old queue gained permissions or lost its default recovery or deck settings");
        var missingIndex = JsonSerializer.Serialize(new { cli });
        Check(JsonSerializer.Deserialize<AndroidEmulator>(missingIndex, DailyEvent.Json) is { Index: -1 },
            "A missing emulator index silently selected instance 0");
        var list = Path.Combine(fixture.Root, "daily-queue.json");
        File.WriteAllText(list, JsonSerializer.Serialize(new DailyListState(original!.Tasks, original,
            EmulatorDraft: new("")), DailyEvent.Json));
        var view = Open();
        var automatic = view.Snapshot();
        Check(view.StartEmulator && !view.InvalidEmulator &&
            automatic.Emulator is { AutoDetect: true, Index: -1, Cli: "" }, "Missing automatic MuMu detection for an old list");
        var autoRequest = new AutomationRequest.Execute("daily", DailyQueue: automatic);
        Check(!autoRequest.BuildArguments(new(Serial: "phone"), "stop").Contains("--detect-mumu"),
            "Non-loopback device received MuMu arguments");
        var autoResult = await fixture.Service.RunAsync((fixture.Root, _python), new(Serial: target.Serial),
            autoRequest, fixture.Output.Enqueue);
        using (var autoArguments = fixture.Arguments())
        {
            var parsed = autoArguments.RootElement;
            Check(autoResult == 0 && parsed.GetProperty("detect_mumu").GetBoolean() &&
                parsed.GetProperty("android_mumu_cli").ValueKind == JsonValueKind.Null &&
                parsed.GetProperty("android_mumu_index").ValueKind == JsonValueKind.Null,
                "Auto-detection passed an explicit program or instance");
        }
        var autoSchedule = view.Schedule!;
        autoSchedule.New.Execute(null);
        Check(autoSchedule.BuildPlan(target).Queue?.Emulator is null, "Automatic detection leaked into a new plan");
        autoSchedule.UseEmulator = true;
        Check(autoSchedule.BuildPlan(target).Queue?.Emulator is { AutoDetect: true }, "Plan lost automatic detection");
        view.StartEmulator = false;
        view = Open();
        Check(view.AutoStart && !view.StartEmulator && view.Snapshot().Emulator is null, "MuMu opt-out was lost");
        view.AutoStart = false;
        view.AutoStart = true;
        Check(!view.StartEmulator, "Re-enabling automatic game startup overrode the MuMu opt-out");
        view.StartEmulator = true;
        view.EmulatorCli = cli;
        view.Start.Execute(null);
        Check(view.InvalidEmulator && view.AutoStart && starts == 0 && view.EmulatorTimeout == 120,
            "An incomplete instance configuration was allowed to run");
        view = Open();
        Check(view.InvalidEmulator && view.EmulatorCli == cli && view.HasSelection,
            "Editing a MuMu setting broke the saved daily queue");
        view.EmulatorIndex = 3;
        view.EmulatorTimeout = 90;
        view.CloseGame = true;
        view.CloseEmulator = true;
        view.RecoveryAttempts = 0;
        view.ReturnHome = false;
        view.Items.Single(i => i.IsDungeon).Enabled = true;
        view.DeckFormatIndex = 1;
        view.DeckName = "  --巫师 (2)  ";
        view = Open();
        var queue = view.Snapshot();
        Check(queue is { DeckFormat: "ranked", DeckName: "--巫师 (2)" } && view.DeckFormatIndex == 1
            && view.Items.Count(i => i.UsesDungeon) == 2 && view.Items.Single(i => i.IsDungeon).Summary.Contains("阶位")
            && !(queue with { DeckFormat = "basic" }).Valid() && !(queue with { DeckName = "a\nb" }).Valid()
            && Open(true).Snapshot() is { DeckFormat: "unlimited", DeckName: "快梦" },
            "Daily deck settings were lost, invalid or shared between clients");
        view.PresetName = "地城牌组";
        view.SavePreset(false);
        var preset = Open();
        preset.DeckFormatIndex = 0;
        preset.DeckName = "";
        var cleared = Open().Snapshot();
        Check(cleared is { DeckFormat: "unlimited", DeckName: "" } &&
            !new AutomationRequest.Execute("daily", DailyQueue: cleared).BuildArguments(new(Serial: target.Serial), "stop")
                .Any(arg => arg.StartsWith("--deck-", StringComparison.Ordinal)),
            "Clearing the preferred deck did not preserve automatic selection");
        preset.SelectedPreset = preset.Presets.Single();
        preset.LoadPreset();
        Check(preset.DeckFormatIndex == 1 && preset.DeckName == queue.DeckName, "Daily preset lost the preferred deck");
        Check(queue is { Emulator: { Close: true, TimeoutSeconds: 90, Index: 3 }, RecoveryAttempts: 0, Finish: "stay" }
            && queue.Valid() && !(queue with { CloseGame = false }).Valid() && !(queue with { AutoStart = false }).Valid()
            && !(queue with { RecoveryAttempts = 6 }).Valid() && !(queue with { Finish = "stop" }).Valid()
            && Open(true).Snapshot() is { Emulator: null, RecoveryAttempts: 2, Finish: "home" },
            "Android and HD options mixed, or invalid close settings were allowed");
        var schedule = view.Schedule!;
        schedule.New.Execute(null);
        Check(schedule.CanAddEmulator && schedule.BuildPlan(target).Queue?.Emulator is null,
            "A schedule silently gained permission to start an emulator");
        Check(!JsonSerializer.Serialize(schedule.BuildPlan(target), DailyEvent.Json).Contains("emulator"),
            "An unselected emulator launch was serialized");
        schedule.UseEmulator = true;
        var plan = schedule.BuildPlan(target);
        Check(schedule.BuildPlan(target with { Adb = "adb" }).Adb == "", "Bare ADB overrode the manual MuMu installation");
        Check(plan.Queue?.Emulator == queue.Emulator && plan.Valid() && !(plan with { Serial = "other" }).Valid(),
            "The emulator selection was not tied to a valid scheduled device");
        using var snapshot = JsonDocument.Parse(JsonSerializer.Serialize(plan, DailyEvent.Json));
        var saved = snapshot.RootElement.GetProperty("queue");
        var vm = saved.GetProperty("emulator");
        var xml = DailyScheduler.TaskXml(plan, target);
        Check(vm.GetProperty("cli").GetString() == cli && vm.GetProperty("index").GetInt32() == 3
            && saved.GetProperty("deck_format").GetString() == "ranked" && saved.GetProperty("deck_name").GetString() == queue.DeckName
            && vm.GetProperty("timeout_seconds").GetInt32() == 90 && vm.GetProperty("close").GetBoolean()
            && saved.GetProperty("recovery_attempts").GetInt32() == 0 && saved.GetProperty("finish").GetString() == "stay"
            && !xml.Contains("mumu-cli") && xml.Contains($"--task daily --schedule {plan.Id} --execute"),
            "The schedule snapshot and Windows trigger arguments do not match the Runner contract");
        schedule.Selected = plan;
        view.AutoStart = false;
        Check(schedule.BuildPlan(target).Queue?.Emulator == queue.Emulator && view.Snapshot().Emulator is null
            && !view.CloseEmulator, "Disabling the manual route changed an existing schedule or kept shutdown enabled");
        schedule.UseCurrent = true;
        Check(schedule.BuildPlan(target).Queue?.Emulator is null, "Replacing a plan kept a previous launch permission");
        Check(view.LoadQueue(queue) && view.CloseEmulator && view.LoadQueue(queue with { Emulator = null })
            && !view.StartEmulator && !view.CloseEmulator, "Loading a game-only plan kept emulator shutdown enabled");
        view.StartEmulator = true;
        Check(view.Snapshot().Emulator is { Close: false }, "Re-enabling MuMu revived an old shutdown permission");
        var request = new AutomationRequest.Execute("daily", DailyQueue: queue);
        foreach (var rejected in new[] { new RunnerTarget(Serial: "other"),
                                         new RunnerTarget(Platform: RunnerPlatform.Windows, Startup: new("launcher")) })
        {
            try { request.BuildArguments(rejected, "stop"); throw new Exception("Wrong emulator target accepted"); }
            catch (ArgumentException) { }
        }
        // The fixture calls the real Python CLI parser only. No MuMu process or ADB device is needed.
        var result = await fixture.Service.RunAsync((fixture.Root, _python), new(Serial: target.Serial),
            request, fixture.Output.Enqueue);
        using var arguments = fixture.Arguments();
        var data = arguments.RootElement;
        Check(result == 0 && data.GetProperty("android_mumu_cli").GetString() == cli
            && data.GetProperty("deck_format").GetString() == "ranked" && data.GetProperty("deck_name").GetString() == queue.DeckName
            && data.GetProperty("android_mumu_index").GetInt32() == 3 && data.GetProperty("emulator_timeout").GetInt32() == 90
            && data.GetProperty("close_emulator").GetBoolean() && data.GetProperty("recovery_attempts").GetInt32() == 0
            && data.GetProperty("finish").GetString() == "stay" && !data.TryGetProperty("mumu_index", out _),
            "Desktop to Python routing confused Android and HD MuMu");
        var profiles = DungeonProfile.Load(_source);
        var recommended = profiles.Single(p => p.Id == "aggro_nightmare").RecommendedCode!;
        Check(recommended.Split('.').Length == 42 && DungeonProfile.RecommendedDeckText(profiles) ==
            $"#快梦#\n#无限制#\n#梦魇#\n{recommended}\n#在游戏中点击【卡牌】-【新牌组】-【使用牌组码】进行粘贴 #"
            && DungeonProfile.RecommendedDeckText([]) is null, "Unexpected dungeon deck clipboard text");
    }
}
