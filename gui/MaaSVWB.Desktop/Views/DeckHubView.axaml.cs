using System.ComponentModel;
using System.Diagnostics;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class DeckHubView : UserControl
{
    public event Action? TrackerRequested;
    private DeckHubViewModel? Hub => DataContext as DeckHubViewModel;

    public DeckHubView()
    {
        InitializeComponent();
        var save = SaveButton.Flyout!;
        DeckHubViewModel? copyOwner = null;
        save.Opened += (_, _) =>
        {
            copyOwner = Hub;
            copyOwner?.BeginCopy();
        };
        save.Closed += (_, _) =>
        {
            copyOwner?.EndCopy();
            copyOwner = null;
        };
        Loaded += (_, _) => Hub?.Open();
        DataContextChanged += (_, _) =>
        {
            if (save.IsOpen) save.Hide();
            if (IsLoaded) Hub?.Open();
        };
    }

    private void OnReset(object? sender, RoutedEventArgs e) => Hub?.ResetFilters();
    private async void OnImport(object? sender, RoutedEventArgs e)
    {
        if (Hub is not { Updating: false } hub || TopLevel.GetTopLevel(this) is not { } owner) return;
        var files = await owner.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = Tr("hub.import"),
            FileTypeFilter = [new FilePickerFileType(Tr("hub.json")) { Patterns = ["*.json"] }],
        });
        if (files.FirstOrDefault()?.TryGetLocalPath() is { } file) await hub.UpdateAsync(file);
    }
    private void OnFavorite(object? sender, RoutedEventArgs e) => Hub?.ToggleFavorite();
    private void OnAcknowledge(object? sender, RoutedEventArgs e) => Hub?.ToggleFavorite(true);
    private void OnToggleDateOrder(object? sender, RoutedEventArgs e) => Hub?.ToggleDateOrder();
    private void OnRevision(object? sender, RoutedEventArgs e)
    {
        if (sender is Button { DataContext: PublishedDeck deck }) Hub?.ShowRevision(deck);
    }

    private void OnLoad(object? sender, RoutedEventArgs e)
    {
        if (Hub?.LoadTracker() == true) TrackerRequested?.Invoke();
    }

    private void OnSave(object? sender, RoutedEventArgs e)
    {
        if (Hub is { CopySource: not null } hub) hub.SaveCopy();
        SaveButton.Flyout?.Hide();
    }

    private async void OnSubmit(object? sender, RoutedEventArgs e)
    {
        if (Hub is not { } hub || TopLevel.GetTopLevel(this) is not Window owner) return;
        var local = hub.Current is { IsPublic: false } ? hub.Current : null;
        var dialog = new DeckSubmissionWindow { DataContext = hub.Draft(local) };
        await dialog.ShowDialog(owner);
    }

    private void OnPortal(object? sender, RoutedEventArgs e)
    {
        if (Hub is not { Current: { IsPublic: true } item } hub) return;
        if (!OpenWebPage(new Uri(item.Portal))) hub.Status = Tr("hub.browserError");
    }

    internal static bool OpenWebPage(Uri address)
    {
        if (address.Scheme != Uri.UriSchemeHttps || address.Host is not ("github.com" or "shadowverse-wb.com")) return false;
        try
        {
            using var process = Process.Start(new ProcessStartInfo(address.AbsoluteUri) { UseShellExecute = true });
            return true;
        }
        catch (Exception ex) when (ex is Win32Exception or InvalidOperationException or NotSupportedException) { return false; }
    }

    private DeckItem? ActionDeck(object? sender) => Hub?.DeckForAction((sender as Button)?.DataContext as DeckItem);

    private async void OnCopy(object? sender, RoutedEventArgs e)
    {
        if (ActionDeck(sender) is { } item) await Copy(item.Code, Tr("hub.cnCopied", item.Name));
    }

    private async void OnQrCode(object? sender, RoutedEventArgs e)
    {
        if (ActionDeck(sender) is { } item && TopLevel.GetTopLevel(this) is Window owner)
            await DeckQrWindow.ShowAsync(owner, new DeckQrCode(item.Name, item.Code, item.Reference));
    }

    private async void OnShare(object? sender, RoutedEventArgs e)
    {
        if (Hub?.Current is { } item) await Copy(item.Share, Tr("hub.shared", item.Name));
    }

    private async Task Copy(string value, string message)
    {
        if (Hub is { } hub)
            hub.Status = await CopyAsync(this, value) ? message : Tr("hub.noClipboard");
    }

    internal static async Task<bool> CopyAsync(Control control, string value)
    {
        if (TopLevel.GetTopLevel(control)?.Clipboard is not { } clipboard) return false;
        try { await clipboard.SetTextAsync(value); return true; }
        catch (Exception ex) when (ex is System.Runtime.InteropServices.ExternalException or InvalidOperationException
            or NotSupportedException or IOException or UnauthorizedAccessException) { return false; }
    }
}
