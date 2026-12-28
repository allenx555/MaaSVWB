using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Views;

/// <summary>Small local thumbnail reused by the main list and the overlay.</summary>
public sealed class TrackerCardArt : Border
{
    private static readonly Dictionary<string, Task<Bitmap?>> Thumbnails = new(StringComparer.OrdinalIgnoreCase);
    private static readonly SemaphoreSlim Decoders = new(2);
    private readonly Image _image = new() { Stretch = Stretch.UniformToFill };
    private readonly TextBlock _fallback = new()
    {
        Text = "无图", FontSize = 11,
        HorizontalAlignment = HorizontalAlignment.Center,
        VerticalAlignment = VerticalAlignment.Center,
    };

    public TrackerCardArt()
    {
        Width = 48;
        Height = 26;
        ClipToBounds = true;
        Bind(BackgroundProperty, this.GetResourceObservable("SvAccentLightBrush"));
        _fallback.Bind(TextBlock.ForegroundProperty, this.GetResourceObservable("SvAccentStrongBrush"));
        CornerRadius = new CornerRadius(4);
        Child = new Grid { Children = { _fallback, _image } };
        DataContextChanged += (_, _) => Refresh();
        Loaded += (_, _) => Refresh();
    }

    private async void Refresh()
    {
        _image.Source = null;
        _fallback.IsVisible = true;
        if (!IsLoaded || DataContext is not TrackerRow row || !row.ShowArt ||
            string.IsNullOrWhiteSpace(row.ArtDirectory) || !Path.IsPathFullyQualified(row.ArtDirectory) ||
            row.ArtDirectory.StartsWith(@"\\") || row.ArtDirectory.StartsWith("//") ||
            string.IsNullOrEmpty(row.ImageId) || !row.ImageId.All(char.IsAsciiDigit)) return;

        var key = Path.Combine(row.ArtDirectory, row.ImageId);
        // On the UI thread, share in-flight decodes across both windows. Eviction
        // drops the cache reference only: a displayed bitmap can still be in use.
        if (!Thumbnails.TryGetValue(key, out var thumbnail))
        {
            if (Thumbnails.Count >= 80) Thumbnails.Remove(Thumbnails.Keys.First());
            Thumbnails[key] = thumbnail = DecodeAsync(row.ArtDirectory, row.ImageId);
        }
        var bitmap = await thumbnail;
        if (!ReferenceEquals(DataContext, row) || !IsLoaded || bitmap is null) return;
        _image.Source = bitmap;
        _fallback.IsVisible = false;
    }

    private static async Task<Bitmap?> DecodeAsync(string directory, string id)
    {
        await Decoders.WaitAsync();
        try
        {
            return await Task.Run(() =>
            {
                var file = $"{id}_{id}.png";
                var paths = new[] { Path.Combine(directory, file), Path.Combine(directory, $"{id}.png"),
                    Path.Combine(directory, "wizard2", file) };
                var path = paths.FirstOrDefault(File.Exists);
                if (path is null) return null;
                using var stream = File.OpenRead(path);
                // Avalonia.Skia 11.3 can dereference a null codec for corrupt PNGs.
                try { return Bitmap.DecodeToWidth(stream, 120); }
                catch (Exception error) when (error is NullReferenceException or InvalidDataException or
                                              OverflowException or FormatException)
                {
                    return null;
                }
            });
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or
                                      ArgumentException or InvalidOperationException or NotSupportedException)
        {
            return null;
        }
        finally
        {
            Decoders.Release();
        }
    }
}
