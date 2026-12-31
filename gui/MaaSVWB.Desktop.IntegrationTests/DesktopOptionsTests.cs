using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static Task DesktopOptions()
    {
        var legacy = JsonSerializer.Deserialize<FrontendSettings>("""{"SaveDraw":true}""")!;
        var bounds = new WindowLayout(1, 2, 1120, 760, false);
        var portable = SettingsStore.WithLayout("""{"ProjectRoot":"","PythonPath":"","Extra":1}""", bounds);
        var settings = JsonSerializer.Deserialize<FrontendSettings>(portable)!;
        Check(settings.ProjectRoot == "" && settings.PythonPath == "" && settings.Layout == bounds
            && JsonDocument.Parse(portable).RootElement.GetProperty("Extra").GetInt32() == 1, "Geometry pinned runtime paths");
        Check(SettingsStore.WithLayout("""{"Preferences":{"RememberWindow":false}}""", bounds)
            == """{"Preferences":{"RememberWindow":false}}""", "Disabled position tracking stored layout");
        var prefs = legacy.Preferences;
        Check(legacy.SaveDraw && prefs.SingleInstance && prefs.ConfirmExit && prefs.ElevateOnHdStartup &&
            !prefs.RunDailyOnLaunch && !prefs.GlobalHotkeys && !prefs.MinimizeToTray, "Unsafe desktop defaults");
        Check(DesktopShortcuts.Parse(prefs).Count == 4, "Missing desktop shortcuts");
        CheckForegroundStop();
        prefs.StartKey = "Ctrl+1";
        Check(DesktopShortcuts.Parse(prefs)[ShortcutAction.Start].Key == Avalonia.Input.Key.D1, "Numeric shortcut");
        prefs.StartKey = "Ctrl+A+B";
        try { DesktopShortcuts.Parse(prefs); throw new Exception("Two non-modifier keys accepted"); }
        catch (FormatException) { }
        prefs.StartKey = "ctrl+shift+o";
        try { DesktopShortcuts.Parse(prefs); throw new Exception("Duplicate shortcut accepted"); }
        catch (FormatException) { }
        prefs.StartKey = "Q";
        try { DesktopShortcuts.Parse(prefs); throw new Exception("Bare letter shortcut accepted"); }
        catch (FormatException) { }
        prefs.StartKey = "";
        Check(DesktopShortcuts.Parse(prefs).Count == 3, "Empty shortcut should disable it");
        prefs.ManualNotification = 1;
        Check(prefs.ShouldNotify(false) && !prefs.ShouldNotify(true), "Exception-only notifications");
        prefs.ManualNotification = 2;
        prefs.Accent = 3;
        prefs.Theme = 2;
        var restored = JsonSerializer.Deserialize<FrontendSettings>(JsonSerializer.Serialize(legacy))!.Preferences;
        Check(restored.ShouldNotify(true) && restored.ThemeName == "dark" &&
            restored.AccentName == "orange", "Preference roundtrip");
        Check(DesktopStartup.LoginCommand(@"C:\My App\MaaSVWB.exe") == "\"C:\\My App\\MaaSVWB.exe\" --login",
            "Quoted startup command changed");
        const string executable = @"C:\My App\MaaSVWB.exe";
        var run = DesktopStartup.LoginCommand(executable);
        Check(DesktopStartup.Identify(run, executable) == LoginState.Current &&
            DesktopStartup.Identify(run, @"D:\New\MaaSVWB.exe") == LoginState.Moved &&
            DesktopStartup.Identify("\"C:\\Other.exe\" --login", executable) == LoginState.Occupied,
            "Login entry did not distinguish old installations from unrelated commands");
        using var fixture = new Fixture("normal");
        CheckMainWindowElevation(fixture.Root);
        DailyViewModel Open(bool hd = false) => new(_source, _ => throw new Exception("Preset ran a task"),
            new RelayCommand(() => { }), fixture.Root, platform: hd ? RunnerPlatform.Windows : RunnerPlatform.Android);
        var daily = Open();
        Check(!daily.RestoredList, "Missing saved list reported as restored");
        var initial = daily.Snapshot();
        daily.RecoveryAttempts = 4;
        daily.ReturnHome = false;
        daily.PresetName = "日常";
        daily.SavePreset(false);
        daily.PresetName = "副本";
        daily.SavePreset(true);
        Check(daily.Presets.Length == 2 && Open(true).Presets.Length == 0, "Preset copy or platform isolation");
        daily.Items[0].Enabled = false;
        daily.RecoveryAttempts = 0;
        daily.ReturnHome = true;
        daily.AutoStart = true;
        daily.CloseGame = true;
        daily.ExitAssistant = true;
        var next = Open();
        Check(next.RestoredList, "Saved list could not be used for startup");
        next.SelectedPreset = next.Presets.Last();
        next.LoadPreset();
        Check(next.Snapshot().Tasks.SequenceEqual(initial.Tasks) && next.RecoveryAttempts == 4 && !next.ReturnHome
            && next.AutoStart && next.CloseGame && next.ExitAssistant, "Preset changed launch or lost task options");
        next.DeletePreset();
        Check(next.DeletingPreset && Open().Presets.Length == 2, "First delete skipped confirmation");
        next.DeletePreset();
        Check(Open().Presets.Length == 1, "Confirmed preset delete not persisted");
        var activity = new ActivityViewModel(next) { LogLimit = 2 };
        foreach (var line in new[] { "one", "two", "three" }) activity.Append(DateTimeOffset.Now, line);
        Check(activity.Lines.Count == 2 && activity.Lines[0].Message == "two", "Log retention");
        var plan = new DailySchedule("schedule_" + Guid.NewGuid().ToString("N"), "queue", "android",
            "adb", 9, 30, [3], 480, 0, Queue: initial);
        var target = new ScheduleTarget(fixture.Root, _python, "adb", "android");
        var xml = DailyScheduler.TaskXml(plan, target);
        Check(SchedulePathCheck.Matches(xml, plan, target), "Matching plan flagged");
        Check(!SchedulePathCheck.Matches(xml, plan, target with { Root = Path.Combine(fixture.Root, "new") }),
            "Moved schedule path was ignored");
        return Task.CompletedTask;
    }

    private static void CheckForegroundStop()
    {
        var registrations = new Dictionary<int, (uint Modifiers, uint Key)>();
        var occupied = new HashSet<(uint, uint)>();
        using var keys = new DesktopShortcuts(_ => throw new Exception("Unexpected keyboard input"),
            (id, mods, key) => !occupied.Contains((mods, key)) && registrations.TryAdd(id, (mods, key)),
            id => Check(registrations.Remove(id), "Released a shortcut we did not own"));
        var prefs = new DesktopPreferences();
        keys.Apply(prefs);
        Check(registrations.Count == 0, "Local shortcuts were registered globally at startup");
        Check(keys.SetForegroundStop(true).Key == "F11" && registrations.Values.Single() == (0x4000u, 0x7au),
            "Foreground default did not register only F11 with MOD_NOREPEAT");
        keys.SetForegroundStop(false);
        Check(registrations.Count == 0, "F11 leaked after the foreground task");

        occupied.Add((0x4000, 0x7a)); // Another application already owns F11.
        var backup = keys.SetForegroundStop(true);
        Check(backup.Key == "Ctrl+Shift+F11" && backup.Message.Contains(backup.Key) &&
            registrations.Values.Single() == (0x4006u, 0x7au), "Missing or incorrectly advertised backup shortcut");
        keys.SetForegroundStop(false);
        prefs.StartKey = "Ctrl+Shift+F11";
        keys.Apply(prefs);
        Check(keys.SetForegroundStop(true).Key == null && registrations.Count == 0, "Reused Start for Stop");
        prefs.StartKey = "F10";
        occupied.Add((0x4006, 0x7a));
        keys.Apply(prefs);
        var conflict = keys.SetForegroundStop(true);
        Check(conflict.Key == null && conflict.Message.Contains("警告") && registrations.Count == 0,
            "Conflicting shortcut reported as available");
        occupied.Clear();
        prefs.StopKey = "Alt+Q";
        keys.Apply(prefs);
        Check(keys.SetForegroundStop(true).Key == "Alt+Q" && registrations.Values.Single() == (0x4001u, 0x51u),
            "Ignored custom foreground stop shortcut");
        prefs.StopKey = "";
        keys.Apply(prefs);
        Check(keys.SetForegroundStop(true).Key == null && registrations.Count == 0, "Disabled stop key was registered");

        keys.Apply(new DesktopPreferences { GlobalHotkeys = true });
        Check(registrations.Count == 4 && keys.SetForegroundStop(true).Key == "F11", "Global hotkeys changed");
        keys.SetForegroundStop(false);
        Check(registrations.Count == 4, "Released permanent global shortcut after a task");
    }

    private static void CheckMainWindowElevation(string root)
    {
        var previous = SettingsStore.SettingsPath;
        try
        {
            SettingsStore.SettingsPath = Path.Combine(root, "profile", "settings.json");
            var settings = SettingsStore.ReadStored();
            int? Start(string[] args, bool elevated = false, bool existing = false, int result = 0) =>
                DesktopStartup.PrepareMainWindow(args, settings, elevated, () => existing, () => result);
            Check(settings.Preferences.ElevateOnHdStartup && Start([]) is null && Start(["--login"]) is null,
                "HD elevation must default on without requesting permission for Android");
            settings.Steam = true;
            Check(Start([]) is null && Start(["--login"]) is null, "Steam requested elevation");
            Check(Start(["--require-admin"], elevated: true) == 1223, "Elevation continued after switching to Steam");
            settings.WindowsHd = true;
            Check(Start([]) is null && settings.SelectedPlatform == RunnerPlatform.Steam,
                "Legacy Steam selection was treated as CN HD");
            settings = JsonSerializer.Deserialize<FrontendSettings>("""{"WindowsHd":true,"Preferences":{}}""")!;
            Check(Start([]) == 0 && Start(["--login"], result: 1223) == 1223 &&
                Start([], existing: true, result: 1223) == 0, "Legacy HD elevation, cancellation or reuse failed");
            settings.Preferences.ElevateOnHdStartup = false;
            SettingsStore.Save(settings);
            SettingsStore.SaveLayout(new(1, 2, 1120, 760, false), false);
            settings = SettingsStore.ReadStored();
            Check(settings.SelectedPlatform == RunnerPlatform.Windows && !settings.Preferences.ElevateOnHdStartup &&
                Start([]) is null && Start(["--login"]) is null &&
                SettingsStore.ReadStored(windowsProfile: true).Preferences.ElevateOnHdStartup,
                "HD opt-out did not persist in the main profile");
            Check(Start(["--require-admin"], elevated: true) == 1223, "Elevation continued after opt-out");
            settings.Preferences.ElevateOnHdStartup = true;
            settings.Preferences.SingleInstance = false;
            Check(Start([], existing: true, result: 1223) == 1223, "Multiple windows setting ignored");
            Check(Start([], elevated: true) is null && Start(["--require-admin"], elevated: true) is null &&
                Start(["--require-admin"]) == 740, "Elevated child looped or continued without permission");
            Check(Start(["--no-admin"]) is null && Start(["--no-admin", "--login"]) == 2 &&
                Start(["--login", "--start-game"]) == 2, "Elevation accepted an unintended startup route");
            settings.Preferences.RunDailyOnLaunch = true;
            Check(!DesktopStartup.ShouldRunDaily(["--no-admin"], settings.Preferences, true) &&
                DesktopStartup.ShouldRunDaily(["--require-admin"], settings.Preferences, true) &&
                !DesktopStartup.ShouldRunDaily(["--windows"], settings.Preferences, false),
                "Recovery or independent window started daily tasks, or the main window skipped them");
            var request = WindowsHdAdmin.ElevationRequest(Path.Combine(root, "MaaSVWB.exe"), false, false,
                windowsProfile: false);
            Check(request.Verb == "runas" && request.UseShellExecute && request.WorkingDirectory == root &&
                request.ArgumentList.SequenceEqual(["--require-admin"]), "Main window changed profile or forwarded commands");
            try
            {
                WindowsHdAdmin.ElevationRequest(request.FileName, true, false, windowsProfile: false);
                throw new Exception("Main elevation accepted a game launch command");
            }
            catch (ArgumentException) { }
            foreach (var client in new string?[] { null, "国服-高清客户端（前台）", "国际服-Steam（前台）" })
            {
                var title = WindowsHdAdmin.Title(false, true, client);
                Check(WindowsHdAdmin.MatchesTitle(title, false) && !WindowsHdAdmin.MatchesTitle(title, true) &&
                    !WindowsHdAdmin.MatchesTitle(WindowsHdAdmin.Title(false, false, client), false),
                    "Admin activation confused desktop profiles or permission levels");
            }
            Check(WindowsHdAdmin.Title(true, true, null) == WindowsHdAdmin.WindowTitle &&
                !WindowsHdAdmin.MatchesTitle(WindowsHdAdmin.WindowTitle, false), "HD admin title changed");
        }
        finally { SettingsStore.SettingsPath = previous; }
    }
}
