using System.IO.Compression;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using MaaSVWB.Desktop.Views;

internal static partial class Program
{
    private static Task DailyGroups()
    {
        using var fixture = new Fixture("normal");
        DailyQueue? ran = null;
        var switches = new List<int>();
        var startup = new WindowsStartupViewModel(new FrontendSettings());
        DailyViewModel Open(bool hd = false) => new(_source, queue => { ran = queue; return Task.CompletedTask; },
            new RelayCommand(() => { }), fixture.Root, platform: hd ? RunnerPlatform.Windows : RunnerPlatform.Android, startup: startup, switchPlatform: switches.Add);
        static DailyOption Find(DailyItem row, string id) => row.Options.Single(o => o.Task.Id == id);
        var view = Open();
        var weekly = view.Items.Single(i => i.Id == "park_weekly");
        Check(weekly.Expanded && weekly.Enabled, "Weekly defaults were hidden on first open");
        weekly.Configure.Execute(null);
        Check(!weekly.Expanded && weekly.Enabled && ran is null, "Collapsing the weekly row changed the queue");
        weekly.Configure.Execute(null);
        Check(weekly.Expanded && !view.StartupExpanded && weekly.Options.Select(o => o.Task.Id)
            .SequenceEqual(["park_guild_emote", "park_spectate", "park_oz"]),
            "Unexpected weekly options");
        view.ConfigureStartup.Execute(null);
        Check(!weekly.Expanded && view.StartupExpanded && ran is null,
            "Expanding startup changed the queue or left two tasks open");
        view.ConfigureStartup.Execute(null);
        Check(!view.StartupExpanded && view.Snapshot().Tasks.TakeLast(2).SequenceEqual(["park_guild_emote", "park_spectate"]),
            "Collapsing startup changed weekly defaults");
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
        Check(restored.Snapshot().Tasks.Last() == "park_spectate" && !restored.Snapshot().Tasks.Contains("park_guild_emote"),
            "An inactive group forgot its selected options");
        foreach (var option in parked.Options) option.Selected = false;
        Check(!parked.HasOptions && !restored.HasSelection && restored.Snapshot().Tasks.Length == 0,
            "An empty group silently queued defaults or a partial list");
        Find(parked, "park_spectate").Selected = true;
        Check(restored.HasSelection, "Selecting a child did not restore the selection");

        var path = Path.Combine(fixture.Root, "daily-queue.json");
        string[] order = ["gift_box", "dungeon_once", "park_scan", "login_rewards", "bingo_reminder", "event_reminder"];
        string[] kept = ["gift_box", "dungeon_once", "login_rewards"];
        var queue = new DailyQueue(["gift_box", "dungeon_once", "park_scan", "login_rewards", "event_reminder"],
            "never", 4, 11, true);
        File.WriteAllText(path, JsonSerializer.Serialize(new { order, queue }, DailyEvent.Json));
        var legacy = Open();
        Check(legacy.MixedOrder && legacy.Snapshot().Tasks.SequenceEqual(kept) && legacy.AutoStart && legacy.RunMinutes == 11,
            "A legacy queue was regrouped or permissions increased on upgrade");
        legacy.MaxMatches = 5;
        var again = Open();
        Check(again.Snapshot().Tasks.SequenceEqual(kept) && again.MaxMatches == 5,
            "Editing limits changed legacy task order");
        var rewards = again.Items.First();
        rewards.Configure.Execute(null);
        var park = again.Items.Single(i => i.Id == "park_weekly");
        park.Configure.Execute(null);
        Check(!rewards.Expanded && park.Expanded && ran is null && again.Snapshot().Tasks.SequenceEqual(kept),
            "Expanding a row changed saved privileges or started an action");
        Check(!park.Enabled && !park.HasOptions,
            "Read-only legacy park scan acquired write permissions");
        rewards.MoveDown.Execute(null);
        Check(!again.MixedOrder && again.Snapshot().Tasks.SequenceEqual(
            ["dungeon_once", "gift_box", "login_rewards"]),
            "Group move lost child ordering or selected other tasks");
        var retired = queue with { Tasks = ["park_scan", "bingo_reminder", "event_reminder"] };
        File.WriteAllText(path, JsonSerializer.Serialize(new DailyListState(order, retired), DailyEvent.Json));
        var empty = Open();
        Check(empty.RestoredList && !empty.HasSelection && empty.Snapshot().Tasks.Length == 0,
            "A list containing only retired tasks acquired new defaults");
        var preset = new DailyPreset("旧预设", queue with { Tasks = kept }, [.. order, "park_spectate"],
            ["park_scan", "park_spectate"]);
        File.WriteAllText(Path.Combine(fixture.Root, "daily-presets.json"),
            JsonSerializer.Serialize(new[] { preset }, DailyEvent.Json));
        empty.SelectedPreset = empty.Presets.Single();
        empty.LoadPreset();
        var inactive = empty.Items.Single(i => i.Weekly);
        Check(empty.Snapshot().Tasks.SequenceEqual(kept) && !inactive.Enabled &&
            inactive.Options.Single(o => o.Selected).Task.Id == "park_spectate",
            "A legacy preset lost selected or inactive tasks");
        Check(again.LaunchModes.Select(x => x.Title).SequenceEqual(
            ["国服-安卓（后台）", "国服-高清客户端（前台）", "国际服-Steam（前台）", "国际服-Epic（前台）"]), "Wrong client choices");
        foreach (var client in again.LaunchModes)
        {
            var foreground = new AutomationRequest.Execute("daily").UsesForeground(new(Platform: client.Platform));
            Check(client.Label.EndsWith(foreground ? "-前台" : "-后台", StringComparison.Ordinal),
                $"Client button disagrees with daily mouse usage: {client.Title}");
        }
        again.ConfigureStartup.Execute(null);
        again.LaunchMode = again.LaunchModes[1];
        var hd = Open(true);
        Check(ReferenceEquals(hd.LaunchModes, again.LaunchModes) && hd.LaunchMode == hd.LaunchModes[1],
            "Platform switch rebound or changed the client selector");
        var picker = new ClientPicker();
        var selections = new List<int>();
        picker.SelectionChanged += (_, _) => selections.Add(picker.SelectedIndex);
        picker.ItemsSource = hd.LaunchModes;
        picker.SelectedItem = hd.LaunchMode;
        Check(selections.SequenceEqual([1]), "Restoring the HD client briefly selected another platform");
        hd.AutoStart = true;
        Check(startup.ForDaily() is { Route: "mumu", Foreground: true } && hd.LaunchHint.Contains("MuMu")
            && hd.Snapshot() is { AutoStart: false, Emulator: null }, "HD route leaked Android flags");
        startup.UseMuMu = false;
        Check(startup.ForDaily()?.Route == "launcher" && !hd.LaunchHint.Contains("MuMu"),
            "Disabling the HD MuMu step did not restore launcher-only mode");
        hd.AutoStart = false;
        Check(startup.ForDaily() is null && !hd.AutoStart, "Disabling HD startup still launched the game");
        hd.ConfigureStartup.Execute(null);
        hd.LaunchMode = hd.LaunchModes[2];
        var steam = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }),
            fixture.Root, platform: RunnerPlatform.Steam,
            switchPlatform: switches.Add);
        Check(steam.International && steam.LaunchMode == steam.LaunchModes[2] && !steam.HasSelection &&
            steam.Snapshot().Tasks.Length == 0 && !steam.RestoredList, "Steam imported a CN daily queue");
        steam.AutoStart = true;
        Check(steam.Startup.ForDaily()?.Route == "steam" && !steam.Snapshot().AutoStart && startup.ForDaily() is null,
            "Switching startup changed HD or Android");
        Check(steam.DeckFormatIndex == 0 && steam.DeckName == "快梦" && steam.DeckSummary == "无限制 · 快梦",
            "Steam did not display the default unlimited deck");
        steam.DeckName = "自定义牌组";
        steam.LaunchMode = steam.LaunchModes[0];
        Check(switches.SequenceEqual([1, 2]) && steam.Snapshot().DeckName == "自定义牌组",
            "Binding the hidden startup picker switched the daily deck to Android");
        steam.ConfigureStartup.Execute(null);
        steam.LaunchMode = steam.LaunchModes[0];
        Check(switches.SequenceEqual([1, 2, 0]), "Wrong client switch order");
        var storeSettings = new FrontendSettings { SteamAutoStart = true, SteamClose = true, SteamRestart = true };
        var epic = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }),
            fixture.Root, platform: RunnerPlatform.Epic, switchPlatform: switches.Add,
            startup: new WindowsStartupViewModel(storeSettings, RunnerPlatform.Epic));
        Check(epic.International && epic.LaunchMode == epic.LaunchModes[3] && !epic.HasSelection
            && !epic.AutoStart && !epic.Startup.ShowLoginPlatform && !epic.Startup.UseMuMu,
            "Epic picked up another client's daily or launcher settings");
        foreach (var client in new[] { again, hd, steam, epic })
            Check(client.Items.Single(i => i.IsDungeon).Summary.StartsWith("本轮 1 胜", StringComparison.Ordinal),
                "Dungeon wins count only in the current run");
        epic.AutoStart = true;
        Check(epic.Startup.ForDaily() == new WindowsStartup("epic"), "Epic picked up Steam close or restart");
        epic.Startup.WindowsRestart = true;
        epic.Startup.SaveTo(storeSettings);
        var reopened = new WindowsStartupViewModel(storeSettings, RunnerPlatform.Epic);
        Check(reopened.ForDaily() == new WindowsStartup("epic", Restart: true) && storeSettings.SteamClose
            && !storeSettings.EpicClose && storeSettings.SteamAutoStart, "Epic settings lost or leaked into Steam");
        var dedicated = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }),
            fixture.Root, platform: RunnerPlatform.Windows);
        Check(dedicated.LaunchModes.Single().Id == 1, "Dedicated HD switched clients");
        return Task.CompletedTask;
    }

    private static async Task DailyResolutionOptions()
    {
        DailyFinishAndExport();
        using var fixture = new Fixture("normal");
        var startup = new WindowsStartupViewModel(new FrontendSettings());
        DailyViewModel Open(bool hd = true) => new(_source, _ => Task.CompletedTask,
            new RelayCommand(() => { }), fixture.Root, platform: hd ? RunnerPlatform.Windows : RunnerPlatform.Android, startup: startup);
        var view = Open();
        Check(!view.AutoStart && view.SpecifyResolution && view.Resolution == "1920x1080" && view.RestoreResolution && !view.ExitAssistant
            && view.Snapshot() is { Resolution: null, RestoreResolution: false },
            "Manual HD connection must leave the window alone");
        view.MaxMatches = 4;
        view = Open();
        view.AutoStart = true;
        Check(view.Snapshot() is { Resolution: "1920x1080", RestoreResolution: true, CloseGame: false }
            && view.Resolutions.SequenceEqual(["1280x720", "1920x1080", "2560x1440"]),
            "The default HD size was lost while saving a manual list");
        view.Resolution = "2560x1440";
        view = Open();
        var queue = view.Snapshot();
        Check(queue.Resolution == "2560x1440" && !queue.Valid() && queue.Valid(windowsHd: true),
            "HD-only size was lost on reload or allowed for Android");
        var request = new AutomationRequest.Execute("daily", DailyQueue: queue);
        var result = await fixture.Service.RunAsync((fixture.Root, _python),
            new(Platform: RunnerPlatform.Windows, Startup: startup.ForDaily()), request, fixture.Output.Enqueue);
        using var args = fixture.Arguments();
        Check(result == 0 && args.RootElement.GetProperty("resolution").GetString() == "2560x1440"
            && args.RootElement.GetProperty("restore_resolution").GetBoolean()
            && !args.RootElement.GetProperty("close_game").GetBoolean()
            && !args.RootElement.GetProperty("windows_close").GetBoolean(),
            "Restoring the HD size must not require closing the game");
        view.RestoreResolution = false;
        view = Open();
        Check(!view.RestoreResolution && !new AutomationRequest.Execute("daily", DailyQueue: view.Snapshot())
            .BuildArguments(new(Platform: RunnerPlatform.Windows, Startup: startup.ForDaily()), "stop").Contains("--restore-resolution"),
            "Explicit opt-out was lost on reload or ignored by the Runner");
        view.SpecifyResolution = false;
        var off = Open();
        Check(!off.SpecifyResolution && off.Resolution == "2560x1440" && off.Snapshot().Resolution is null,
            "A disabled HD preference became an active resize");
        off.SpecifyResolution = true;
        Check(!off.Snapshot().RestoreResolution, "Disabling the resize reset the restore preference");
        // A pre-upgrade list lacks the preference and omitted false in its execution queue.
        var legacy = new { Order = queue.Tasks, Queue = queue with { RestoreResolution = false, CloseGame = true } };
        var path = Path.Combine(fixture.Root, "windows", "daily-queue.json");
        File.WriteAllText(path, JsonSerializer.Serialize(legacy, DailyEvent.Json));
        var upgraded = Open();
        Check(!upgraded.ExitAssistant && upgraded.Snapshot() is { Resolution: "2560x1440", RestoreResolution: true, CloseGame: true },
            "Existing HD lists did not receive the checked default");
        var oldSize = legacy.Queue with { Tasks = ["free_pass", "login_rewards"], Resolution = "1600x900" };
        var saved = new DailyListState(oldSize.Tasks, oldSize, PreferredResolution: "1600x900",
            PreferredRestoreResolution: false);
        var original = JsonSerializer.Serialize(saved, DailyEvent.Json);
        File.WriteAllText(path, original);
        var migrated = Open();
        Check(migrated.RestoredList && migrated.Snapshot() is
            { Tasks: ["free_pass", "login_rewards"], Resolution: "1920x1080", CloseGame: true, RestoreResolution: false }
            && File.ReadAllText(path) == original, "HD size migration changed saved tasks, flags or the original file");
        File.WriteAllText(path, JsonSerializer.Serialize(saved with { Queue = oldSize with { Resolution = null } },
            DailyEvent.Json));
        var disabled = Open();
        Check(!disabled.SpecifyResolution && disabled.Resolution == "1920x1080" && disabled.Snapshot().Resolution is null,
            "Migrating an inactive HD size enabled automatic resizing");
        var android = Open(false);
        Check(!android.SpecifyResolution && android.Resolution == "1280x720"
            && android.Resolutions.SequenceEqual(["1280x720", "1600x900", "1920x1080"]), "HD options leaked into Android");
    }

    private static void DailyFinishAndExport()
    {
        using var fixture = new Fixture("normal");
        DailyQueue? sent = null;
        DailyViewModel Open(bool hd = false) => new(_source, queue => { sent = queue; return Task.CompletedTask; },
            new RelayCommand(() => { }), fixture.Root, platform: hd ? RunnerPlatform.Windows : RunnerPlatform.Android);
        var view = Open();
        view.AutoStart = true;
        view.SpecifyResolution = true;
        view.Resolution = "1600x900";
        view.CloseGame = true;
        Check(view.RestoreResolution && !view.ExitAssistant && view.CloseSummary.Contains("恢复分辨率"),
            "Closing the game must default to restoring the display and leaving the assistant open");
        view.ExitAssistant = true;
        view = Open();
        view.Start.Execute(null);
        var queue = sent ?? throw new InvalidOperationException("Daily queue was not dispatched");
        Check(queue is { AutoStart: true, Resolution: "1600x900", CloseGame: true, RestoreResolution: true }
            && view.ExitAssistant && (queue with { CloseGame = false }).Valid()
            && !(queue with { Resolution = null }).Valid()
            && !(queue with { Resolution = "800x600" }).Valid(), "Daily close/resize permissions were lost");
        var request = new AutomationRequest.Execute("daily", DailyQueue: queue);
        var android = request.BuildArguments(new(Serial: "offline"), "stop");
        Check(android.Contains("--auto-start") && android.Contains("--close-game") && android.Contains("--restore-resolution")
            && android.Contains("--resolution") && android[android.IndexOf("--resolution") + 1] == queue.Resolution
            && !android.Contains("--exit-assistant"), "Android finish options were routed incorrectly");
        Check(!queue.Valid(windowsHd: true), "The Android-only 1600x900 fallback was accepted for HD");
        var hdRequest = request with { DailyQueue = queue with { Resolution = DailyQueue.HdDefault, Emulator = null } };
        var hd = hdRequest.BuildArguments(new(Platform: RunnerPlatform.Windows, Startup: new("launcher", Close: true)), "stop");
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
        Check(view.Snapshot().RestoreResolution, "Turning off close also turned off restore");
        view.AutoStart = false;
        Check(!view.ExitAssistant && view.RestoreResolution && Open().Snapshot() is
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
        VerifyZip(live with { Platform = RunnerPlatform.Windows }, "debug/windows/debug/vision/hd.png");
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
        view.Start.Execute(null);
        view.Apply(start with { RunId = "resize" });
        view.Apply(start with { RunId = "resize", Seq = 2, Event = "run_finished", State = "blocked",
            Message = "需要人工检查 · 游戏客户区尺寸已变化", Items = [] });
        Check(view.End(3, true).Contains("尺寸已变化") && view.History.First().State == "blocked",
            "A late stop hid the confirmed protection reason");
        view.ClearHistory();
        Check(Open().History.Count == 0, "Cleared history returned after restart");
    }
}
