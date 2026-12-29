using Avalonia.Controls;
using Avalonia.Interactivity;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class DungeonView : UserControl
{
    public DungeonView() => InitializeComponent();

    private async void OnCopyDeckCode(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not MainWindowViewModel { SelectedDungeonProfile.RecommendedCode: { } code }) return;
        const string unavailable = "无法写入剪贴板，请从下方手动复制牌组码。";
        if (TopLevel.GetTopLevel(this)?.Clipboard is not { } clipboard)
        {
            DeckCodeHint.Text = unavailable;
            return;
        }
        try
        {
            await clipboard.SetTextAsync(code);
            DeckCodeHint.Text = "牌组码已复制，请在游戏内导入并选用这副牌组。";
        }
        catch (System.Runtime.InteropServices.ExternalException)
        {
            DeckCodeHint.Text = unavailable;
        }
    }
}
