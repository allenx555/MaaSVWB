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
        Text = Tr("trackerCardArt.noArt"), FontSize = 11,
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
        if (!IsLoaded || DataContext is not ICardArtwork row || !row.ShowArt ||
            string.IsNullOrEmpty(row.ImageId) || !row.ImageId.All(char.IsAsciiDigit)) return;

        var key = $"{row.ArtRevision}|{row.ArtDirectory}|{row.ImageId}";
        // On the UI thread, share in-flight decodes across both windows. Eviction
        // drops the cache reference only: a displayed bitmap can still be in use.
        if (!Thumbnails.TryGetValue(key, out var thumbnail))
        {
            if (Thumbnails.Count >= 80) Thumbnails.Remove(Thumbnails.Keys.First());
            Thumbnails[key] = thumbnail = DecodeAsync(row);
        }
        var bitmap = await thumbnail;
        if (bitmap is null && Thumbnails.GetValueOrDefault(key) == thumbnail) Thumbnails.Remove(key);
        if (!ReferenceEquals(DataContext, row) || !IsLoaded || bitmap is null) return;
        _image.Source = bitmap;
        _fallback.IsVisible = false;
    }

    private static async Task<Bitmap?> DecodeAsync(ICardArtwork row)
    {
        await Decoders.WaitAsync();
        try
        {
            return await Task.Run(() => Decode(row));
        }
        finally { Decoders.Release(); }
    }

    private static Bitmap? Decode(ICardArtwork row)
    {
        var directory = row.ArtDirectory;
        if (Path.IsPathFullyQualified(directory) && !directory.StartsWith(@"\\") && !directory.StartsWith("//"))
        {
            var id = row.ImageId;
            foreach (var folder in new[] { directory, Path.Combine(directory, "wizard2") })
            foreach (var name in new[] { $"{id}_{id}.png", $"{id}.png", $"{id}_{id}.webp", $"{id}.webp" })
            {
                var path = Path.Combine(folder, name);
                if (File.Exists(path) && TryDecode(() => File.OpenRead(path)) is { } bitmap) return bitmap;
            }
        }
        return row.PackedArt is { } art ? TryDecode(() => new MemoryStream(art, writable: false)) : null;
    }

    private static Bitmap? TryDecode(Func<Stream> open)
    {
        try
        {
            using var stream = open();
            return Bitmap.DecodeToWidth(stream, 120);
        }
        // Avalonia.Skia 11.3 can dereference a null codec on corrupt input.
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or ArgumentException
            or InvalidOperationException or NotSupportedException or NullReferenceException or InvalidDataException
            or OverflowException or FormatException) { return null; }
    }
}
