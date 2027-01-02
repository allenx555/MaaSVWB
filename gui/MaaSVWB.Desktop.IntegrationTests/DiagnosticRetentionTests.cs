using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static Task DiagnosticRetentionLimits()
    {
        using var fixture = new Fixture("normal");
        var now = DateTime.UtcNow;
        const string time = "2026.12.30-12.34.56.";
        byte[] jpg = [0xff, 0xd8, 0xff, 0xdb];
        byte[] png = [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10];
        string Sample(string name, byte[] data, int hours)
        {
            var path = Path.Combine(fixture.Root, "debug", name);
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllBytes(path, data);
            File.SetLastWriteTimeUtc(path, now.AddHours(-hours));
            return path;
        }

        var expired = new[]
        {
            Sample($"vision/{time}1_old.jpg", jpg, 73),
            Sample($"steam/debug/on_error/{time}12_old.png", png, 74),
            Sample($"maafw.bak.{time}0.log", [1, 2, 3], 75)
        };
        var oldest = Sample($"vision/{time}123_first.jpg", jpg, 71);
        var next = Sample($"steam/debug/on_error/{time}01_second.png", png, 50);
        var keep = new[]
        {
            Sample($"epic/debug/vision/{time}2_third.jpg", jpg, 30),
            Sample($"windows/debug/on_error/{time}321_last.png", png, 20),
            Sample($"vision/{time}01_wrong.jpg", new byte[100], 1),
            Sample($"on_error/{time}1234_manual.png", png, 100),
            Sample($"vision/personal/{time}1_keep.jpg", jpg, 100),
            Sample("smoke.png", png, 100),
            Sample("maafw.log", new byte[100], 100),
            Sample("maafw.bak.log", new byte[100], 1)
        };
        Check(DiagnosticRetention.MaxImageBytes == 1L << 30 &&
            DiagnosticRetention.Inspect(fixture.Root, 3, false, default) is { Count: 3, Bytes: 15 },
            "The production limit or age cutoff changed");
        CleanupResult Inspect(bool delete) => DiagnosticRetention.Inspect(fixture.Root, 3, delete, default, 12);
        var preview = Inspect(false);
        Check(preview is { Count: 5, Bytes: 27, Skipped: 0 } && expired.All(File.Exists) && File.Exists(oldest)
            && File.Exists(next), "Preview did not combine age and quota across clients without deleting files");
        using (File.Open(oldest, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
            Check(Inspect(false) is { Skipped: 1, Count: 4 }, "Busy screenshot was included in cleanup");
        try
        {
            DiagnosticRetention.Inspect(fixture.Root, 3, true, new CancellationToken(true), 12);
            throw new InvalidOperationException("Cleanup ignored cancellation");
        }
        catch (OperationCanceledException) { }
        Check(Inspect(true) == preview && !expired.Any(File.Exists) && !File.Exists(oldest) && !File.Exists(next)
            && keep.All(File.Exists), "Cleanup removed unrelated files or failed to delete the oldest screenshots");
        Check(Inspect(true).Count == 0, "Images exactly at the limit were removed on the next pass");
        return Task.CompletedTask;
    }

    private static async Task UnreadableCleanupSettings()
    {
        using var fixture = new Fixture("normal");
        var root = fixture.Root;
        var previous = SettingsStore.SettingsPath;
        try
        {
            SettingsStore.SettingsPath = Path.Combine(root, "settings.json");
            var daily = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), root);
            var activity = new ActivityViewModel(daily, root);
            var image = Path.Combine(root, "debug", "steam", "debug", "on_error", "2026.12.30-12.34.56.12_test.png");
            Directory.CreateDirectory(Path.GetDirectoryName(image)!);
            File.WriteAllBytes(image, [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]);
            File.SetLastWriteTimeUtc(image, DateTime.UtcNow.AddDays(-4));

            async Task CheckPaused(bool windows)
            {
                var settings = SettingsStore.ReadStored(windows).Maintenance;
                settings.CheckOnStartup = false;
                using var vm = new MaintenanceViewModel(settings, root, () => (root, _python), () => false, false, activity);
                await vm.StartAsync();
                Check(File.Exists(image) && !vm.AutoClean && vm.Diagnostics.Contains("自动清理"),
                    "Unreadable settings allowed startup deletion or failed to explain why cleanup is paused");
            }

            foreach (var windows in new[] { false, true })
            {
                var path = windows ? Path.Combine(root, "settings.windows.json") : SettingsStore.SettingsPath;
                Check(SettingsStore.ReadStored(windows).Maintenance is { AutoClean: true, RetentionDays: 3 },
                    "A new profile lost its cleanup defaults");
                File.WriteAllText(path, """{"Maintenance":{"AutoClean":false,"RetentionDays":30}}""");
                using (File.Open(path, FileMode.Open, FileAccess.ReadWrite, FileShare.None))
                    await CheckPaused(windows);
                Check(SettingsStore.ReadStored(windows).Maintenance is { AutoClean: false, RetentionDays: 30 },
                    "A failed read overwrote the saved settings");
                foreach (var json in new[] { "{", "null", """{"Maintenance":null}""" })
                {
                    File.WriteAllText(path, json);
                    await CheckPaused(windows);
                }
            }
        }
        finally { SettingsStore.SettingsPath = previous; }
    }

    private static async Task SavedCleanupSettings()
    {
        using var fixture = new Fixture("normal");
        var previous = SettingsStore.SettingsPath;
        try
        {
            var root = fixture.Root;
            var catalog = Directory.CreateDirectory(Path.Combine(root, "catalog"));
            foreach (var name in new[] { "automation_tasks.json", "puzzle_catalog.json" })
                File.Copy(Path.Combine(_source, "assets", "catalog", name), Path.Combine(catalog.FullName, name));
            SettingsStore.SettingsPath = Path.Combine(root, "profile", "settings.json");
            var image = Path.Combine(root, "debug", "vision", "2026.12.30-12.34.56.1_test.jpg");
            Directory.CreateDirectory(Path.GetDirectoryName(image)!);
            File.WriteAllBytes(image, [0xff, 0xd8, 0xff, 0xdb]);
            File.SetLastWriteTimeUtc(image, DateTime.UtcNow.AddDays(-4));

            SettingsStore.Save(new FrontendSettings
            {
                ProjectRoot = root, PythonPath = _python,
                Maintenance = new(retentionDays: 30) { CheckOnStartup = false }
            }, windowsProfile: true);
            using var model = new MainWindowViewModel(windowsProfile: true, launchOnOpen: true);
            Check(model.ProjectRoot == root, "Cleanup test must use the isolated fixture");
            var vm = model.Maintenance;
            vm.RetentionDays = 1;
            await vm.Scan.ExecuteAsync(null);
            Check(vm.ConfirmCleanup && File.Exists(image), "Manual preview ignored the edited number of days");
            vm.CancelCleanup.Execute(null);
            await vm.StartAsync();
            Check(File.Exists(image), "An unsaved retention edit triggered deletion");

            using (File.Open(Path.Combine(root, "profile", "settings.windows.json"), FileMode.Open, FileAccess.Read, FileShare.Read))
                model.SaveSettingsCommand.Execute(null);
            Check(SettingsStore.ReadStored(true).Maintenance.RetentionDays == 30, "Expected the settings write to fail");
            await vm.RunAutomaticCleanupAsync();
            Check(File.Exists(image), "A failed save shortened the automatic retention period");
            vm.AutoClean = false;
            model.SaveSettingsCommand.Execute(null);
            Check(SettingsStore.ReadStored(true).Maintenance is { AutoClean: false, RetentionDays: 1 },
                "Saving the new cleanup settings failed");
            vm.AutoClean = true;
            await vm.RunAutomaticCleanupAsync();
            Check(File.Exists(image), "Re-enabling cleanup took effect before saving");
            model.SaveSettingsCommand.Execute(null);
            await vm.RunAutomaticCleanupAsync();
            Check(!File.Exists(image), "Saving did not apply the updated retention period to this session");
        }
        finally { SettingsStore.SettingsPath = previous; }
    }

    private static async Task PeriodicDiagnosticCleanup()
    {
        using var fixture = new Fixture("normal");
        var root = fixture.Root;
        var daily = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), root);
        var activity = new ActivityViewModel(daily, root);
        var busy = true;
        var path = Path.Combine(root, "debug", "vision", "2026.12.30-12.34.56.1_test.jpg");
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        void CreateOldImage()
        {
            File.WriteAllBytes(path, [0xff, 0xd8, 0xff, 0xdb]);
            File.SetLastWriteTimeUtc(path, DateTime.UtcNow.AddDays(-4));
        }
        CreateOldImage();
        using var vm = new MaintenanceViewModel(new() { CheckOnStartup = false }, root,
            () => (root, _python), () => busy || activity.Exporting, false, activity)
            { CleanupInterval = TimeSpan.FromMilliseconds(40) };
        Check(File.Exists(path), "Loading settings triggered deletion");
        await vm.StartAsync();
        Check(!File.Exists(path), "A long-running task blocked startup cleanup");

        activity.Exporting = true;
        CreateOldImage();
        await Task.Delay(160);
        Check(File.Exists(path), "An export lost a screenshot");
        activity.Exporting = false;
        Check(SpinWait.SpinUntil(() => !File.Exists(path) && !vm.Working, 3000),
            "Cleanup did not resume during an active task");
        vm.AutoClean = false;
        CreateOldImage();
        await Task.Delay(160);
        Check(File.Exists(path), "Disabled cleanup kept deleting files");
        busy = false;
        await vm.Scan.ExecuteAsync(null);
        vm.AutoClean = true;
        vm.ApplySavedCleanup();
        await Task.Delay(160);
        Check(vm.ConfirmCleanup && File.Exists(path), "Automatic cleanup bypassed pending manual confirmation");
        vm.CancelCleanup.Execute(null);
        Check(SpinWait.SpinUntil(() => !File.Exists(path) && !vm.Working, 3000),
            "Cleanup did not resume after leaving the preview");
        vm.Dispose();
        CreateOldImage();
        await Task.Delay(160);
        Check(File.Exists(path), "Cleanup continued after the desktop closed");
    }
}
