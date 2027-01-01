using Avalonia.Controls;
using Avalonia.Interactivity;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class DungeonDeckView : UserControl
{
    public DungeonDeckView() => InitializeComponent();

    private async void ShowQrCode(object? sender, RoutedEventArgs e)
    {
        if (sender is not Button button ||
            TopLevel.GetTopLevel(this) is not Window { DataContext: MainWindowViewModel window } owner) return;
        if (DungeonProfile.RecommendedDeckCode(window.DungeonProfiles) is { } code)
            await DeckQrWindow.ShowAsync(owner, new DeckQrCode(DungeonDeck.DefaultName, code));
        else await ShowResult(button, "未找到推荐码");
    }

    private async void CopyDeck(object? sender, RoutedEventArgs e)
    {
        if (sender is not Button button ||
            TopLevel.GetTopLevel(this)?.DataContext is not MainWindowViewModel window) return;
        var text = DungeonProfile.RecommendedDeckText(window.DungeonProfiles);
        button.IsEnabled = false;
        var message = text == null ? "未找到推荐码" :
            await DeckHubView.CopyAsync(this, text) ? "已复制" : "复制失败，请重试";
        await ShowResult(button, message);
    }

    private static async Task ShowResult(Button button, string message)
    {
        var label = button.Content;
        button.IsEnabled = false;
        button.Content = message;
        await Task.Delay(2000);
        button.Content = label;
        button.IsEnabled = true;
    }
}
