using System.IO.Compression;
using System.Text;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using MaaSVWB.Desktop.Views;

internal static partial class Program
{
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
