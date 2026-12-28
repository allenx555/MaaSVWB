using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static async Task AndroidDailyOptions()
    {
        using var fixture = new Fixture("normal");
        var target = new ScheduleTarget(fixture.Root, _python, "", "127.0.0.1:16416");
        var cli = Path.Combine(fixture.Root, "MuMu 模拟器", "mumu-cli.exe");
        int starts = 0;
        DailyViewModel Open(bool hd = false) => new(_source, _ => { starts++; return Task.CompletedTask; },
            new RelayCommand(() => { }), fixture.Root, windowsHd: hd, target: () => target);
        var original = JsonSerializer.Deserialize<DailyQueue>(
            """{"tasks":["park_key"],"refresh_strategy":"never","max_matches":1,"run_minutes":10,"auto_start":true}""",
            DailyEvent.Json);
        Check(original is { Emulator: null, RecoveryAttempts: 2, Finish: "home" } && original.Valid(),
            "An old queue gained permissions or lost its default recovery settings");
        var missingIndex = JsonSerializer.Serialize(new { cli });
        Check(JsonSerializer.Deserialize<AndroidEmulator>(missingIndex, DailyEvent.Json) is { Index: -1 },
            "A missing emulator index silently selected instance 0");
        var view = Open();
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
        view = Open();
        var queue = view.Snapshot();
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
        Check(plan.Queue?.Emulator == queue.Emulator && plan.Valid() && !(plan with { Serial = "other" }).Valid(),
            "The emulator selection was not tied to a valid scheduled device");
        using var snapshot = JsonDocument.Parse(JsonSerializer.Serialize(plan, DailyEvent.Json));
        var saved = snapshot.RootElement.GetProperty("queue");
        var vm = saved.GetProperty("emulator");
        var xml = DailyScheduler.TaskXml(plan, target);
        Check(vm.GetProperty("cli").GetString() == cli && vm.GetProperty("index").GetInt32() == 3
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
        var request = new AutomationRequest.Execute("daily", DailyQueue: queue);
        foreach (var rejected in new[] { new RunnerTarget(Serial: "other"),
                                         new RunnerTarget(WindowsHd: true, Startup: new("launcher")) })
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
            && data.GetProperty("android_mumu_index").GetInt32() == 3 && data.GetProperty("emulator_timeout").GetInt32() == 90
            && data.GetProperty("close_emulator").GetBoolean() && data.GetProperty("recovery_attempts").GetInt32() == 0
            && data.GetProperty("finish").GetString() == "stay" && data.GetProperty("mumu_index").ValueKind == JsonValueKind.Null,
            "Desktop to Python routing confused Android and HD MuMu");
    }
}
