using Avalonia.Controls;
using Avalonia.Input.Platform;
using Avalonia.Interactivity;
using Avalonia.Media.Imaging;
using Avalonia.Platform.Storage;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class DeckQrWindow : Window
{
    public DeckQrWindow() => InitializeComponent();

    internal static async Task ShowAsync(Window owner, DeckQrCode deck)
    {
        using var stream = new MemoryStream(deck.Png, writable: false);
        using var bitmap = new Bitmap(stream);
        var dialog = new DeckQrWindow { DataContext = deck };
        dialog.CodeImage.Width = dialog.CodeImage.Height = bitmap.PixelSize.Width / 2;
        dialog.CodeImage.Source = bitmap;
        await dialog.ShowDialog(owner);
    }

    private void OnClose(object? sender, RoutedEventArgs e) => Close();

    private void Notify(string message)
    {
        Status.Text = message;
        Status.IsVisible = true;
    }

    private async void OnCopy(object? sender, RoutedEventArgs e)
    {
        if (Clipboard is not { } clipboard || DataContext is not DeckQrCode deck)
        {
            Notify("剪贴板不可用，请保存图片。");
            return;
        }
        try
        {
            // The clipboard can retain its bitmap after the dialog disposes the preview.
            using var stream = new MemoryStream(deck.Png, writable: false);
            await clipboard.SetBitmapAsync(new Bitmap(stream));
            await clipboard.FlushAsync();
            Notify("已复制二维码图片。");
        }
        catch (Exception ex) when (ex is System.Runtime.InteropServices.ExternalException or IOException
            or UnauthorizedAccessException or InvalidOperationException or NotSupportedException)
        {
            Notify("复制失败，请重试或保存图片。");
        }
    }

    private async void OnSave(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not DeckQrCode deck) return;
        try
        {
            using var file = await StorageProvider.SaveFilePickerAsync(new FilePickerSaveOptions
            {
                Title = "保存国际服牌组二维码",
                SuggestedFileName = deck.FileName,
                DefaultExtension = "png",
                FileTypeChoices = [FilePickerFileTypes.ImagePng],
                ShowOverwritePrompt = true,
            });
            if (file == null) return;
            await using (var stream = await file.OpenWriteAsync())
            {
                if (stream.CanSeek) stream.SetLength(0);
                await stream.WriteAsync(deck.Png);
            }
            Notify($"已保存 {file.Name}");
        }
        catch (OperationCanceledException) { }
        catch (Exception ex) when (ex is System.Runtime.InteropServices.ExternalException or IOException
            or UnauthorizedAccessException or InvalidOperationException or NotSupportedException or ArgumentException)
        {
            Notify($"保存失败，{ex.Message}");
        }
    }
}
