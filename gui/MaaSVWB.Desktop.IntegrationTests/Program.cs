using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text.Json;
using System.Xml.Linq;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

// No UI or additional test packages: run the production service against a real
// Python child, using its real CLI parser and event emitter.
internal static class Program
{
    private static string _source = "";
    private static string _python = "";
    private static readonly ConcurrentDictionary<string, Fixture> Fixtures = new();

    public static async Task<int> Main(string[] args)
    {
        if (args.Length != 2) throw new ArgumentException("Expected source root and Python executable");
        _source = Path.GetFullPath(args[0]);
        _python = Path.GetFullPath(args[1]);
        var tests = new (string Name, Func<Task> Run)[]
        {
            ("release upgrades and custom runtime settings", ReleaseUpgrade),
            ("arguments and Python events", ArgumentsAndEvents),
            ("Android target selection and read-only probes", AndroidSelection),
            ("Windows HD listing and read-only connection without ADB", WindowsHd),
            ("Windows HD admin flags and launch-only command", WindowsAdmin),
            ("Windows HD daily route selection without a running client", WindowsStartupRoutes),
            ("HD settings preserve the selected route and isolate title-only launches", WindowsTitleRoutes),
            ("daily queue, strategy, deduplication and partial outcome", Daily),
            ("calendar trigger and one batch process", ScheduleAndBatch),
            ("disable by schedule ID with missing paths and retry after access denial", DisableSchedule),
            ("puzzle and tracker CLI routing", CategoryRouting),
            ("stderr and nonzero exit", ErrorExit),
            ("malformed events do not break the output reader", MalformedEvents),
            ("graceful stop and marker cleanup", GracefulStop),
            ("unresponsive child and descendants are killed", ForcedStop),
            ("cancellation waits for child cleanup", Cancellation),
            ("desktop disposal kills child and descendants", Disposal),
            ("concurrent run is rejected", ConcurrentRun),
            ("failed start permits a later run", FailedStart),
        };
        var failures = 0;
        foreach (var test in tests)
        {
            try
            {
                await test.Run().WaitAsync(TimeSpan.FromSeconds(30));
                Console.WriteLine($"PASS {test.Name}");
            }
            catch (Exception error)
            {
                failures++;
                Console.Error.WriteLine($"FAIL {test.Name}: {error}");
            }
            finally
            {
                // A timed-out async test still owns its child. End it before
                // continuing, even if its own using/finally has not resumed.
                foreach (var fixture in Fixtures.Values) fixture.Dispose();
            }
        }
        Console.WriteLine($"Desktop integration: {tests.Length - failures}/{tests.Length} passed");
        return failures == 0 ? 0 : 1;
    }

    private static void Check(bool condition, string message)
    {
        if (!condition) throw new InvalidOperationException(message);
    }

    private static Task ReleaseUpgrade()
    {
        using var fixture = new Fixture("normal");
        (string Root, string Runner) Package(string name)
        {
            var root = Path.Combine(fixture.Root, name);
            Directory.CreateDirectory(Path.Combine(root, "runtime"));
            Directory.CreateDirectory(Path.Combine(root, "catalog"));
            var runner = Path.Combine(root, "runtime", "MaaSVWB.Runner.exe");
            File.WriteAllText(runner, "fixture");
            File.Copy(Path.Combine(_source, "assets", "catalog", "puzzle_catalog.json"),
                Path.Combine(root, "catalog", "puzzle_catalog.json"));
            return (root, runner);
        }

        var previous = Environment.GetEnvironmentVariable("MAASVWB_ROOT");
        try
        {
            var first = Package("old");
            var second = Package("新版 2");
            Environment.SetEnvironmentVariable("MAASVWB_ROOT", first.Root);
            var saved = ProjectLocator.RuntimeForSettings(first.Root, first.Runner);
            Environment.SetEnvironmentVariable("MAASVWB_ROOT", second.Root);
            Check(ProjectLocator.ResolveRuntime(saved.Root, saved.Runner) == second,
                "A default installation stayed pinned to the old ZIP");
            var moved = ProjectLocator.ResolveRuntime(Path.Combine(fixture.Root, "gone"), _python);
            Check(moved == second && SolutionCatalog.Load(moved.Root, "puzzle").Count > 0,
                "A missing project root lost the packaged catalog or kept an unrelated Python");
            Check(ProjectLocator.ResolveRuntime(second.Root, "python") == second,
                "A packaged app tried to run a missing Python script");
            Check(ProjectLocator.RuntimeForSettings(first.Root, first.Runner) == first
                && ProjectLocator.ResolveRuntime(first.Root, first.Runner) == first,
                "A custom project was replaced");
            Check(ProjectLocator.ResolveRuntime(_source, _python) == (_source, _python),
                "A valid development interpreter was replaced");
        }
        finally
        {
            Environment.SetEnvironmentVariable("MAASVWB_ROOT", previous);
        }
        return Task.CompletedTask;
    }

