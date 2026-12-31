using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Markup.Xaml;
using Avalonia.Platform.Storage;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class LogExportFlyout : Flyout
{
    public LogExportFlyout() => AvaloniaXamlLoader.Load(this);

    private async void ExportLogs(object? sender, RoutedEventArgs e) => await ExportAsync(false);
    private async void ExportZip(object? sender, RoutedEventArgs e) => await ExportAsync(true);

    private async Task ExportAsync(bool zip)
    {
        var target = Target;
        Hide();
        if (target is null || TopLevel.GetTopLevel(target) is not { } window) return;
        await SaveAsync(target.DataContext, zip, async name =>
        {
            using var file = await window.StorageProvider.SaveFilePickerAsync(new FilePickerSaveOptions
            {
                Title = zip ? "导出日志和调试截图" : "导出运行日志",
                SuggestedFileName = name,
                DefaultExtension = zip ? "zip" : "txt",
                FileTypeChoices = [zip
                    ? new FilePickerFileType("ZIP 压缩包") { Patterns = ["*.zip"] }
                    : FilePickerFileTypes.TextPlain]
            });
            return file is null ? null : await file.OpenWriteAsync();
        });
    }

    internal static async Task SaveAsync(object? source, bool zip, Func<string, Task<Stream?>> open)
    {
        var task = source as MainWindowViewModel;
        var activity = task?.Activity ?? source as ActivityViewModel;
        if (activity is null) return;
        var export = task is null ? activity.CaptureExport() : task.CaptureTaskLog();
        if (export is null) return;
        var daily = activity.Daily;
        void Notify(string message)
        {
            if (activity.Daily != daily) return;
            if (task is null) activity.Notice = message;
            else task.TaskLogNotice = message;
        }

        activity.Exporting = true;
        try
        {
            Notify("");
            var extension = zip ? "zip" : "txt";
            var stream = await open($"MaaSVWB-{export.Finished.ToLocalTime():yyyyMMdd-HHmmss}.{extension}");
            if (stream is null) return;
            var message = "已导出文本日志。";
            await using (stream)
            {
                if (stream.CanSeek) stream.SetLength(0);
                if (zip)
                {
                    Notify("正在打包日志和调试截图…");
                    message = await Task.Run(() => export.WriteZip(stream));
                }
                else
                {
                    await using var writer = new StreamWriter(stream, leaveOpen: true);
                    await writer.WriteAsync(export.Text);
                }
            }
            Notify(message);
        }
        catch (OperationCanceledException) { Notify("已取消导出。"); }
        catch (Exception error) { Notify($"日志导出失败，{error.Message}"); }
        finally { activity.Exporting = false; }
    }
}
