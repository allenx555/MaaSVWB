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
            ? Tr("hub.draftCopied") : Tr("hub.draftClipboard");
    }

    private async void OnGitHub(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not DeckSubmissionViewModel { CanSubmit: true } draft) return;
        var uri = draft.FormUri(out var needsPaste);
        if (needsPaste && !await DeckHubView.CopyAsync(this, draft.Body))
        {
            draft.Message = Tr("hub.draftCopyFailed");
            return;
        }
        if (!draft.CanSubmit || !IsVisible) return;
        draft.Message = !DeckHubView.OpenWebPage(uri) ? Tr("hub.draftBrowser")
            : needsPaste ? Tr("hub.pasteDraft")
            : Tr("hub.confirmDraft");
    }
}