    private static async Task ArgumentsAndEvents()
    {
        using var fixture = new Fixture("normal");
        Check(await fixture.Start() == 0, "Successful child failed");
        using var args = fixture.Arguments();
        var root = args.RootElement;
        Check(root.GetProperty("task").GetString() == "dungeon", "Wrong task argument");
        Check(root.GetProperty("profile").GetString() == "profile-with-spaces 测试", "Profile argument was split");
        Check(root.GetProperty("battle_count").GetInt32() == 3, "Wrong battle count");
        Check(root.GetProperty("serial").GetString() == "serial with spaces", "Serial argument was split");
        Check(root.GetProperty("adb").GetString() == Path.Combine(fixture.Root, "模拟器 adb.exe"), "ADB path was split");
        Check(root.GetProperty("deck_code").GetString() == "牌组分享 2.5.test.test", "Deck code was split");
        Check(!root.GetProperty("skip_completed").GetBoolean(), "Puzzle flags leaked into dungeon execution");
        foreach (var flag in new[] { "execute", "save_draw" })
            Check(root.GetProperty(flag).GetBoolean(), $"Missing {flag}");
        Check(root.GetProperty("cwd_matches_project_root").GetBoolean(),
            $"Wrong working directory: actual={root.GetProperty("cwd").GetString()}, expected={fixture.Root}");
        Check(root.GetProperty("project_root").GetString() == fixture.Root, "Wrong MAASVWB_ROOT");
        var snapshot = fixture.Snapshots.Single();
        Check(snapshot.Total == 3 && snapshot.Entries.Single() == new TrackerEntry("测试卡牌", 3), "Deck event mismatch");
        Check(snapshot.SessionId == "integration-session" && snapshot.Sequence == 1 && snapshot.State == "tracking", "Event metadata mismatch");
        Check(fixture.Output.Contains("最后一行输出"), "Last output line was lost");
        await fixture.AssertStopped();
    }

    private static async Task AndroidSelection()
    {
        Check(AdbService.SelectDevice(["B", "A"], "A") == "A" &&
              AdbService.SelectDevice(["A"], "") == "A" &&
              AdbService.SelectDevice(["B"], "A") is null &&
              AdbService.SelectDevice(["B", "A"], "") is null &&
              AdbService.SelectDevice([], "A") is null, "Unsafe target selection");
        using var fixture = new Fixture("normal");
        try
        {
            await fixture.Service.RunAsync(fixture.Root, _python, "", "", "puzzle", "puzzle_001",
                true, false, false, _ => { });
            throw new Exception("Android execution was allowed without a target");
        }
        catch (ArgumentException) { }
        Check(!File.Exists(Path.Combine(fixture.Root, "arguments.json")), "Unexpected child");
        Check(await fixture.Service.RunAsync(fixture.Root, _python, "", "", "puzzle", "",
            false, false, false, _ => { }) == 0, "Read-only probe was blocked");
        using var probe = fixture.Arguments();
        Check(!probe.RootElement.GetProperty("execute").GetBoolean(), "Probe was executable");
    }

    private static async Task WindowsHd()
    {
        using var fixture = new Fixture("normal");
        var found = new List<GameWindow>();
        string? summary = null;
        var service = fixture.Service;
        var result = await service.RunAsync(fixture.Root, _python, "ignored.exe", "android", "puzzle", "",
            false, false, false, _ => { }, windowsHd: true, onWindow: found.Add);
        Check(result == 0 && found.Single() == new GameWindow(0x12345, 234), "Window event lost");
        using var search = fixture.Arguments();
        var query = search.RootElement;
        Check(query.GetProperty("list_windows").GetBoolean() && query.GetProperty("adb").ValueKind == JsonValueKind.Null
            && query.GetProperty("serial").ValueKind == JsonValueKind.Null, "Discovery leaked ADB arguments");

        result = await service.RunAsync(fixture.Root, _python, "ignored.exe", "android", "puzzle", "",
            false, false, false, _ => { }, windowsHd: true, targetWindow: found.Single(),
            onProbe: value => summary = value);
        using var probe = fixture.Arguments();
        var target = probe.RootElement;
        Check(result == 0 && summary == "1280×720 · OCR 2 处文字", "Connection summary lost");
        Check(target.GetProperty("platform").GetString() == "windows" &&
            target.GetProperty("hwnd").GetInt64() == 0x12345 && target.GetProperty("window_pid").GetInt32() == 234 &&
            !target.GetProperty("execute").GetBoolean() && target.GetProperty("serial").ValueKind == JsonValueKind.Null &&
            target.GetProperty("adb").ValueKind == JsonValueKind.Null, "Wrong Windows target or unsafe probe");
        result = await service.RunAsync(fixture.Root, _python, "ignored.exe", "android", "puzzle", "",
            false, false, false, _ => { }, windowsHd: true, onProbe: value => summary = value);
        Check(result == 0 && summary == "仅检查启动器", "Launcher-only probe did not use its read-only route");
    }

