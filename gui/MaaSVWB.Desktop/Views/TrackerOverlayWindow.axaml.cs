using System.ComponentModel;
using Avalonia.Controls;
using Avalonia.Input;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class TrackerOverlayWindow : Window
{
    private TrackerOverlayInput? _input;
    private TrackerViewModel? _model;

    internal event Action<string>? InputModeFailed;

    public TrackerOverlayWindow() => InitializeComponent();

    protected override void OnOpened(EventArgs e)
    {
        base.OnOpened(e);
        if (DataContext is not TrackerViewModel model) return;
        _model = model;
        _input = new TrackerOverlayInput(TryGetPlatformHandle()?.Handle ?? 0);
        _model.PropertyChanged += OnModelChanged;
        ApplyClickThrough();
    }

    protected override void OnClosed(EventArgs e)
    {
        if (_model is not null) _model.PropertyChanged -= OnModelChanged;
        base.OnClosed(e);
    }

    private void OnModelChanged(object? sender, PropertyChangedEventArgs e)
    {
        if (e.PropertyName == nameof(TrackerViewModel.ClickThrough)) ApplyClickThrough();
    }

    private void ApplyClickThrough()
    {
        if (_model is null || _input is null) return;
        try
        {
            _input.SetClickThrough(_model.ClickThrough);
        }
        catch (Win32Exception error)
        {
            InputModeFailed?.Invoke(Tr("trackerOverlayWindow.cannotChangeClickThroughOverlayClosed", error.NativeErrorCode));
            Close();
            _model.ClickThrough = false;
        }
    }

    private void EnableClickThrough(object? sender, Avalonia.Interactivity.RoutedEventArgs args)
    {
        if (_model is not null) _model.ClickThrough = true;
    }

    private void CloseOverlay(object? sender, Avalonia.Interactivity.RoutedEventArgs args) => Close();

    private void DragHeader(object? sender, PointerPressedEventArgs args)
    {
        if (args.GetCurrentPoint(this).Properties.IsLeftButtonPressed) BeginMoveDrag(args);
    }

    private void ResizeHandle(object? sender, PointerPressedEventArgs args)
    {
        if (args.GetCurrentPoint(this).Properties.IsLeftButtonPressed)
            BeginResizeDrag(WindowEdge.SouthEast, args);
    }
}
