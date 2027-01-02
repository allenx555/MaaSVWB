using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text.Json;
using System.Xml.Linq;
using Avalonia.Controls.Documents;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using MaaSVWB.Desktop.Views;
using static MaaSVWB.Desktop.Services.AutomationRequest;

// No UI or additional test packages: run the production service against a real
// Python child, using its real CLI parser and event emitter.
internal static partial class Program
{
    private static string _source = "";
    private static string _python = "";
    private static readonly ConcurrentDictionary<string, Fixture> Fixtures = new();

    public static async Task<int> Main(string[] args)
    {
        if (args is ["devices", "-l"])
        {
            Console.WriteLine("List of devices attached\n127.0.0.1:5555\tdevice product:fixture");
            return 0;
        }
        if (args is ["--test-desktop-instance", var id]) return DesktopInstanceChild(Guid.Parse(id));
        if (args.Length is 3 or 4 && args[0] == "--validate-decks")
            return ValidateDecks(args[1], args[2], args.ElementAtOrDefault(3));
        if (args.Length != 2 && (args.Length != 3 || args[2] is not ("--tracker" or "--control" or "--windows" or "--android" or "--dungeon" or "--updates")))
            throw new ArgumentException("Expected source root and Python executable, optionally --tracker, --control, --windows, --android, --dungeon or --updates");
        _source = Path.GetFullPath(args[0]);
        _python = Path.GetFullPath(args[1]);
        var control = new (string Name, Func<Task> Run)[]
        {
            ("desktop control script, task lifecycle and history", ControlDesktop),
            ("local pipe commands, live logs and disconnects", LocalControl),
        };
        var windows = new (string Name, Func<Task> Run)[]
        {
            ("Windows daily refresh, connection, cold start and cancellation", WindowsDailyConnection),
            ("Windows HD listing and read-only connection without ADB", WindowsHd),
            ("Windows HD admin flags and launch-only command", WindowsAdmin),
            ("Windows HD daily route selection without a running client", WindowsStartupRoutes),
            ("Steam and Epic listing, read-only probe, title, puzzle and daily requests", StoreRequests),
            ("desktop arguments to Python replay and result", PlatformRoundTrip),
            ("HD and Android daily resolution, finish options and export", DailyResolutionOptions),
            ("HD settings preserve the selected route and isolate title-only launches", WindowsTitleRoutes),
        };
        var android = new (string Name, Func<Task> Run)[]
        {
            ("MuMu ADB installation and running player discovery", MuMuAdbDiscovery),
            ("Android ADB refresh, override and saved settings", AdbRefresh),
            ("Android auto-run with a saved offline MuMu device", AndroidColdStart),
            ("Android MuMu startup and daily advanced options", AndroidDailyOptions),
            ("Android target selection and read-only probes", AndroidSelection),
            ("daily queue, strategy, deduplication and partial outcome", Daily),
            ("independent language choices, task identity and multilingual history", LanguageTests),
            ("grouped daily options, legacy ordering and launch modes", DailyGroups),
            ("calendar trigger and one batch process", ScheduleAndBatch),
        };
        var dungeon = new (string Name, Func<Task> Run)[]
        {
            ("dungeon profile discovery and shared deck selection", DungeonProfiles),
            ("dungeon deck from desktop settings to Python", DungeonDeckArguments),
            ("shared solution tab keeps puzzle and tutorial selections", SolutionTabSelection),
            ("checked puzzles and tutorials reach the Runner in catalog order", SolutionMultiSelection),
            ("task logs separate failure reasons from traceback lines", LogFailureReasons),
            ("task log TXT and screenshot ZIP stay separate from daily history", TaskLogExport),
            ("diagnostic ZIP prioritizes recent failures and bounds screenshot count and bytes", DiagnosticZipLimits),
            ("solution, dungeon and tracker CLI routing", CategoryRouting),
        };
        var updates = new (string Name, Func<Task> Run)[]
        {
            ("settings maintenance and updates", MaintenanceTests.RunAsync),
            ("debug image age, shared size limit and safe deletion", DiagnosticRetentionLimits),
            ("unreadable settings suspend automatic cleanup", UnreadableCleanupSettings),
            ("automatic cleanup only uses saved preferences", SavedCleanupSettings),
            ("automatic cleanup during long runs, exports and shutdown", PeriodicDiagnosticCleanup),
            ("Raw release catalog, API fallback and cancellation", DesktopUpdateTests.CatalogAsync),
            ("GitHub update selection, download and confirmation", DesktopUpdateTests.DownloadAsync),
            ("staged desktop, Runner and Agent checks before update", DesktopUpdateTests.RuntimeAsync),
            ("portable update, backup and rollback", DesktopUpdateTests.InstallAsync),
            ("update announcement appears once for the installed release", DesktopUpdateTests.NoticeAsync),
        };
        var tests = new (string Name, Func<Task> Run)[]
        {
            ("release upgrades and custom runtime settings", ReleaseUpgrade),
            ("desktop themes, contrast and accent changes", Appearance),
            ("desktop settings, shortcuts and daily presets", DesktopOptions),
            ("single desktop across processes and admin hand-off", SingleDesktop),
            ("arguments and Python events", ArgumentsAndEvents),
            ("disable by schedule ID with missing paths and retry after access denial", DisableSchedule),
            ("stderr and nonzero exit", ErrorExit),
            ("malformed events do not break the output reader", MalformedEvents),
            ("graceful stop and marker cleanup", GracefulStop),
            ("unresponsive child and descendants are killed", ForcedStop),
            ("cancellation waits for child cleanup", Cancellation),
            ("desktop disposal kills child and descendants", Disposal),
            ("concurrent run is rejected", ConcurrentRun),
            ("failed start permits a later run", FailedStart),
        };
        tests = args.Length == 2 ? [windows[0], .. control, .. tests, .. updates, .. dungeon, .. android, .. windows.Skip(1), .. TrackerTests]
            : args[2] switch { "--control" => control, "--windows" => windows, "--android" => android,
                "--dungeon" => dungeon, "--updates" => updates, _ => TrackerTests };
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
        UpgradeTests.Run();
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
            File.Copy(Path.Combine(_source, "assets", "catalog", "automation_tasks.json"),
                Path.Combine(root, "catalog", "automation_tasks.json"));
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
            try
            {
                ProjectLocator.ActiveRuntime(first.Root, second.Root, second.Runner);
                throw new Exception("Allowed a new runtime with the old catalog");
            }
            catch (InvalidOperationException error) when (error.Message.Contains("重启")) { }
            Check(ProjectLocator.ActiveRuntime(_source, _source, _python) == (_source, _python),
                "Changing only the interpreter must not require a restart");
            var switched = ProjectLocator.RuntimeForSettings(_source, first.Runner, first.Root);
            Check(switched == (_source, ProjectLocator.FindPython(_source)), "Old Runner followed a directory change");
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
            await fixture.Service.RunAsync((fixture.Root, _python), new(),
                new Execute("puzzle", SolutionId: "puzzle_001"), _ => { });
            throw new Exception("Android execution was allowed without a target");
        }
        catch (ArgumentException e) when (e.Message == "请先选择安卓设备。") { }
        Check(!File.Exists(Path.Combine(fixture.Root, "arguments.json")), "Unexpected child");
        Check(await fixture.Service.RunAsync((fixture.Root, _python), new(), new Probe(), _ => { }, saveDraw: true) == 0,
            "Read-only probe was blocked");
        using var probe = fixture.Arguments();
        Check(!probe.RootElement.GetProperty("execute").GetBoolean() && probe.RootElement.GetProperty("save_draw").GetBoolean() &&
            probe.RootElement.GetProperty("stop_file").ValueKind == JsonValueKind.Null, "Probe was executable");
    }

    private static async Task WindowsHd()
    {
        using var fixture = new Fixture("normal");
        var found = new List<GameWindow>();
        string? summary = null;
        var service = fixture.Service;
        var runtime = (fixture.Root, _python);
        var windows = new RunnerTarget("ignored.exe", "android", Platform: RunnerPlatform.Windows);
        var result = await service.RunAsync(runtime, windows, new ListWindows(), _ => { }, saveDraw: true, onWindow: found.Add);
        Check(result == 0 && found.Single() == new GameWindow(0x12345, 234), "Window event lost");
        using var search = fixture.Arguments();
        var query = search.RootElement;
        Check(query.GetProperty("list_windows").GetBoolean() && !query.GetProperty("save_draw").GetBoolean()
            && query.GetProperty("adb").ValueKind == JsonValueKind.Null
            && query.GetProperty("serial").ValueKind == JsonValueKind.Null, "Discovery leaked drawing or ADB arguments");

        result = await service.RunAsync(runtime, windows with { Window = found.Single() }, new Probe(),
            _ => { }, saveDraw: true, onProbe: value => summary = value);
        using var probe = fixture.Arguments();
        var target = probe.RootElement;
        Check(result == 0 && summary == "1280×720 · OCR 2 处文字", "Connection summary lost");
        Check(target.GetProperty("platform").GetString() == "windows" &&
            target.GetProperty("hwnd").GetInt64() == 0x12345 && target.GetProperty("window_pid").GetInt32() == 234 &&
            !target.GetProperty("execute").GetBoolean() && target.GetProperty("save_draw").GetBoolean() &&
            target.GetProperty("serial").ValueKind == JsonValueKind.Null &&
            target.GetProperty("adb").ValueKind == JsonValueKind.Null, "Wrong Windows target or unsafe probe");
        result = await service.RunAsync(runtime, windows, new Probe(), _ => { }, saveDraw: true,
            onWindow: found.Add, onProbe: value => summary = value);
        Check(found.Count == 1 && !new Probe().BuildArguments(windows, "").Contains("--list-windows"),
            "An event subscription changed the probe into discovery");
        using var launcher = fixture.Arguments();
        Check(result == 0 && summary == "仅检查启动器" && !launcher.RootElement.GetProperty("save_draw").GetBoolean(),
            "Launcher-only probe did not use its read-only route");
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
        var result = await fixture.Service.RunAsync((fixture.Root, _python),
            new("ignored.exe", "other-session", Platform: RunnerPlatform.Windows, Startup: new("launcher", Foreground: true)),
            new Launch(), _ => { }, saveDraw: true);
        using var received = fixture.Arguments();
        var args = received.RootElement;
        Check(result == 0 && args.GetProperty("task").GetString() == "launch" &&
            args.GetProperty("launcher_foreground").GetBoolean() && args.GetProperty("execute").GetBoolean() &&
            args.GetProperty("adb").ValueKind == JsonValueKind.Null && args.GetProperty("serial").ValueKind == JsonValueKind.Null &&
            args.GetProperty("windows_start").GetString() == "launcher" && !args.GetProperty("save_draw").GetBoolean() &&
            args.GetProperty("daily_tasks").ValueKind == JsonValueKind.Null, "Launch-only route leaked another action");
    }

    private static Task WindowsStartupRoutes()
    {
        var target = new RunnerTarget(Platform: RunnerPlatform.Windows, Startup: new("launcher"));
        var queue = new DailyQueue(["scan_missions"], "random_only", 1, 15, AutoStart: true);
        var daily = new Execute("daily", DailyQueue: queue);
        try
        {
            new Probe().BuildArguments(target, "ignored");
            throw new InvalidOperationException("Read-only probe accepted launch flags");
        }
        catch (ArgumentException) { }
        foreach (var config in new WindowsStartup[] {
            new("running"), new("launcher", Foreground: true), new("launcher", Restart: true, Close: true),
            new("mumu", Foreground: true, Restart: true, Close: true)
        })
        {
            var args = daily.BuildArguments(target with { Startup = config }, "daily.stop");
            var expected = new List<string> { "--platform", "windows", "--windows-start", config.Route };
            if (config.Foreground) expected.Add("--launcher-foreground");
            if (config.Restart) expected.Add("--windows-restart");
            if (config.Close) expected.Add("--windows-close");
            expected.AddRange(["--task", "daily", "--daily-tasks", "scan_missions", "--refresh-strategy",
                "random_only", "--max-matches", "1", "--run-minutes", "15", "--execute", "--stop-file", "daily.stop"]);
            Check(args.SequenceEqual(expected), $"Daily arguments changed for {config.Route}");
        }
        return Task.CompletedTask;
    }

    private static async Task PlatformRoundTrip()
    {
        using var fixture = new Fixture("platform");
        var request = new Execute("daily", DailyQueue: new(["scan_missions"], "never", 1, 1));
        foreach (var platform in Enum.GetValues<RunnerPlatform>())
        {
            var target = platform == RunnerPlatform.Android ? new RunnerTarget(Serial: "offline")
                : new RunnerTarget(Platform: platform, Window: new(123, 456));
            Check(!new Probe().UsesForeground(target) && !new Execute("tracker").UsesForeground(target)
                && request.UsesForeground(target) == target.IsPc, "Incorrect foreground access");
            var progress = new DailyProgress();
            var code = await fixture.Service.RunAsync((fixture.Root, _python), target, request, fixture.Output.Enqueue,
                onDaily: update => progress.Accept(update));
            Check(code == 0 && progress.MatchesExit(code) && progress.Final?.Platform == platform.CliValue()
                && progress.Final.Region == (target.International ? "global" : "cn")
                && progress.Final.UiLocale == MaaSVWB.Desktop.I18n.Locale && progress.Final.GameLocale == "zh-Hans"
                && progress.Final.Message == MaaSVWB.Desktop.I18n.Tr("run.result.succeeded")
                && progress.Final.MessageKey == "run.result.succeeded" && progress.Final.Level == "success",
                $"Platform mismatch for {platform} {string.Join(Environment.NewLine, fixture.Output)}");
        }
    }

    private static async Task StoreRequests()
    {
        foreach (var platform in new[] { RunnerPlatform.Steam, RunnerPlatform.Epic })
            await CheckStoreRequests(platform);
    }

    private static async Task CheckStoreRequests(RunnerPlatform platform)
    {
        var store = platform.CliValue();
        var other = platform == RunnerPlatform.Epic ? "steam" : "epic";
        using var fixture = new Fixture("normal");
        var selected = new GameWindow(0x12345, 234);
        var target = new RunnerTarget(Platform: platform);
        var view = new WindowsStartupViewModel(new FrontendSettings
        {
            WindowsStartupIndex = 2, WindowsLoginPlatform = "ios", LauncherForeground = true,
            WindowsRestart = true, WindowsClose = true
        }, platform);
        Check(view.ForDaily() is null && !view.ShowLoginPlatform && view.ForTitle() == new WindowsStartup(store),
            $"{platform} picked up a NetEase launch policy");
        view.SetDailyEnabled(true);
        foreach (var request in new AutomationRequest[] { new ListWindows(), new Probe(), new Launch(),
            new Execute("puzzle", SolutionId: "puzzle_047"), new Execute("daily", DailyQueue: new(["scan_missions"], "never", 1, 1)) })
        {
            var route = request switch
            {
                Launch => target with { Startup = view.ForTitle() },
                Execute { Category: "daily" } => target with { Startup = view.ForDaily() },
                ListWindows => target,
                _ => target with { Window = selected },
            };
            var hdr = HdrCheck.Unknown;
            var result = await fixture.Service.RunAsync((fixture.Root, _python), route, request, fixture.Output.Enqueue,
                onHdr: value => hdr = value);
            Check(result == 0, $"{platform} arguments rejected: {string.Join(", ", fixture.Output)}");
            Check(hdr == (request is ListWindows ? HdrCheck.Unknown : HdrCheck.AutoOff),
                $"{platform} HDR event was not received for the selected request");
            using var received = fixture.Arguments();
            var args = received.RootElement;
            Check(args.GetProperty("platform").GetString() == store
                && args.GetProperty("windows_start").GetString() == route.Startup?.Route
                && args.GetProperty("windows_login_platform").ValueKind == JsonValueKind.Null
                && !args.GetProperty("probe_launcher").GetBoolean()
                && !args.GetProperty("launcher_foreground").GetBoolean()
                && !args.TryGetProperty("windows_entry", out _)
                && !args.TryGetProperty("mumu_index", out _)
                && args.GetProperty("adb").ValueKind == JsonValueKind.Null
                && args.GetProperty("serial").ValueKind == JsonValueKind.Null
                && !args.GetProperty("detect_mumu").GetBoolean(), $"{platform} got Android or HD flags");
        }
        var report = DiagnosticReport.Format(DateTimeOffset.Now, "开发版", platform, "puzzle", "blocked",
            RuntimeCheck.NotRun, null, hdr: HdrCheck.Enabled);
        Check(report.Contains(platform.Title()) && report.Contains("请关闭自动 HDR 后重启游戏")
            && !report.Contains(fixture.Root), $"Incorrect or unsafe {platform} HDR report");
        Check(ActivityLine.Parse("[警告] 检测到自动 HDR 已开启，已停止任务。", DateTimeOffset.Now).Tone == "warning",
            "HDR warning was not highlighted");
        foreach (var invalid in new (AutomationRequest request, RunnerTarget target)[] {
            (new Probe(), target), (new Launch(), target with { Startup = new(other) }), (new ListWindows(), target with { Serial = "127.0.0.1:16384" }),
            (new Launch(), target with { Startup = new("launcher") }),
            (new Launch(), target with { Startup = new("mumu") }),
            (new Launch(), target with { Platform = RunnerPlatform.Windows, Startup = new(store) }),
            (new Launch(), target with { Startup = new(store, Foreground: true) }),
            (new Launch(), target with { Startup = new(store, LoginPlatform: "ios") }) })
        {
            try
            {
                invalid.request.BuildArguments(invalid.target, "title.stop");
                throw new InvalidOperationException("Cross-client option accepted");
            }
            catch (ArgumentException) { }
        }
    }

    private static Task WindowsTitleRoutes()
    {
        var path = Path.Combine(_source, "游戏 目录", "sevo.exe");
        var cli = Path.Combine(_source, "MuMu Player", "mumu-cli.exe");
        var view = new WindowsStartupViewModel(new FrontendSettings { LauncherForeground = true,
            WindowsRestart = true, WindowsClose = true });
        Check(view.ForDaily() is null && view.ForTitle().Route == "mumu", "Unexpected default HD policy");
        Check(view.Options.Select(x => x.Id).SequenceEqual([0, 1, 2]), "Unexpected HD launch route");
        foreach (var id in new[] { 3, 5, 6, 99 })
        {
            var saved = new FrontendSettings { WindowsStartupIndex = id, WindowsEntry = path, SevoPath = path,
                MuMuCli = cli, MuMuIndex = "4", SteamAutoStart = true };
            var legacy = new WindowsStartupViewModel(saved);
            Check(legacy.ForDaily() is null && legacy.Selected.Id == 0, "Hidden legacy entry enabled a launch");
            legacy.SaveTo(saved);
            Check(saved.WindowsStartupIndex == 0 && saved.SteamAutoStart && saved.SevoPath == path
                && saved.WindowsEntry == path && saved.MuMuCli == cli && saved.MuMuIndex == "4",
                "Retiring a route erased unrelated settings");
        }
        static List<string> Title(WindowsStartup startup) =>
            new Launch().BuildArguments(new(Platform: RunnerPlatform.Windows, Startup: startup), "title.stop");
        var migrated = new WindowsStartupViewModel(new FrontendSettings
            { WindowsStartupIndex = 4, MuMuCli = cli, MuMuIndex = "4" });
        Check(migrated.Selected.Id == 2 && migrated.ForDaily() is { Route: "mumu", MuMuIndex: "4" }
            && Title(migrated.ForTitle()).SequenceEqual(
                ["--platform", "windows", "--windows-start", "mumu", "--windows-entry", cli, "--mumu-index", "4",
                 "--task", "launch", "--execute", "--stop-file", "title.stop"]), "Lost legacy HD MuMu target");
        migrated.UseAutomaticMuMu.Execute(null);
        Check(!migrated.HasMuMuOverride && !Title(migrated.ForTitle()).Contains("--windows-entry"),
            "Automatic HD detection retained a manual target");
        migrated.UseMuMu = false;
        migrated.SetDailyEnabled(false);
        var disabled = new FrontendSettings();
        migrated.SaveTo(disabled);
        var reopened = new WindowsStartupViewModel(disabled);
        reopened.SetDailyEnabled(true);
        Check(reopened.ForDaily()?.Route == "launcher" && reopened.ForTitle().Route == "launcher",
            "Enabling daily startup silently enabled MuMu again");
        var legacyLauncher = new WindowsStartupViewModel(new FrontendSettings { WindowsStartupIndex = 2 });
        Check(legacyLauncher.ForDaily() is { Route: "launcher", Foreground: false },
            "Upgrading a launcher-only list enabled the emulator");
        foreach (var choice in view.Options)
        {
            view.Selected = choice;
            var saved = new FrontendSettings();
            view.SaveTo(saved);
            var restored = new WindowsStartupViewModel(saved);
            Check(restored.Selected == choice && Title(restored.ForTitle()).SequenceEqual(
                ["--platform", "windows", "--windows-start", "mumu", "--launcher-foreground",
                 "--task", "launch", "--execute", "--stop-file", "title.stop"]), "Title route changed with daily settings");
        }
        foreach (var platform in new[] { "android", "ios", "current" })
        {
            view.LoginPlatform = view.LoginPlatforms.Single(x => x.Id == platform);
            foreach (var choice in view.Options)
            {
                view.Selected = choice;
                var saved = new FrontendSettings();
                view.SaveTo(saved);
                var restored = new WindowsStartupViewModel(saved);
                Check(restored.LoginPlatform.Id == platform && restored.ShowLoginPlatform == (choice.Id != 0),
                    "Login platform lost or shown for manual connection");
                Check(!Title(restored.ForTitle()).Contains("--windows-login-platform"), "Title launch selected a server");
                if (restored.ForDaily() is not { } config) continue;
                var args = new Execute("daily", DailyQueue: new(["login_rewards"], "never", 1, 1))
                    .BuildArguments(new(Platform: RunnerPlatform.Windows, Startup: config), "daily.stop");
                var index = args.IndexOf("--windows-login-platform");
                Check(platform == "current" ? index == -1 : index > 0 && args[index + 1] == platform,
                    "Wrong login platform for " + config.Route);
            }
        }
        Check(new WindowsStartupViewModel(new FrontendSettings { WindowsLoginPlatform = "unknown" })
            .LoginPlatform.Id == "current", "Unknown setting changed server");
        foreach (var invalid in new WindowsStartup[] {
            new("entry"), new("sevo"), new("mumu", MuMuCli: cli), new("mumu", MuMuIndex: "0"),
            new("mumu", MuMuCli: path, MuMuIndex: "0"), new("mumu", MuMuCli: cli, MuMuIndex: "-1"),
            new("launcher", MuMuCli: cli, MuMuIndex: "0"), new("steam", MuMuCli: cli, MuMuIndex: "0") })
        {
            try
            {
                invalid.AddArguments([]);
                throw new InvalidOperationException("Invalid launch configuration accepted");
            }
            catch (ArgumentException) { }
        }
        return Task.CompletedTask;
    }

    private static async Task Daily()
    {
        using var fixture = new Fixture("daily");
        DailyQueue? started = null;
        var view = new DailyViewModel(_source, queue => { started = queue; return Task.CompletedTask; },
            new RelayCommand(() => { }), fixture.Root);
        var defaults = view.Snapshot();
        Check(defaults.Tasks.SequenceEqual(["login_rewards", "daily_free_pack", "park_key", "free_pass", "advance_solo_missions",
                "park_guild_emote", "park_spectate"])
            && defaults.RunMinutes == 10 && defaults.RefreshStrategy == "random_only" && !defaults.AutoStart, "Default daily catalog");
        Check(view.RefreshStrategies.Select(s => s.Label).SequenceEqual(["刷新阶位对战的任务", "刷新寻找高价值任务", "不进行刷新"])
            && view.SelectedStrategy == view.RefreshStrategies[0], "Unexpected mission refresh options");
        var rewards = view.Items.Single(i => i.Id == "rewards");
        Check(rewards.Options.Select(o => o.Task.Id).SequenceEqual(
                ["login_rewards", "daily_free_pack", "park_key", "gift_box", "free_pass"])
            && rewards.Options.Single(o => o.Task.Id == "free_pass").Task.Label == "通行证奖励", "Unexpected rewards");
        Check(view.Items.Select(i => i.Id).SequenceEqual(["rewards", "advance_solo_missions", "dungeon_once", "park_weekly"])
            && view.CountText == "已勾选 3 / 4", "Unexpected top-level tasks");
        var park = view.Items.Single(i => i.Id == "park_weekly");
        var oz = park.Options.Single(i => i.Task.Id == "park_oz");
        oz.Selected = true;
        Check(!oz.Selected && !oz.Task.Available && !view.Snapshot().Tasks.Contains("park_oz"),
            "Disabled plaza battle entered the queue");
        park.Enabled = false;
        var missions = view.Items.Single(i => i.IsMissions);
        var dungeon = view.Items.Single(i => i.Id == "dungeon_once");
        Check(dungeon.Summary.Contains("1 胜"), "Daily dungeon must require one victory");
        dungeon.Enabled = true;
        for (var i = 0; i < 3; i++) missions.MoveUp.Execute(null);
        Check(!missions.MoveUp.CanExecute(null), "First row cannot move up");
        rewards.Options.Single(o => o.Task.Id == "daily_free_pack").Selected = false;
        view.SelectedStrategy = view.RefreshStrategies.Single(s => s.Id == "low_coins");
        view.MaxMatches = 2;
        view.RunMinutes = 18;
        view.AutoStart = true;
        view.Start.Execute(null);
        Check(started is { RefreshStrategy: "low_coins", MaxMatches: 2, RunMinutes: 18 } &&
            started.Tasks.SequenceEqual(["advance_solo_missions", "login_rewards", "park_key", "free_pass", "dungeon_once"]),
            "Reordered queue or strategy lost");
        var fresh = new DailyProgress();
        Check(fresh.Status(0, false).Contains("未确认"), "Missing run_finished treated as success");
        var failed = new DailyProgress();
        var begin = new DailyEvent(1, "failed-run", 1, "run_started", "开始执行计划", null, null, null, null, DateTimeOffset.Now);
        const string failure = "执行失败 · 资源加载失败";
        Check(failed.Accept(begin) && failed.Accept(begin with { Seq = 2, Event = "run_finished", State = "failed", Message = failure })
            && failed.Status(1, false) == failure && failed.Status(3, false).Contains("未确认")
            && failed.Status(1, true) == "日常已停止", "Lost or misattributed a daily failure");
        var accepted = new List<long>();
        var code = await fixture.Service.RunAsync((fixture.Root, _python), new(Serial: "test"),
            new Execute("daily", DailyQueue: view.Snapshot(), DeckCode: "never-send"), fixture.Output.Enqueue,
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
              root.GetProperty("daily_tasks").GetString() == "advance_solo_missions,login_rewards,park_key,free_pass,dungeon_once" &&
              root.GetProperty("refresh_strategy").GetString() == "low_coins" && root.GetProperty("auto_start").GetBoolean() &&
              root.GetProperty("max_matches").GetInt32() == 2 && root.GetProperty("run_minutes").GetInt32() == 18 &&
              root.GetProperty("solution").ValueKind == JsonValueKind.Null &&
              root.GetProperty("deck_code").ValueKind == JsonValueKind.Null &&
              !root.GetProperty("skip_completed").GetBoolean(), "Daily arguments leaked unrelated options");
        var restored = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root);
        Check(restored.AutoStart && restored.Matches.Single().Details == match.Details, "Daily settings or history lost");
        Check(restored.Snapshot().Tasks.SequenceEqual(view.Snapshot().Tasks) && restored.MaxMatches == 2 &&
            restored.RunMinutes == 18 && restored.SelectedStrategy?.Id == "low_coins" && restored.Goals.Count == 3,
            "Saved daily list, limits or previous results missing");
        Check(restored.LoadQueue(defaults with { RefreshStrategy = "never" }) && restored.SelectedStrategy?.Label == "不进行刷新"
            && restored.Snapshot().RefreshStrategy == "never", "An old opt-out enabled automatic refresh");
        restored.SelectedStrategy = restored.RefreshStrategies[0];
        Check(restored.Snapshot().RefreshStrategy == "random_only", "Legacy policy persisted after explicit selection");
        foreach (var item in restored.Items) item.Enabled = false;
        Check(!restored.HasSelection, "Empty queue was still enabled");
        var empty = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root);
        Check(!empty.HasSelection, "Empty queue unexpectedly restored defaults");
        var windows = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root, RunnerPlatform.Windows);
        Check(windows.RunMinutes == 10 && windows.Snapshot().Tasks.SequenceEqual(
                ["login_rewards", "free_pass", "park_guild_emote", "park_spectate"]),
            "Android choices leaked into Windows");
        windows.Items.Single(i => i.Id == "park_weekly").Enabled = false;
        windows.Items.Single(i => i.Id == "rewards").Options.Single(i => i.Task.Id == "free_pass").Selected = false;
        windows.Items.Single(i => i.Id == "rewards").Options.Single(i => i.Task.Id == "daily_free_pack").Selected = true;
        var saved = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root, RunnerPlatform.Windows);
        Check(saved.Snapshot().Tasks.SequenceEqual(["login_rewards", "daily_free_pack"]),
            "Windows defaults replaced the saved selection");
        await fixture.AssertStopped();
    }

    private static async Task ScheduleAndBatch()
    {
        ScheduleTests.Run();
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
        using var fixture = new Fixture("history");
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
        Check(view.Snapshot().Tasks.SequenceEqual(plan.Queue!.Tasks) && view.Snapshot().RefreshStrategy == "random_then_win"
            && view.SelectedStrategy is null && view.StrategyLabel?.Contains("旧版") == true
            && view.MaxMatches == 4 && view.RunMinutes == 25 && view.AutoStart, "Scheduled order or options not restored");
        view.Items[0].Enabled = false;
        Check(schedule.Selected.Queue!.Tasks.Length == 2, "Manual changes altered the saved schedule");
        schedule.Selected = plan with { Queue = plan.Queue! with { Tasks = ["park_scan", "park_spectate", "event_reminder"] } };
        schedule.Load.Execute(null);
        Check(schedule.SnapshotText.Contains("1 项") && view.Snapshot().Tasks.SequenceEqual(["park_spectate"])
            && view.RunMinutes == 25, "Removed tasks affected the scheduled selection or count");
        schedule.New.Execute(null);
        Check(!schedule.NotifyResult && schedule.RetryCount == 0 && schedule.RetryDelayMinutes == 3
            && schedule.LastResult.Length == 0, "New schedule inherited notifications, retries or stale results");
        Check(await fixture.Service.RunAsync((fixture.Root, _python), new(Serial: "test"),
            new Execute("puzzle", Batch: ["puzzle_001", "puzzle_047"], PuzzleListOrder: true), fixture.Output.Enqueue) == 0,
            string.Join(Environment.NewLine, fixture.Output));
        using var args = fixture.Arguments();
        Check(args.RootElement.GetProperty("batch").GetString() == "puzzle_001,puzzle_047"
            && args.RootElement.GetProperty("puzzle_list_order").GetBoolean()
            && args.RootElement.GetProperty("solution").ValueKind == JsonValueKind.Null,
            "Batch did not use one invocation");
        var results = Path.Combine(fixture.Root, "results");
        var batch = Directory.GetFiles(results).Select(File.ReadAllText).Single(text => text.Contains("batch_puzzle"));
        using var batchData = JsonDocument.Parse(batch);
        var batchId = batchData.RootElement.GetProperty("run_id").GetString()!;
        for (var i = 0; i < 31; i++)
        {
            var copy = Guid.NewGuid().ToString("N");
            File.WriteAllText(Path.Combine(results, copy + ".json"), batch.Replace(batchId, copy));
        }
        view.RefreshHistory();
        Check(view.History.Count == 3 && view.History.Count(item => item.Scheduled) == 1
            && view.History.All(item => item.Results.Single().Label == "scan_missions"),
            "Batch records displaced daily, scheduled or legacy exports");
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

    private static Task DungeonProfiles()
    {
        var builtIn = DungeonProfile.Load(_source);
        Check(builtIn.First().Id == DungeonProfile.DefaultId && !builtIn.First().CanCopyDeck,
              "Default profile must be usable without a deck");
        Check(builtIn.Single(p => p.Id == "aggro_nightmare").CanCopyDeck, "Missing recommended Nightmare code");
        using var fixture = new Fixture("normal");
        var dir = Directory.CreateDirectory(Path.Combine(fixture.Root, "battle", "profiles")).FullName;
        var source = Path.Combine(_source, "assets", "battle", "profiles");
        foreach (var id in new[] { "default_midrange", "aggro_nightmare" })
            File.Copy(Path.Combine(source, id + ".json"), Path.Combine(dir, id + ".json"));
        File.WriteAllText(Path.Combine(dir, "broken.json"), "{");
        var custom = Path.Combine(dir, "aaa.json");
        File.WriteAllText(custom, File.ReadAllText(Path.Combine(dir, "default_midrange.json"))
            .Replace("default_midrange", "aaa").Replace("通用中速", "第三套"));
        var list = DungeonProfile.Load(fixture.Root);
        Check(list.Count == 3 && list.Single(p => p.Id == "aaa") is { Name: "第三套", HasDeck: false }
            && DungeonProfile.SupportsAutomaticSelection(list), "Missing built-in or custom profiles");
        foreach (var id in new[] { "default_midrange", "aggro_nightmare" })
            Check(!DungeonProfile.SupportsAutomaticSelection(list.Where(p => p.Id != id).ToArray()),
                $"A custom profile silently replaced {id}");
        return Task.CompletedTask;
    }

    private static async Task DungeonDeckArguments()
    {
        using var fixture = new Fixture("normal");
        var previous = SettingsStore.SettingsPath;
        try
        {
            SettingsStore.SettingsPath = Path.Combine(fixture.Root, "settings.json");
            SettingsStore.Save(new FrontendSettings
            {
                ProjectRoot = _source, PythonPath = _python, DungeonProfileId = "old_profile", DungeonBattleCount = 4
            });
            using var model = new MainWindowViewModel(launchOnOpen: true);
            Check(model.DungeonRequest is { ProfileId: null, BattleCount: 4, PreferredDeck: { Format: "unlimited", Name: "快梦" } },
                "An old fixed profile overrode the shared default");
            model.Daily.DeckFormatIndex = 1;
            model.Daily.DeckName = "  --巫师 (2)  ";
            using var restored = new MainWindowViewModel(launchOnOpen: true);
            var request = restored.DungeonRequest;
            Check(request.PreferredDeck == model.Daily.Snapshot().PreferredDeck && request.DailyQueue is null &&
                request.DeckCode is null && request.ProfileId is null, "Dungeon did not read the shared daily deck");
            restored.Daily.DeckName = "";
            Check(restored.DungeonRequest.BuildArguments(new(Serial: "test"), "stop").Contains("--deck-name="),
                "An empty name disabled automatic selection on the standalone tab");
            var code = await fixture.Service.RunAsync((fixture.Root, _python), new(Serial: "test"), request, fixture.Output.Enqueue);
            using var data = fixture.Arguments();
            var parsed = data.RootElement;
            Check(code == 0 && parsed.GetProperty("task").GetString() == "dungeon"
                && parsed.GetProperty("deck_format").GetString() == "ranked" && parsed.GetProperty("deck_name").GetString() == "--巫师 (2)"
                && parsed.GetProperty("battle_count").GetInt32() == 4 && parsed.GetProperty("profile").ValueKind == JsonValueKind.Null
                && parsed.GetProperty("daily_tasks").ValueKind == JsonValueKind.Null, "Wrong automatic dungeon arguments");
        }
        finally { SettingsStore.SettingsPath = previous; }
    }

    private static Task LogFailureReasons()
    {
        const string error = "[错误] solution_engine.models.SolutionError";
        const string first = "未确认盘面解密列表或关卡内盘面，停止操作";
        const string second = "未能确认盘面解密固定类别";
        var log = "[错误] Traceback (most recent call last):\r\n[错误]   File \"runtime\\runner.py\", line 255\r\n"
            + $"{error}: {first}\r\n[状态] 执行解法: failed\n[错误] 未识别到盘面解密类别: 盘面解密\n"
            + $"[错误] 进程退出码：1\n{error}: {second}";
        var runs = LogInlines.Format(log).Cast<Run>().ToArray();
        Check(string.Concat(runs.Select(run => run.Text)) == log.Replace($"{error}: ", $"{error}{Environment.NewLine}失败原因："),
            "Formatting lost log text or split a non-exception line");
        Check(runs.Where(run => run.Classes.Contains("failureReason")).Select(run => run.Text)
            .SequenceEqual([$"失败原因：{first}", $"失败原因：{second}"]), "Only the reasons should be highlighted");
        Check(LogInlines.Format("[错误] ValueError: 目标: A").Cast<Run>().Last().Text == "失败原因：目标: A"
            && LogInlines.Format("").Count == 0, "Single-line details or clearing the log failed");
        return Task.CompletedTask;
    }

    private static Task SolutionTabSelection()
    {
        using var fixture = new Fixture("normal");
        var previous = SettingsStore.SettingsPath;
        try
        {
            SettingsStore.SettingsPath = Path.Combine(fixture.Root, "profile", "settings.json");
            SettingsStore.Save(new FrontendSettings { ProjectRoot = _source, PythonPath = _python });
            using var model = new MainWindowViewModel(launchOnOpen: true);
            Check(model.SelectedSolutionTask == model.Puzzle, "Expected puzzles by default");
            var puzzle = model.Puzzle.VisibleSolutions.Last();
            model.Puzzle.SelectedSolution = puzzle;
            model.TutorialSelected = true;
            Check(model.SelectedSolutionTask == model.Tutorial, "Tutorial did not become active");
            model.Tutorial.SelectedRunMode = model.Tutorial.RunModes.Single(mode => mode.Id == "all_incomplete");
            model.TutorialSelected = false;

            // Rebinding the group ComboBox clears its selection before restoring the catalog's group.
            var group = model.Puzzle.SelectedSolutionGroup;
            model.Puzzle.SelectedSolutionGroup = null;
            model.Puzzle.SelectedSolutionGroup = group;
            Check(model.SelectedSolutionTask == model.Puzzle && model.Puzzle.SelectedSolution == puzzle
                && !model.Puzzle.IsBatchModeSelected, "Switching catalogs reset the puzzle or changed its mode");
            model.TutorialSelected = true;
            Check(model.SelectedSolutionTask.IsBatchModeSelected, "Tutorial lost its batch selection");

            static void CheckExecutionHints(MainWindowViewModel owner, RunnerPlatform platform)
            {
                foreach (var tab in new[] { owner.Puzzle, owner.Tutorial })
                {
                    var hint = tab.ExecutionHint;
                    Check(hint.StartsWith(tab.Definition.ExecutionHint, StringComparison.Ordinal) && hint.Contains("16:9")
                        && hint.Contains("如果发现执行失败，推荐") && hint.Contains("取消勾选「启动前确认」"),
                        $"{platform} {tab.Title} should suggest amulet settings only as a fallback");
                    var pc = platform != RunnerPlatform.Android;
                    Check(hint.Contains("键盘按键设置") == pc && hint.Contains("「显示卡牌信息窗口」设为「鼠标悬停」") == pc
                        && hint.Contains("「选择」设为「拖动」") == pc,
                        $"{platform} {tab.Title} should only suggest mouse settings on PC");
                }
            }

            CheckExecutionHints(model, RunnerPlatform.Android);
            foreach (var platform in new[] { RunnerPlatform.Windows, RunnerPlatform.Steam, RunnerPlatform.Epic })
            {
                SettingsStore.Save(new FrontendSettings
                {
                    ProjectRoot = _source, PythonPath = _python,
                    WindowsHd = platform == RunnerPlatform.Windows, Steam = platform == RunnerPlatform.Steam,
                    Epic = platform == RunnerPlatform.Epic
                });
                using var pc = new MainWindowViewModel(launchOnOpen: true);
                CheckExecutionHints(pc, platform);
            }
        }
        finally { SettingsStore.SettingsPath = previous; }
        return Task.CompletedTask;
    }

    private static Task CategoryRouting()
    {
        var target = new RunnerTarget(Serial: "test");
        foreach (var category in new[] { "puzzle", "tutorial" })
        {
            var args = new Execute(category, SolutionId: "测试 单关").BuildArguments(target, "end");
            Check(args.SequenceEqual(["--serial", "test", "--task", category, "--solution", "测试 单关",
                "--execute", "--stop-file", "end"]), "Wrong solution routing");
            Check(!new Execute(category, Batch: ["a", "b"]).BuildArguments(target, "end")
                .Contains("--puzzle-list-order"), "An explicit selection lost its ordering");
        }
        var dungeon = new Execute("dungeon", ProfileId: "aggro_nightmare", BattleCount: 3);
        Check(dungeon.BuildArguments(target, "end").SequenceEqual(
            ["--serial", "test", "--task", "dungeon", "--profile", "aggro_nightmare", "--battle-count", "3",
             "--execute", "--stop-file", "end"]), "Dungeon without a deck must keep the strategy defaults");
        const string share = "分享文本\n2.5.test.test";
        Check(new Execute("tracker", DeckCode: share).BuildArguments(target, "end").SequenceEqual(
            ["--serial", "test", "--task", "tracker", "--deck-code", share, "--execute", "--stop-file", "end"]),
            "Wrong tracker routing");
        foreach (var (request, reason) in new (Execute, string)[]
        {
            (new("dungeon"), "请选择地城策略。"),
            (dungeon with { DeckCode = "  " }, "牌组码不能为空。"),
            (new("tracker"), "牌组码不能为空。"),
            (new("tracker", BattleCount: 2, DeckCode: share), "只有地城试炼可以指定场次。"),
            (new("dungeon", SolutionId: "wrong", ProfileId: "aggro"), "只有解密和教程可以指定解法。"),
            (new("tutorial", SolutionId: "a", ProfileId: "wrong"), "只有地城试炼可以指定策略。"),
            (new("tutorial", Batch: ["a"], PuzzleListOrder: true), "只有批量盘面解密可以按游戏列表顺序选关。"),
            (new("puzzle", SolutionId: "a", Batch: ["b"]), "批量执行需要解法列表，且不能同时指定单关。")
        })
        {
            try
            {
                request.BuildArguments(target, "end");
                throw new Exception("Accepted conflicting execution arguments");
            }
            catch (ArgumentException error) when (error.Message == reason) { }
        }
        return Task.CompletedTask;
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
        foreach (var mode in new[] { "graceful", "slow-cleanup" })
        {
            using var fixture = new Fixture(mode);
            var run = fixture.Start();
            await fixture.Ready.Task.WaitAsync(TimeSpan.FromSeconds(10));
            await fixture.Service.StopAsync();
            Check(await run == 130 && fixture.Service.WasStopped, $"Graceful stop failed for {mode}");
            if (mode == "slow-cleanup")
                Check(fixture.Output.Any(line => line.Contains("清理已结束")), "Cleanup was interrupted");
            await fixture.AssertStopped();
        }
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
            var packs = Path.Combine(_source, "assets", "i18n");
            foreach (var file in Directory.EnumerateFiles(packs, "*.json", SearchOption.AllDirectories))
            {
                var target = Path.Combine(Root, "i18n", Path.GetRelativePath(packs, file));
                Directory.CreateDirectory(Path.GetDirectoryName(target)!);
                File.Copy(file, target);
            }
            File.WriteAllText(Path.Combine(Root, "source-root.txt"), _source);
            File.WriteAllText(Path.Combine(Root, "mode.txt"), mode);
            Service.TrackerUpdated += (_, snapshot) => Snapshots.Enqueue(snapshot);
            Fixtures.TryAdd(Root, this);
        }

        public Task<int> Start(CancellationToken cancellation = default, string? python = null) =>
            Service.RunAsync((Root, python ?? _python), new(Path.Combine(Root, "模拟器 adb.exe"), "serial with spaces"),
                new Execute("dungeon", ProfileId: "profile-with-spaces 测试", BattleCount: 3, DeckCode: "牌组分享 2.5.test.test"),
                line => { Output.Enqueue(line); if (line.Contains("子进程就绪")) Ready.TrySetResult(); },
                saveDraw: true, cancellationToken: cancellation);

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
