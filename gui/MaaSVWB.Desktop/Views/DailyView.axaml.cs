using Avalonia;
using Avalonia.Controls;
using Avalonia.Input;
using Avalonia.Interactivity;
using Avalonia.VisualTree;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class DailyView : UserControl
{
    private DailyItem? _dragged;
    private Border? _target;

    public DailyView() => InitializeComponent();

    private DailyViewModel? Current => (DataContext as MainWindowViewModel)?.Daily;
    private void LoadPreset(object? sender, RoutedEventArgs e) => Current?.LoadPreset();
    private void SavePreset(object? sender, RoutedEventArgs e) => Current?.SavePreset(false);
    private void CopyPreset(object? sender, RoutedEventArgs e) => Current?.SavePreset(true);
    private void DeletePreset(object? sender, RoutedEventArgs e) => Current?.DeletePreset();
    private void KeepPreset(object? sender, RoutedEventArgs e)
    {
        if (Current is { } daily) daily.DeletingPreset = false;
    }

    private void BeginDrag(object? sender, PointerPressedEventArgs e)
    {
        if (sender is not Border { DataContext: DailyItem row } grip || !row.Owner.Idle ||
            !e.GetCurrentPoint(grip).Properties.IsLeftButtonPressed) return;

        _dragged = row;
        e.Pointer.Capture(grip);
        e.Handled = true;
    }

    private void DragRow(object? sender, PointerEventArgs e)
    {
        if (_dragged is null || e.Pointer.Captured != sender) return;
        var y = e.GetPosition(TaskScroller).Y;
        var scroll = y < 20 ? -14 : y > TaskScroller.Bounds.Height - 20 ? 14 : 0;
        if (scroll != 0) TaskScroller.Offset = new Vector(0, TaskScroller.Offset.Y + scroll);

        var target = TaskRows.GetVisualDescendants().OfType<Border>().FirstOrDefault(border =>
            border.Classes.Contains("taskRow") && border.DataContext is DailyItem item && item != _dragged &&
            new Rect(border.Bounds.Size).Contains(e.GetPosition(border)));
        if (target == _target) return;
        _target?.Classes.Remove("dropTarget");
        _target = target;
        _target?.Classes.Add("dropTarget");
    }

    private void DropRow(object? sender, PointerReleasedEventArgs e)
    {
        if (_dragged is not { } source || e.Pointer.Captured != sender) return;
        var target = _target?.DataContext as DailyItem;
        ClearDrag();
        e.Pointer.Capture(null);
        var rows = source.Owner.Items;
        if (target is not null && rows.Contains(target))
            source.Owner.Move(source, rows.IndexOf(target) - rows.IndexOf(source));
        e.Handled = true;
    }

    private void ClearDrag()
    {
        _target?.Classes.Remove("dropTarget");
        _target = null;
        _dragged = null;
    }

    private void CancelDrag(object? sender, PointerCaptureLostEventArgs e) => ClearDrag();

    private void ReorderKey(object? sender, KeyEventArgs e)
    {
        if (sender is not Button { DataContext: DailyItem row } || e.KeyModifiers != KeyModifiers.Alt
            || e.Key is not (Key.Up or Key.Down)) return;
        row.Owner.Move(row, e.Key == Key.Up ? -1 : 1);
        e.Handled = true;
    }
}