    private static async Task WindowsAdmin()
    {
        using var fixture = new Fixture("normal");
        var exe = Path.Combine(fixture.Root, "MaaSVWB.exe");
        var request = WindowsHdAdmin.ElevationRequest(exe, false, false);
        Check(request.UseShellExecute && request.Verb == "runas" && request.FileName == exe &&
            request.WorkingDirectory == fixture.Root && request.ArgumentList.SequenceEqual(["--windows", "--require-admin"]),
            "Elevation not restricted to the independent Windows apphost");
        var launch = WindowsHdAdmin.ElevationRequest(exe, true, true);
        Check(launch.ArgumentList.SequenceEqual(["--windows", "--require-admin", "--start-game", "--launcher-foreground"]),
            "Launch-only flags lost");
        try
        {
            WindowsHdAdmin.ElevationRequest(Path.Combine(fixture.Root, "other.exe"), false, false);
            throw new Exception("Unexpected elevation target accepted");
        }
        catch (InvalidOperationException) { }
        var result = await fixture.Service.RunAsync(fixture.Root, _python, "ignored.exe", "other-session",
            "launch", "", true, false, false, _ => { }, windowsHd: true, startup: new("launcher", Foreground: true));
        using var received = fixture.Arguments();
        var args = received.RootElement;
        Check(result == 0 && args.GetProperty("task").GetString() == "launch" &&
            args.GetProperty("launcher_foreground").GetBoolean() && args.GetProperty("execute").GetBoolean() &&
            args.GetProperty("adb").ValueKind == JsonValueKind.Null && args.GetProperty("serial").ValueKind == JsonValueKind.Null &&
            args.GetProperty("windows_start").GetString() == "launcher" &&
            args.GetProperty("daily_tasks").ValueKind == JsonValueKind.Null, "Launch-only route leaked another action");
    }

    private static async Task WindowsStartupRoutes()
    {
        using var fixture = new Fixture("normal");
        var local = Path.Combine(fixture.Root, "游戏 入口.lnk");
        var cli = Path.Combine(fixture.Root, "mumu-cli.exe");
        foreach (var config in new WindowsStartup[] {
            new("running"), new("launcher", Foreground: true),
            new("entry", local, Restart: true, Close: true), new("mumu", cli, "4"),
            new("sevo", Path.Combine(fixture.Root, "游戏 目录", "sevo.exe"), Restart: true, Close: true)
        })
        {
            var result = await fixture.Service.RunAsync(fixture.Root, _python, "ignore.exe", "other-session",
                "daily", "selection", true, false, false, _ => { },
                dailyQueue: new DailyQueue(["scan_missions"], "random_only", 1, 15),
                windowsHd: true, startup: config);
            using var received = fixture.Arguments();
            var args = received.RootElement;
            Check(result == 0 && args.GetProperty("windows_start").GetString() == config.Route, "Lost route");
            Check(args.GetProperty("daily_tasks").GetString() == "scan_missions" &&
                args.GetProperty("run_minutes").GetInt32() == 15, "Lost Windows daily queue");
            Check(args.GetProperty("adb").ValueKind == JsonValueKind.Null &&
                args.GetProperty("serial").ValueKind == JsonValueKind.Null, "Unexpected Android selection");
            Check(args.GetProperty("windows_entry").GetString() == (config.Entry == "" ? null : config.Entry),
                "Launch entry path mismatch");
            Check(args.GetProperty("mumu_index").ToString() == config.Instance, "Unexpected MuMu index");
            Check(args.GetProperty("windows_restart").GetBoolean() == config.Restart &&
                args.GetProperty("windows_close").GetBoolean() == config.Close &&
                args.GetProperty("launcher_foreground").GetBoolean() == config.Foreground, "Launch flags changed");
        }
        try
        {
            await fixture.Service.RunAsync(fixture.Root, _python, "", "", "daily", "scan", false, false, false,
                _ => { }, windowsHd: true, startup: new("mumu", cli, "4"));
            throw new InvalidOperationException("Read-only probe accepted launch flags");
        }
        catch (ArgumentException) { }
    }

