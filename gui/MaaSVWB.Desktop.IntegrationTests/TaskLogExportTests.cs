using System.IO.Compression;
using System.Text;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using MaaSVWB.Desktop.Views;

internal static partial class Program
{
    private static Task DiagnosticZipLimits()
    {
        using var fixture = new Fixture("normal");
        var start = DateTimeOffset.UtcNow.AddMinutes(-5);
        var export = new DiagnosticExport(fixture.Root, RunnerPlatform.Android, start, start.AddMinutes(4),
            "保留完整日志", start.AddSeconds(2));
        void Picture(string relative, int second, int bytes = 8)
        {
            var path = Path.Combine(fixture.Root, "debug", relative);
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            using (var file = File.Create(path))
            {
                file.Write([0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]);
                file.SetLength(bytes);
            }
            File.SetLastWriteTimeUtc(path, start.AddSeconds(second).UtcDateTime);
        }

        void Verify(DiagnosticExport snapshot, int omitted, string[] expected, long bytes)
        {
            using var buffer = new MemoryStream();
            var notice = snapshot.WriteZip(buffer);
            buffer.Position = 0;
            using var archive = new ZipArchive(buffer, ZipArchiveMode.Read);
            var images = archive.Entries.Where(e => e.FullName.StartsWith("debug/")).ToArray();
            Check(images.Select(e => e.FullName).ToHashSet().SetEquals(expected) && images.Sum(e => e.Length) == bytes,
                "ZIP exceeded a screenshot limit or selected the wrong pictures");
            using var log = new StreamReader(archive.GetEntry("log.txt")!.Open());
            using var readme = new StreamReader(archive.GetEntry("说明.txt")!.Open());
            Check(log.ReadToEnd() == snapshot.Text && notice.Contains($"另有 {omitted} 张") &&
                readme.ReadToEnd().Contains(notice), "ZIP lost log text or did not explain omitted screenshots");
        }

        Picture("on_error/error.png", 1);
        Picture("smoke.png", 2);
        for (var i = 0; i < 52; i++) Picture($"vision/run/{i}.png", 3 + i);
        Picture("vision/outside.png", 241);
        Verify(export, 4, ["debug/on_error/error.png", "debug/smoke.png",
            .. Enumerable.Range(4, 48).Select(i => $"debug/vision/run/{i}.png")], 50 * 8);

        const int limit = 20 * 1024 * 1024;
        Picture("steam/debug/on_error/error.png", 1, limit - 8);
        Picture("steam/debug/vision/oversize.png", 4, limit + 1);
        Picture("steam/debug/vision/too-big.png", 3, 9);
        Picture("steam/debug/vision/fits.png", 2);
        Verify(export with { Platform = RunnerPlatform.Steam }, 2,
            ["debug/steam/debug/on_error/error.png", "debug/steam/debug/vision/fits.png"], limit);
        Check(new FileInfo(Path.Combine(fixture.Root, "debug/steam/debug/vision/oversize.png")).Length == limit + 1,
            "Export modified a skipped screenshot");
        return Task.CompletedTask;
    }

    private static async Task TaskLogExport()
    {
        using var fixture = new Fixture("normal");
        var previous = SettingsStore.SettingsPath;
        try
        {
            var catalog = Directory.CreateDirectory(Path.Combine(fixture.Root, "catalog"));
            foreach (var name in new[] { "automation_tasks.json", "puzzle_catalog.json" })
                File.Copy(Path.Combine(_source, "assets", "catalog", name), Path.Combine(catalog.FullName, name));
            SettingsStore.SettingsPath = Path.Combine(fixture.Root, "profile", "settings.json");
            SettingsStore.Save(new FrontendSettings { ProjectRoot = fixture.Root, PythonPath = _python });
            using var model = new MainWindowViewModel(launchOnOpen: true);
            Dispatcher.UIThread.RunJobs();
            var activity = model.Activity;
            model.ClearLogCommand.Execute(null);
            Check(!model.CanExportTaskLog && model.CaptureTaskLog() is null && activity.CanExport,
                "Clearing the task pane must not export the daily log or clear it");

            await model.RunBatchAsync([], "解密");
            Dispatcher.UIThread.RunJobs();
            var start = model.CaptureTaskLog()!.Started;
            var vision = Directory.CreateDirectory(Path.Combine(fixture.Root, "debug", "vision"));
            foreach (var name in new[] { "before.png", "current.png" })
            {
                var path = Path.Combine(vision.FullName, name);
                File.WriteAllBytes(path, [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]);
                File.SetLastWriteTimeUtc(path, start.AddSeconds(name == "before.png" ? -5 : 0).UtcDateTime);
            }
            // ZIP requires a non-empty interval, even on a coarse system clock.
            Check(SpinWait.SpinUntil(() => DateTimeOffset.Now > start, 1000), "Log clock did not advance");
            await model.RunBatchAsync([], "教程");
            Dispatcher.UIThread.RunJobs();
            activity.Lines.Clear();
            activity.BrowsingHistory = true;
            activity.Selected = new(new("daily", start, start, "failed", "日常失败", "", "旧记录", [], [], []));
            var text = model.LogText;
            Check(text.Contains("解密") && text.Contains("教程") && !text.Contains("前端已启动"),
                "The task pane lost its independent log");
            var txt = new MemoryStream();
            var locked = false;
            await LogExportFlyout.SaveAsync(model, false, name =>
            {
                locked = name.EndsWith(".txt") && activity.Exporting && !activity.CanExport && !model.CanExportTaskLog;
                return Task.FromResult<Stream?>(txt);
            });
            Check(locked && Encoding.UTF8.GetString(txt.ToArray()) == text && model.TaskLogNotice.Contains("已导出")
                && activity.Notice == "",
                "Task TXT used the selected daily history or bypassed export protection");
            var daily = new MemoryStream();
            await LogExportFlyout.SaveAsync(activity, false, _ => Task.FromResult<Stream?>(daily));
            Check(Encoding.UTF8.GetString(daily.ToArray()).Contains("旧记录") && activity.Notice.Contains("已导出"),
                "The shared export menu lost the selected daily record");

            await LogExportFlyout.SaveAsync(model, false, _ => Task.FromResult<Stream?>(null));
            Check(model.CanExportTaskLog && model.TaskLogNotice == "", "Cancelled picker left the task log locked");
            await LogExportFlyout.SaveAsync(model, false, _ => throw new IOException("无法写入"));
            Check(model.CanExportTaskLog && model.TaskLogNotice.Contains("无法写入"), "Missing task log error");
            var zip = new MemoryStream();
            await LogExportFlyout.SaveAsync(model, true, _ =>
            {
                model.ClearLogCommand.Execute(null);
                return Task.FromResult<Stream?>(zip);
            });
            using var archive = new ZipArchive(new MemoryStream(zip.ToArray()), ZipArchiveMode.Read);
            using var log = new StreamReader(archive.GetEntry("log.txt")!.Open());
            Check(log.ReadToEnd() == text && archive.GetEntry("debug/vision/current.png") != null
                && archive.GetEntry("debug/vision/before.png") == null && !model.CanExportTaskLog && activity.CanExport,
                "ZIP lost the original snapshot or included a picture from before clearing the pane");
        }
        finally { SettingsStore.SettingsPath = previous; }
    }
}
