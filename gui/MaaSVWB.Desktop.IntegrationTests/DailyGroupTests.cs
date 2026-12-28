using System.IO.Compression;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static Task DailyGroups()
    {
        using var fixture = new Fixture("normal");
        DailyQueue? ran = null;
        var switches = new List<bool>();
        var startup = new WindowsStartupViewModel(new FrontendSettings());
        DailyViewModel Open(bool hd = false) => new(_source, queue => { ran = queue; return Task.CompletedTask; },
            new RelayCommand(() => { }), fixture.Root, windowsHd: hd, startup: startup, switchPlatform: switches.Add);
        static DailyOption Find(DailyItem row, string id) => row.Options.Single(o => o.Task.Id == id);
        var view = Open();
        var weekly = view.Items.Single(i => i.Id == "park_weekly");
        Check(weekly.Expanded && weekly.Enabled, "Weekly defaults were hidden on first open");
        weekly.Configure.Execute(null);
        Check(!weekly.Expanded && weekly.Enabled && ran is null, "Collapsing the weekly row changed the queue");
        weekly.Configure.Execute(null);
        Check(weekly.Expanded && !view.StartupExpanded && weekly.Options.Length == 4,
            "The weekly options were not opened");
        view.ConfigureStartup.Execute(null);
        Check(!weekly.Expanded && view.StartupExpanded && ran is null,
            "Expanding startup changed the queue or left two tasks open");
        view.ConfigureStartup.Execute(null);
        Check(!view.StartupExpanded && view.Snapshot().Tasks.TakeLast(2).SequenceEqual(["park_guild_emote", "park_spectate"]),
            "Collapsing startup changed weekly defaults");
        Find(weekly, "park_scan").Selected = true;
        Find(weekly, "park_guild_emote").Selected = false;
        weekly.Enabled = false;
        var restored = Open();
        var parked = restored.Items.Single(i => i.Id == "park_weekly");
        Check(!parked.Enabled && !restored.Snapshot().Tasks.Any(id => id.StartsWith("park_") && id != "park_key"),
            "An inactive group reached the executable queue");
        parked.Configure.Execute(null);
        Check(!parked.Enabled && parked.Expanded && ran is null,
            "Expanding an inactive group changed its selection or ran the task");
        parked.Enabled = true;
        Check(restored.Snapshot().Tasks.TakeLast(2).SequenceEqual(["park_scan", "park_spectate"]),
            "An inactive group forgot its selected options");
        foreach (var option in parked.Options) option.Selected = false;
        Check(!parked.HasOptions && !restored.HasSelection && restored.Snapshot().Tasks.Length == 0,
            "An empty group silently queued defaults or a partial list");
        Find(parked, "park_scan").Selected = true;
        Check(restored.HasSelection, "Selecting a child did not restore the selection");

        var path = Path.Combine(fixture.Root, "daily-queue.json");
        string[] order = ["gift_box", "dungeon_once", "park_scan", "login_rewards", "event_reminder"];
        var queue = new DailyQueue(order, "never", 4, 11, true);
        File.WriteAllText(path, JsonSerializer.Serialize(new { order, queue }, DailyEvent.Json));
        var legacy = Open();
        Check(legacy.MixedOrder && legacy.Snapshot().Tasks.SequenceEqual(order) && legacy.AutoStart,
            "A legacy queue was regrouped or permissions increased on upgrade");
        legacy.MaxMatches = 5;
        var again = Open();
        Check(again.Snapshot().Tasks.SequenceEqual(order) && again.MaxMatches == 5,
            "Editing limits changed legacy task order");
        var rewards = again.Items.First();
        rewards.Configure.Execute(null);
        var park = again.Items.Single(i => i.Id == "park_weekly");
        park.Configure.Execute(null);
        Check(!rewards.Expanded && park.Expanded && ran is null && again.Snapshot().Tasks.SequenceEqual(order),
            "Expanding a row changed saved privileges or started an action");
        Check(park.Options.Single(o => o.Selected).Task.Id == "park_scan",
            "Read-only legacy park scan acquired write permissions");
        rewards.MoveDown.Execute(null);
        Check(!again.MixedOrder && again.Snapshot().Tasks.SequenceEqual(
            ["dungeon_once", "gift_box", "login_rewards", "event_reminder", "park_scan"]),
            "Group move lost child ordering or selected other tasks");
        again.LaunchMode = again.LaunchModes.Single(o => o.Id == 5);
        Check(switches.SequenceEqual([true]) && startup.ForDaily()?.Route == "sevo",
            "SEVO selection must use the HD controller");
        var hd = Open(true);
        Check(ReferenceEquals(hd.LaunchModes, again.LaunchModes) && ReferenceEquals(hd.LaunchModes, hd.LaunchModes),
            "Switching platforms must not rebind the source of the launch selector");
        hd.AutoStart = false;
        Check(startup.ForDaily() is null && !hd.AutoStart, "Disabling HD startup still launched the game");
        hd.AutoStart = true;
        Check(startup.ForDaily()?.Route == "sevo", "Re-enabling startup changed the route");
        foreach (var (id, route) in new[] { (2, "launcher"), (4, "mumu"), (5, "sevo") })
        {
            hd.LaunchMode = hd.LaunchModes.Single(o => o.Id == id);
            Check(hd.AutoStart && !hd.Snapshot().AutoStart && startup.ForDaily()?.Route == route,
                "HD launch mode leaked Android flags or selected the wrong client");
        }
        hd.LaunchMode = hd.LaunchModes.Single(o => o.Id == -1);
        Check(switches.SequenceEqual([true, false]), "Emulator selection did not switch back to Android");
        var dedicated = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }),
            fixture.Root, windowsHd: true);
        Check(dedicated.LaunchModes.All(o => o.Id != -1), "Dedicated HD windows must not switch to ADB");
        DailyFinishAndExport();
        return Task.CompletedTask;
    }

    private static void DailyFinishAndExport()
    {
        using var fixture = new Fixture("normal");
        DailyQueue? sent = null;
        DailyViewModel Open(bool hd = false) => new(_source, queue => { sent = queue; return Task.CompletedTask; },
            new RelayCommand(() => { }), fixture.Root, windowsHd: hd);
        var view = Open();
        view.AutoStart = true;
        view.SpecifyResolution = true;
        view.Resolution = "1600x900";
        view.CloseGame = true;
        view.RestoreResolution = true;
        view.ExitAssistant = true;
        view = Open();
        view.Start.Execute(null);
        var queue = sent ?? throw new InvalidOperationException("Daily queue was not dispatched");
        Check(queue is { AutoStart: true, Resolution: "1600x900", CloseGame: true, RestoreResolution: true }
            && view.ExitAssistant && !(queue with { CloseGame = false }).Valid()
            && !(queue with { Resolution = "800x600" }).Valid(), "Daily close/resize permissions were lost");
        var request = new AutomationRequest.Execute("daily", DailyQueue: queue);
        var android = request.BuildArguments(new(Serial: "offline"), "stop");
        Check(android.Contains("--auto-start") && android.Contains("--close-game") && android.Contains("--restore-resolution")
            && android.Contains("--resolution") && android[android.IndexOf("--resolution") + 1] == queue.Resolution
            && !android.Contains("--exit-assistant"), "Android finish options were routed incorrectly");
        var hd = request.BuildArguments(new(WindowsHd: true, Startup: new("launcher", "", Close: true)), "stop");
        Check(hd.Contains("--windows-close") && !hd.Contains("--close-game") && !hd.Contains("--auto-start")
            && hd.Contains("--restore-resolution"), "Close-only-new was widened or Android flags leaked");

        view.RecordLog("归档测试");
        view.End(0, false);
        Check(!view.CanExitAfterRun(0, false), "Exit code alone permitted closing the assistant");
        view.Start.Execute(null);
        view.End(130, true);
        view = Open();
        Check(view.History.Count == 2 && view.History[0].State == "cancelled" && view.History[1].State == "unknown"
            && Open(true).History.Count == 0, "Stopped, unconfirmed or cross-platform history changed");
        view.CloseGame = false;
        view.AutoStart = false;
        Check(!view.ExitAssistant && !view.RestoreResolution && Open().Snapshot() is
            { CloseGame: false, Resolution: null, RestoreResolution: false }, "Disabled options leaked into a later run");

        var time = new DateTimeOffset(2026, 1, 2, 3, 4, 5, TimeSpan.Zero);
        void Picture(string path, int seconds = 0)
        {
            var file = Path.Combine(fixture.Root, "debug", path);
            Directory.CreateDirectory(Path.GetDirectoryName(file)!);
            File.WriteAllBytes(file, [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]);
            File.SetLastWriteTimeUtc(file, time.AddSeconds(seconds).UtcDateTime);
        }
        Picture("vision/本轮.png");
        Picture("vision/expired.png", -15);
        Picture("on_error/later.png", 15);
        Picture("on_error/error.png");
        Picture("config/private.png");
        Picture("vision/settings.json");
        Picture("windows/debug/vision/hd.png");
        Picture("smoke.png");
        File.WriteAllText(Path.Combine(fixture.Root, "debug", "vision", "fake.jpg"), "not an image");
        static void VerifyZip(DiagnosticExport export, params string[] images)
        {
            using var buffer = new MemoryStream();
            export.WriteZip(buffer);
            buffer.Position = 0;
            using var archive = new ZipArchive(buffer, ZipArchiveMode.Read);
            using var log = new StreamReader(archive.GetEntry("log.txt")!.Open());
            Check(log.ReadToEnd() == export.Text && archive.Entries.Select(e => e.FullName).ToHashSet()
                .SetEquals(["log.txt", "说明.txt", .. images]), "ZIP included unrelated data or lost logs/screenshots");
        }
        var activity = new ActivityViewModel(view, fixture.Root);
        activity.Append(time.AddSeconds(-5), "本轮开始");
        activity.Append(time.AddSeconds(5), "截图已保存: smoke.png");
        var live = activity.CaptureExport()!;
        VerifyZip(live, "debug/vision/本轮.png", "debug/on_error/error.png", "debug/smoke.png");
        VerifyZip(live with { Android = false }, "debug/windows/debug/vision/hd.png");
        activity.BrowsingHistory = true;
        activity.Selected = new ActivityRun(view.History[1]);
        var archived = activity.CaptureExport()!;
        Check(archived.Text.Contains("归档测试") && !archived.Text.Contains("本轮开始")
            && archived.Started == view.History[1].Started && archived.Finished == view.History[1].Finished,
            "Selected history used the current session");
        VerifyZip(archived with { Started = live.Started, Finished = live.Finished },
            "debug/vision/本轮.png", "debug/on_error/error.png");
        view.CloseGame = true;
        view.ExitAssistant = true;
        view.Start.Execute(null);
        var start = new DailyEvent(1, "offline", 1, "run_started", "开始", null, null, null, null, time);
        view.Apply(start);
        view.Apply(start with { Seq = 2, Event = "game_closed", Message = "已关闭" });
        Check(!view.CanExitAfterRun(0, false), "Game closure alone was treated as success");
        view.Apply(start with { Seq = 3, Event = "run_finished", Message = "完成", State = "succeeded",
            Items = queue.Tasks.ToDictionary(id => id, _ => new DailyResult("succeeded", "已核实")) });
        view.End(0, false);
        Check(view.CanExitAfterRun(0, false) && !view.CanExitAfterRun(0, true) && !view.CanExitAfterRun(1, false),
            "Assistant exit did not require a matching successful finish and confirmed game closure");
        view.ClearHistory();
        Check(Open().History.Count == 0, "Cleared history returned after restart");
    }
}
