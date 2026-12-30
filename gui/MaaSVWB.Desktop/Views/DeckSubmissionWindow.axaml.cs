using Avalonia.Controls;
using Avalonia.Interactivity;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class DeckSubmissionWindow : Window
{
    public DeckSubmissionWindow() => InitializeComponent();
    private void OnClose(object? sender, RoutedEventArgs e) => Close();

    private async void OnCopy(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not DeckSubmissionViewModel { CanSubmit: true } draft) return;
        draft.Message = await DeckHubView.CopyAsync(this, draft.Body)
            ? "已复制投稿内容，可自行交给维护者。" : "剪贴板不可用，请从投稿预览中手动复制。";
    }

    private async void OnGitHub(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not DeckSubmissionViewModel { CanSubmit: true } draft) return;
        var uri = draft.FormUri(out var needsPaste);
        if (needsPaste && !await DeckHubView.CopyAsync(this, draft.Body))
        {
            draft.Message = "长稿复制失败，请手动复制后再投稿。";
            return;
        }
        if (!draft.CanSubmit || !IsVisible) return;
        draft.Message = !DeckHubView.OpenWebPage(uri) ? "无法打开浏览器，可复制内容交给维护者。"
            : needsPaste ? "已复制长稿，请粘贴到「牌组投稿」栏并在网页确认。"
            : "请在网页核对并提交。若未预填，请复制投稿内容后粘贴。";
    }
}
