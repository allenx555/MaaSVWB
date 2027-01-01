using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class AndroidStartupView : UserControl
{
    public AndroidStartupView() => InitializeComponent();

    private async void PickCli(object? sender, RoutedEventArgs args)
    {
        if (DataContext is not DailyViewModel { Android: true, Idle: true } view ||
            TopLevel.GetTopLevel(this) is not { } window) return;
        var files = await window.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = Tr("androidStartupView.selectMumuLauncherAndroid"),
            FileTypeFilter = [new FilePickerFileType("MuMu CLI") { Patterns = ["mumu-cli.exe"] }]
        });
        if (files.FirstOrDefault()?.TryGetLocalPath() is { } path && view == DataContext && view.Idle)
            view.EmulatorCli = path;
    }
}
