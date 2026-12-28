using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class SettingsView : UserControl
{
    public SettingsView() => InitializeComponent();

    private async void ImportCardResources(object? sender, RoutedEventArgs args)
    {
        if (sender is not Button { DataContext: TrackerViewModel tracker } ||
            TopLevel.GetTopLevel(this) is not { } window) return;
        var files = await window.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = "选择记牌器资源包 cards.zip",
            FileTypeFilter = [new FilePickerFileType("ZIP 资源包") { Patterns = ["*.zip"] }],
        });
        if (files.FirstOrDefault()?.TryGetLocalPath() is { } path) await tracker.ImportResourcesAsync(path);
    }
}
