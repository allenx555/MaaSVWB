using Avalonia.Controls;
using Avalonia.Interactivity;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class DungeonDeckView : UserControl
{
    public DungeonDeckView() => InitializeComponent();

    private async void CopyDeck(object? sender, RoutedEventArgs e)
    {
        if (sender is not Button button || TopLevel.GetTopLevel(this) is not { DataContext: MainWindowViewModel window } host)
            return;
        var text = DungeonProfile.RecommendedDeckText(window.DungeonProfiles);
        button.IsEnabled = false;
        try
        {
            if (text is null) button.Content = "未找到推荐码";
            else if (host.Clipboard is not { } clipboard) button.Content = "剪贴板不可用";
            else
            {
                await clipboard.SetTextAsync(text);
                button.Content = "已复制";
            }
        }
        catch (System.Runtime.InteropServices.ExternalException)
        {
            button.Content = "复制失败，请重试";
        }
        finally
        {
            await Task.Delay(2000);
            button.Content = "复制牌组码";
            button.IsEnabled = true;
        }
    }
}
