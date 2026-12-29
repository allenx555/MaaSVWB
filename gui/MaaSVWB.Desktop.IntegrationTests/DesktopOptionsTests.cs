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
        Check(legacy.SaveDraw && prefs.SingleInstance && prefs.ConfirmExit && !prefs.RunDailyOnLaunch &&
            !prefs.GlobalHotkeys && !prefs.MinimizeToTray, "Unsafe desktop defaults");
        Check(DesktopShortcuts.Parse(prefs).Count == 4, "Missing desktop shortcuts");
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
}