    private static async Task WindowsTitleRoutes()
    {
        using var fixture = new Fixture("normal");
        var path = Path.Combine(fixture.Root, "游戏 目录", "sevo.exe");
        var cli = Path.Combine(fixture.Root, "MuMu Player", "mumu-cli.exe");
        var view = new WindowsStartupViewModel(new FrontendSettings { LauncherForeground = true,
            SevoPath = path, MuMuCli = cli, MuMuIndex = "4", WindowsRestart = true, WindowsClose = true });
        Check(view.ForDaily() is null && view.ForTitle().Route == "launcher", "Default enabled an external entry");
        Check(view.Options.Take(3).Select(x => x.Id).SequenceEqual([2, 4, 5]), "Primary routes are not grouped");
        Check(new WindowsStartupViewModel(new FrontendSettings { WindowsStartupIndex = 99 }).ForDaily() is null,
            "Unknown mode enabled a launch");
        Task<int> Launch(WindowsStartup startup) =>
            fixture.Service.RunAsync(fixture.Root, _python, "unused.exe", "other-session",
                "launch", "", true, false, false, _ => { }, windowsHd: true, startup: startup);

        foreach (var choice in view.Options)
        {
            view.Selected = choice;
            var saved = new FrontendSettings();
            view.SaveTo(saved);
            var restored = new WindowsStartupViewModel(saved);
            Check(restored.Selected == choice && saved.MuMuCli == cli && saved.SevoPath == path,
                "The saved selection or independent paths changed");
            var daily = restored.ForDaily();
            var title = restored.ForTitle();
            string?[] expectedRoutes = [null, "running", "launcher", "entry", "mumu", "sevo"];
            Check(daily?.Route == expectedRoutes[choice.Id], "Legacy settings changed meaning");
            if (choice.Id is not (2 or 4 or 5))
            {
                Check(title.Route == "launcher" && title.Entry == "", "Unexpected external title launch");
                continue;
            }
            Check(daily == (title with { Restart = true, Close = true }), "Daily options leaked or were lost");
            Check(await Launch(title) == 0, "Title launch arguments rejected");
            using var received = fixture.Arguments();
            var args = received.RootElement;
            Check(args.GetProperty("task").GetString() == "launch" && args.GetProperty("execute").GetBoolean() &&
                args.GetProperty("windows_start").GetString() == title.Route &&
                args.GetProperty("windows_entry").GetString() == (choice.Id == 5 ? path : choice.Id == 4 ? cli : null) &&
                args.GetProperty("mumu_index").ToString() == (choice.Id == 4 ? "4" : "") &&
                args.GetProperty("launcher_foreground").GetBoolean() == (choice.Id != 5) &&
                !args.GetProperty("windows_restart").GetBoolean() && !args.GetProperty("windows_close").GetBoolean() &&
                new[] { "daily_tasks", "adb", "serial" }.All(key =>
                    args.GetProperty(key).ValueKind == JsonValueKind.Null), "Title launch arguments changed");
        }
        var sevo = new WindowsStartup("sevo", path);
        foreach (var invalid in new[] { sevo with { Entry = "" }, sevo with { Entry = Path.ChangeExtension(path, ".lnk") },
            sevo with { Instance = "0" }, sevo with { Foreground = true }, sevo with { Restart = true },
            sevo with { Close = true }, new WindowsStartup("mumu", cli), new WindowsStartup("mumu", path, "0"),
            new WindowsStartup("entry", path) })
        {
            try
            {
                await Launch(invalid);
                throw new InvalidOperationException("Invalid launch configuration accepted");
            }
            catch (ArgumentException) { }
        }
    }

