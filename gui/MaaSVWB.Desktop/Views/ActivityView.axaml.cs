using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class ActivityView : UserControl
{
    public ActivityView() => InitializeComponent();

    private void FollowLog(object? sender, ScrollChangedEventArgs e)
    {
        if (sender is not ScrollViewer scroll || e.ExtentDelta.Y <= 0) return;
        // Preserve the reading position when the user has scrolled back.
        if (scroll.Extent.Height - e.ExtentDelta.Y <= scroll.Offset.Y + scroll.Viewport.Height + 8)
            scroll.ScrollToEnd();
    }

    private void RefreshHistory(object? sender, RoutedEventArgs e)
    {
        if (DataContext is ActivityViewModel vm) vm.Daily.RefreshHistory();
    }

    private void OpenRecord(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not ActivityViewModel vm || sender is not Button { DataContext: ActivityRun run }) return;
        vm.Selected = run;
        RecordScroll.ScrollToHome();
    }

    private void BackToHistory(object? sender, RoutedEventArgs e)
    {
        if (DataContext is ActivityViewModel vm) vm.Selected = null;
    }

    private void ClearLogs(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not ActivityViewModel vm) return;
        vm.Lines.Clear();
        vm.Notice = "";
        ReportSwitch.IsChecked = false;
    }

    private void CancelClear(object? sender, RoutedEventArgs e) => HistoryClearButton.Flyout?.Hide();

    private void ClearHistory(object? sender, RoutedEventArgs e)
    {
        HistoryClearButton.Flyout?.Hide();
        if (DataContext is ActivityViewModel vm) vm.Daily.ClearHistory();
    }

    private async void ExportLogs(object? sender, RoutedEventArgs e) => await ExportAsync(false);
    private async void ExportZip(object? sender, RoutedEventArgs e) => await ExportAsync(true);

    private async Task ExportAsync(bool zip)
    {
        ExportButton.Flyout?.Hide();
        if (DataContext is not ActivityViewModel vm || TopLevel.GetTopLevel(this) is not { } window
            || vm.CaptureExport() is not { } export) return;
        var daily = vm.Daily;
        var extension = zip ? "zip" : "txt";
        var format = zip ? new FilePickerFileType("ZIP 压缩包") { Patterns = ["*.zip"] } : FilePickerFileTypes.TextPlain;
        vm.Exporting = true;
        try
        {
            vm.Notice = "";
            var file = await window.StorageProvider.SaveFilePickerAsync(new FilePickerSaveOptions
            {
                Title = zip ? "导出日志和调试截图" : "导出运行日志",
                SuggestedFileName = $"MaaSVWB-{export.Finished.ToLocalTime():yyyyMMdd-HHmmss}.{extension}",
                DefaultExtension = extension,
                FileTypeChoices = [format]
            });
            if (file is null) return;
            var message = "已导出文本日志。";
            await using (var stream = await file.OpenWriteAsync())
            {
                if (stream.CanSeek) stream.SetLength(0);
                if (zip)
                {
                    vm.Notice = "正在打包日志和调试截图…";
                    message = await Task.Run(() => export.WriteZip(stream));
                }
                else
                {
                    await using var writer = new StreamWriter(stream);
                    await writer.WriteAsync(export.Text);
                }
            }
            if (vm.Daily == daily) vm.Notice = message;
        }
        catch (Exception error)
        {
            vm.Notice = $"日志导出失败，{error.Message}";
        }
        finally { vm.Exporting = false; }
    }
}
