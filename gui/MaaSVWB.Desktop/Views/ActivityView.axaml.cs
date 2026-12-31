using Avalonia.Controls;
using Avalonia.Interactivity;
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
}