    private static async Task Daily()
    {
        using var fixture = new Fixture("daily");
        DailyQueue? started = null;
        var view = new DailyViewModel(_source, queue => { started = queue; return Task.CompletedTask; },
            new RelayCommand(() => { }), fixture.Root);
        var defaults = view.Snapshot();
        Check(defaults.Tasks.SequenceEqual(["login_rewards", "daily_free_pack", "park_key", "advance_solo_missions"])
            && defaults.RefreshStrategy == "random_only" && !defaults.AutoStart, "Default daily catalog");
        Check(view.Items.Where(item => !item.Enabled).Select(item => item.Task.Id).SequenceEqual([
            "dungeon_once", "park_scan", "park_guild_emote", "park_spectate", "park_oz",
            "gift_box", "free_pass", "bingo_reminder", "event_reminder"
        ]), "New activities must require explicit selection");
        var oz = view.Items.Single(i => i.Task.Id == "park_oz");
        oz.Enabled = true;
        oz.Run.Execute(null);
        Check(!oz.Enabled && !oz.Task.Available && !oz.Run.CanExecute(null) && started is null,
            "Disabled plaza battle must not run or enter the queue");
        var missions = view.Items.Single(i => i.IsMissions);
        var dungeon = view.Items.Single(i => i.Task.Id == "dungeon_once");
        dungeon.Enabled = true;
        for (var i = 0; i < 3; i++) missions.MoveUp.Execute(null);
        Check(!missions.MoveUp.CanExecute(null), "First row cannot move up");
        view.Items.Single(i => i.Task.Id == "daily_free_pack").Enabled = false;
        view.SelectedStrategy = view.RefreshStrategies.Single(s => s.Id == "never");
        view.MaxMatches = 2;
        view.RunMinutes = 18;
        view.AutoStart = true;
        view.Start.Execute(null);
        Check(started is { RefreshStrategy: "never", MaxMatches: 2, RunMinutes: 18 } &&
            started.Tasks.SequenceEqual(["advance_solo_missions", "login_rewards", "park_key", "dungeon_once"]),
            "Reordered queue or strategy lost");
        dungeon.Run.Execute(null);
        Check(started?.Tasks.SequenceEqual(["dungeon_once"]) == true, "Single run included unrelated tasks");
        var fresh = new DailyProgress();
        Check(fresh.Status(0, false).Contains("未确认"), "Missing run_finished treated as success");
        var accepted = new List<long>();
        var code = await fixture.Service.RunAsync(fixture.Root, _python, "", "test", "daily",
            "queue", true, true, false, fixture.Output.Enqueue, deckCode: "never-send", dailyQueue: view.Snapshot(),
            onDaily: update =>
            {
                if (fresh.Accept(update)) accepted.Add(update.Seq);
                view.Apply(update);
            });
        Check(accepted.SequenceEqual(new long[] { 1, 2, 3, 4 }), "Duplicate or stale daily event accepted");
        Check(code == 2 && view.End(code, false) == "部分项目未确认", "Lost daily business result");
        Check(view.Goals.Count == 3 && view.Goals[0].Status.Contains("真人") &&
              view.Results.Single().Message == "一个任务未知", "Mission summary lost");
        var match = view.Matches.Single();
        Check(match.Title.Contains("失败") && match.Title.Contains("90 秒") &&
              match.Details.Contains("2 → 4") && match.Details.Contains("7 → 未确认"),
            "Missing progress or unconfirmed goal displayed as completed");
        using var args = fixture.Arguments();
        var root = args.RootElement;
        Check(root.GetProperty("preset").ValueKind == JsonValueKind.Null &&
              root.GetProperty("daily_tasks").GetString() == "advance_solo_missions,login_rewards,park_key,dungeon_once" &&
              root.GetProperty("refresh_strategy").GetString() == "never" && root.GetProperty("auto_start").GetBoolean() &&
              root.GetProperty("max_matches").GetInt32() == 2 && root.GetProperty("run_minutes").GetInt32() == 18 &&
              root.GetProperty("solution").ValueKind == JsonValueKind.Null &&
              root.GetProperty("deck_code").ValueKind == JsonValueKind.Null &&
              !root.GetProperty("skip_completed").GetBoolean(), "Daily arguments leaked unrelated options");
        var restored = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root);
        Check(restored.AutoStart && restored.Matches.Single().Details == match.Details, "Daily settings or history lost");
        Check(restored.Snapshot().Tasks.SequenceEqual(view.Snapshot().Tasks) && restored.MaxMatches == 2 &&
            restored.RunMinutes == 18 && restored.SelectedStrategy?.Id == "never" && restored.Goals.Count == 3,
            "Saved daily list, limits or previous results missing");
        foreach (var item in restored.Items) item.Enabled = false;
        Check(!restored.HasSelection, "Empty queue was still enabled");
        var empty = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root);
        Check(!empty.HasSelection, "Empty queue unexpectedly restored defaults");
        var windows = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root, true);
        Check(windows.Snapshot().Tasks.SequenceEqual(["login_rewards"]), "Android choices leaked into Windows");
        await fixture.AssertStopped();
        using var single = new Fixture("daily");
        await single.Service.RunAsync(single.Root, _python, "", "test", "daily", "selection",
            true, false, false, single.Output.Enqueue, dailyQueue: started);
        using var singleArgs = single.Arguments();
        Check(singleArgs.RootElement.GetProperty("daily_tasks").GetString() == "dungeon_once"
            && singleArgs.RootElement.GetProperty("preset").ValueKind == JsonValueKind.Null,
            "Single daily task did not use the ordered selection");
        await single.AssertStopped();
    }

    private static async Task ScheduleAndBatch()
    {
        var id = "schedule_" + Guid.NewGuid().ToString("N");
        var plan = new DailySchedule(id, "queue", "test-serial", "", 9, 5, [1, 7], 480, 60,
            Queue: new DailyQueue(["park_key", "advance_solo_missions"], "random_then_win", 4, 25, true),
            RetryCount: 2, RetryDelayMinutes: 4, NotifyResult: true);
        Check(!(plan with { Queue = null }).Valid() && (plan with { Preset = "solo", Queue = null }).Valid(),
            "Malformed or legacy schedule validation failed");
        var stored = JsonSerializer.Serialize(plan, DailyEvent.Json);
        using var planData = JsonDocument.Parse(stored);
        var legacy = JsonSerializer.Deserialize<DailySchedule>(
            """{"id":"schedule_00000000000000000000000000000000","preset":"scan","serial":"d","adb":"","hour":9,"minute":0,"weekdays":[1],"utc_offset_minutes":480,"catch_up_minutes":60}""",
            DailyEvent.Json);
        Check(legacy is { RetryCount: 0, NotifyResult: false, RetryDelayMinutes: 3 } && legacy.Valid(),
            "Legacy plans must not send notifications or re-run");
        Check(!(plan with { RetryCount = 3 }).Valid() && !(plan with { RetryDelayMinutes = 0 }).Valid()
            && planData.RootElement.GetProperty("notify_result").GetBoolean()
            && planData.RootElement.GetProperty("retry_count").GetInt32() == 2
            && planData.RootElement.GetProperty("retry_delay_minutes").GetInt32() == 4,
            "Invalid scheduled result or retry settings");
        var queue = planData.RootElement.GetProperty("queue");
        Check(queue.GetProperty("tasks")[0].GetString() == "park_key" &&
            queue.GetProperty("refresh_strategy").GetString() == "random_then_win" &&
            queue.GetProperty("max_matches").GetInt32() == 4 && queue.GetProperty("auto_start").GetBoolean(),
            "Scheduled queue lost options");
        var target = new ScheduleTarget(Path.Combine(_source, "test root & data"), _python, "", "test-serial");
        XNamespace ns = "http://schemas.microsoft.com/windows/2004/02/mit/task";
        var xml = XDocument.Parse(DailyScheduler.TaskXml(plan, target));
        Check(xml.Descendants(ns + "Monday").Count() == 1 && xml.Descendants(ns + "Sunday").Count() == 1
            && xml.Descendants(ns + "StartBoundary").Single().Value.EndsWith("T09:05:00+08:00")
            && xml.Descendants(ns + "MultipleInstancesPolicy").Single().Value == "IgnoreNew"
            && xml.Descendants(ns + "ExecutionTimeLimit").Single().Value == "PT128M"
            && xml.Descendants(ns + "WorkingDirectory").Single().Value == target.Root
            && xml.Descendants(ns + "Arguments").Single().Value.StartsWith("\"")
            && !xml.ToString().Contains("test-serial"), "Invalid calendar task");
        var bundled = target with { Runner = Path.Combine(_source, "runner", "MaaSVWB.Runner.exe") };
        var packaged = XDocument.Parse(DailyScheduler.TaskXml(plan, bundled));
        Check(packaged.Descendants(ns + "Arguments").Single().Value == $"--task daily --schedule {id} --execute",
            "Packaged command should not require a script");
        using var fixture = new Fixture("normal");
        var folder = Directory.CreateDirectory(Path.Combine(fixture.Root, "schedules"));
        File.WriteAllText(Path.Combine(folder.FullName, id + ".json"), stored);
        var view = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }),
            fixture.Root, target: () => target);
        var schedule = view.Schedule!;
        schedule.Selected = schedule.Plans.Single();
        Check(schedule.NotifyResult && schedule.RetryCount == 2 && schedule.RetryDelayMinutes == 4
            && schedule.LastResult.Contains("还没有"), "Scheduled options or missing result not restored");
        var summaries = Directory.CreateDirectory(Path.Combine(fixture.Root, "schedule-results"));
        File.WriteAllText(Path.Combine(summaries.FullName, id + ".json"),
            JsonSerializer.Serialize(new { finished = DateTimeOffset.UtcNow, summary = "已确认 2/2 · 补跑 1 次" }));
        schedule.Refresh.Execute(null);
        Check(schedule.LastResult.Contains("已确认 2/2 · 补跑 1 次"), "Missing scheduled result");
        Check(view.SelectedStrategy?.Id == "random_only", "Selecting a schedule changed the manual queue");
        schedule.Load.Execute(null);
        Check(view.Snapshot().Tasks.SequenceEqual(plan.Queue!.Tasks) && view.SelectedStrategy?.Id == "random_then_win"
            && view.MaxMatches == 4 && view.RunMinutes == 25 && view.AutoStart, "Scheduled order or options not restored");
        view.Items[0].Enabled = false;
        Check(schedule.Selected.Queue!.Tasks.Length == 2, "Manual changes altered the saved schedule");
        schedule.New.Execute(null);
        Check(!schedule.NotifyResult && schedule.RetryCount == 0 && schedule.RetryDelayMinutes == 3
            && schedule.LastResult.Length == 0, "New schedule inherited notifications, retries or stale results");
        Check(await fixture.Service.RunAsync(fixture.Root, _python, "", "test", "puzzle", "",
            true, false, false, fixture.Output.Enqueue, batch: ["a", "b"]) == 0, "Batch failed");
        using var args = fixture.Arguments();
        Check(args.RootElement.GetProperty("batch").GetString() == "a,b"
            && args.RootElement.GetProperty("solution").ValueKind == JsonValueKind.Null,
            "Batch did not use one invocation");
        await fixture.AssertStopped();
    }

    private static async Task DisableSchedule()
    {
        using var fixture = new Fixture("normal");
        var id = "schedule_" + Guid.NewGuid().ToString("N");
        var file = Path.Combine(fixture.Root, id + ".json");
        var plan = new DailySchedule(id, "scan", "old", Path.Combine(fixture.Root, "gone", "adb.exe"),
            9, 0, [1], 480, 60, RetryCount: 1);
        File.WriteAllText(file, JsonSerializer.Serialize(plan, DailyEvent.Json));
        var calls = new List<string>();
        bool FakeTask(string name)
        {
            calls.Add(name);
            var stored = JsonSerializer.Deserialize<DailySchedule>(File.ReadAllText(file), DailyEvent.Json);
            Check(stored is { Enabled: false, RetryCount: 1, Serial: "old" }, "Local file not disabled first");
            if (calls.Count == 1) throw new UnauthorizedAccessException("denied");
            return calls.Count == 2;
        }
        var first = await DailyScheduler.DisableAsync(fixture.Root, id, FakeTask);
        Check(first is { LocalDisabled: true, TaskDisabled: false, Plan.Enabled: false }
              && first.Message.Contains("denied"), "Partial failure lost");
        var retry = await DailyScheduler.DisableAsync(fixture.Root, id, FakeTask);
        Check(retry.LocalDisabled && retry.TaskDisabled, "Disabled file prevented retry");
        var missing = await DailyScheduler.DisableAsync(fixture.Root, id, FakeTask);
        Check(missing.TaskDisabled && missing.Message.Contains("不存在"), "Missing system task was an error");
        try
        {
            await DailyScheduler.DisableAsync(fixture.Root, id + "/../other", FakeTask);
            throw new Exception("Invalid schedule ID accepted");
        }
        catch (ArgumentException) { }
        Check(calls.Count == 3 && calls.All(n => n == $"MaaSVWB-{id}"), "Wrong system task");
        File.WriteAllText(file, "{invalid");
        var invalid = await DailyScheduler.DisableAsync(fixture.Root, id, name => name == $"MaaSVWB-{id}");
        Check(!invalid.LocalDisabled && invalid.TaskDisabled && File.ReadAllText(file) == "{invalid",
              "Local error must not overwrite data or prevent system disable");
    }

    private static async Task ErrorExit()
    {
        using var fixture = new Fixture("crash");
        Check(await fixture.Start() == 7, "Lost nonzero exit code");
        Check(fixture.Output.Contains("[错误] 预期的测试错误"), "stderr was lost");
        await fixture.AssertStopped();
    }

    private static async Task CategoryRouting()
    {
        foreach (var category in new[] { "puzzle", "tracker" })
        {
            using var fixture = new Fixture("normal");
            Check(await fixture.Start(category: category, execute: false) == 0, "Category route failed");
            using var args = fixture.Arguments();
            var root = args.RootElement;
            Check(root.GetProperty("task").GetString() == category, "Wrong category");
            Check(!root.GetProperty("execute").GetBoolean(), "Read-only run became executable");
            Check(root.GetProperty("stop_file").ValueKind == JsonValueKind.Null, "Read-only run has stop marker");
            var solution = root.GetProperty("solution").GetString();
            Check(category == "puzzle" ? solution == "profile-with-spaces 测试" : solution is null, "Wrong solution routing");
            await fixture.AssertStopped();
        }
    }

    private static async Task MalformedEvents()
    {
        using var fixture = new Fixture("malformed");
        Check(await fixture.Start() == 0, "Malformed event killed the output reader");
        Check(fixture.Output.Any(line => line.StartsWith("[事件格式错误]")), "Missing JSON diagnostic");
        Check(fixture.Output.Any(line => line.StartsWith("[事件字段错误]")), "Missing field diagnostic");
        Check(fixture.Snapshots.Count == 1 && fixture.Output.Contains("最后一行输出"), "Subsequent valid output lost");
    }

    private static async Task GracefulStop()
    {
        using var fixture = new Fixture("graceful");
        var run = fixture.Start();
        await fixture.Ready.Task.WaitAsync(TimeSpan.FromSeconds(10));
        await fixture.Service.StopAsync();
        Check(await run == 130 && fixture.Service.WasStopped, "Graceful stop was not reported");
        await fixture.AssertStopped();
    }

    private static async Task ForcedStop()
    {
        using var fixture = new Fixture("ignore-stop");
        var run = fixture.Start();
        await fixture.Ready.Task.WaitAsync(TimeSpan.FromSeconds(10));
        await fixture.Service.StopAsync();
        Check(await run != 0 && fixture.Service.WasStopped, "Forced stop was not reported");
        await fixture.AssertStopped();
    }

    private static async Task Cancellation()
    {
        using var fixture = new Fixture("cancel");
        using var cancellation = new CancellationTokenSource();
        var run = fixture.Start(cancellation.Token);
        await fixture.Ready.Task.WaitAsync(TimeSpan.FromSeconds(10));
        cancellation.Cancel();
        try
        {
            await run;
            throw new InvalidOperationException("Cancellation did not propagate");
        }
        catch (OperationCanceledException) { }
        await fixture.AssertStopped();
    }

    private static async Task Disposal()
    {
        using var fixture = new Fixture("dispose");
        var run = fixture.Start();
        await fixture.Ready.Task.WaitAsync(TimeSpan.FromSeconds(10));
        fixture.Service.Dispose();
        Check(await run != 0, "Disposed child exited successfully");
        await fixture.AssertStopped();
    }

    private static async Task ConcurrentRun()
    {
        using var fixture = new Fixture("graceful");
        var first = fixture.Start();
        await fixture.Ready.Task.WaitAsync(TimeSpan.FromSeconds(10));
        try
        {
            await fixture.Start();
            throw new InvalidOperationException("Concurrent run was accepted");
        }
        catch (InvalidOperationException error) when (error.Message == "已有任务正在运行。") { }
        await fixture.Service.StopAsync();
        Check(await first == 130, "Second run disturbed the first process");
        await fixture.AssertStopped();
    }

    private static async Task FailedStart()
    {
        using var fixture = new Fixture("normal");
        try
        {
            await fixture.Start(python: Path.Combine(fixture.Root, "missing-python"));
            throw new InvalidOperationException("Missing executable was accepted");
        }
        catch (System.ComponentModel.Win32Exception) { }
        Check(!fixture.Service.IsRunning, "Failed start left the service busy");
        Check(await fixture.Start() == 0, "Service could not recover after a failed start");
        await fixture.AssertStopped();
    }

    private sealed class Fixture : IDisposable
    {
        private int _disposed;
        public string Root { get; } = Path.GetFullPath(Path.Combine(Path.GetTempPath(), $"maasvwb-integration-{Guid.NewGuid():N} 子进程"));
        public AutomationService Service { get; } = new();
        public ConcurrentQueue<string> Output { get; } = new();
        public ConcurrentQueue<TrackerSnapshot> Snapshots { get; } = new();
        public TaskCompletionSource Ready { get; } = new(TaskCreationOptions.RunContinuationsAsynchronously);

        public Fixture(string mode)
        {
            Directory.CreateDirectory(Path.Combine(Root, "tools"));
            File.Copy(Path.Combine(_source, "tests", "fixtures", "automation_child.py"), Path.Combine(Root, "tools", "run_android.py"));
            File.WriteAllText(Path.Combine(Root, "source-root.txt"), _source);
            File.WriteAllText(Path.Combine(Root, "mode.txt"), mode);
            Service.TrackerUpdated += (_, snapshot) => Snapshots.Enqueue(snapshot);
            Fixtures.TryAdd(Root, this);
        }

        public Task<int> Start(CancellationToken cancellation = default, string? python = null,
            string category = "dungeon", bool execute = true) => Service.RunAsync(
            Root, python ?? _python, Path.Combine(Root, "模拟器 adb.exe"), "serial with spaces",
            category, "profile-with-spaces 测试", execute, true, true,
            line => { Output.Enqueue(line); if (line.Contains("子进程就绪")) Ready.TrySetResult(); },
            battleCount: 3, deckCode: "牌组分享 2.5.test.test", cancellationToken: cancellation);

        public JsonDocument Arguments() => JsonDocument.Parse(File.ReadAllText(Path.Combine(Root, "arguments.json")));

        public async Task AssertStopped()
        {
            Check(!Service.IsRunning, "Service is still running");
            using var args = Arguments();
            Check(!File.Exists(args.RootElement.GetProperty("stop_file").GetString()), "Stop marker was not cleaned up");
            await AssertExited(args.RootElement.GetProperty("pid").GetInt32());
            var descendant = Path.Combine(Root, "descendant.pid");
            if (File.Exists(descendant)) await AssertExited(int.Parse(File.ReadAllText(descendant)));
        }

        private static async Task AssertExited(int pid)
        {
            // Kill(entireProcessTree) is asynchronous for descendants.
            var deadline = Stopwatch.StartNew();
            while (Alive(pid) && deadline.Elapsed < TimeSpan.FromSeconds(3))
                await Task.Delay(20);
            Check(!Alive(pid), $"Process {pid} leaked after termination");
        }

        private static bool Alive(int pid)
        {
            try { using var process = Process.GetProcessById(pid); return !process.HasExited; }
            catch (ArgumentException) { return false; }
        }

        public void Dispose()
        {
            if (Interlocked.Exchange(ref _disposed, 1) != 0) return;
            Fixtures.TryRemove(Root, out _);
            Service.Dispose();
            var descendant = Path.Combine(Root, "descendant.pid");
            if (File.Exists(descendant))
            {
                try { using var process = Process.GetProcessById(int.Parse(File.ReadAllText(descendant))); if (!process.HasExited) process.Kill(true); }
                catch (ArgumentException) { }
            }
            var temporary = Path.TrimEndingDirectorySeparator(Path.GetFullPath(Path.GetTempPath()));
            var comparison = StringComparison.OrdinalIgnoreCase;
            if (!string.Equals(Path.GetDirectoryName(Root), temporary, comparison)
                || !Path.GetFileName(Root).StartsWith("maasvwb-integration-", StringComparison.Ordinal))
                throw new InvalidOperationException($"Refusing to delete unexpected test path: {Root}");
            Directory.Delete(Root, recursive: true);
        }
    }
}
