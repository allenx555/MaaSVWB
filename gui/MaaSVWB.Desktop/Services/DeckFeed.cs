using System.Net;
using System.Text.Json;

namespace MaaSVWB.Desktop.Services;

/// <summary>One bounded JSON snapshot per release, embedded for offline use and cached only after validation.</summary>
public sealed class DeckFeed(string directory, HttpClient? http = null)
{
    private const string Address = "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/heads/deck-resources/library.json";
    private static readonly HttpClient Client = new(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false });
    private readonly string _file = Path.Combine(directory, "library.json");

    public static DeckCatalog Bundled(TrackerLibrary cards)
    {
        using var stream = typeof(DeckFeed).Assembly.GetManifestResourceStream("MaaSVWB.decks.json")
            ?? throw new InvalidDataException(Tr("hub.missingBundled"));
        using var bytes = new MemoryStream();
        stream.CopyTo(bytes);
        return DeckCatalog.Read(bytes.ToArray(), cards);
    }

    public DeckCatalog Load(TrackerLibrary cards, out string status)
    {
        var catalog = Bundled(cards);
        status = Tr("hub.bundled");
        try
        {
            var cached = ReadCache(catalog);
            if (cached != null)
            {
                cached.ValidateCards(cards);
                status = Tr("hub.cache");
                return cached;
            }
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or JsonException or UnauthorizedAccessException)
        {
            status = Tr("hub.noCache");
        }
        return catalog;
    }

    private DeckCatalog? ReadCache(DeckCatalog bundled)
    {
        try
        {
            using var file = new FileStream(_file, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
            if (file.Length > DeckCatalog.MaxBytes) throw new InvalidDataException();
            var bytes = new byte[file.Length];
            file.ReadExactly(bytes);
            var cached = DeckCatalog.ReadSnapshot(bytes);
            if (cached.Version <= bundled.Version) return null;
            // A conflict with shipped history invalidates the cache for every profile.
            // Keep card-index validation separate so an older profile cannot discard newer cards.
            CheckUpgrade(bundled, cached);
            return cached;
        }
        catch (FileNotFoundException) { return null; }
        catch (DirectoryNotFoundException) { return null; }
    }

    public static void CheckUpgrade(DeckCatalog current, DeckCatalog next)
    {
        if (next.Version <= current.Version) throw new InvalidDataException(Tr("hub.versionRequired"));
        var ids = next.Decks.Select(d => d.Id).ToHashSet();
        var revisions = next.Decks.ToDictionary(d => (d.Id, d.Revision));
        foreach (var old in current.Decks)
        {
            if (!ids.Contains(old.Id)) continue; // A maintainer can withdraw the entire entry.
            if (!revisions.TryGetValue((old.Id, old.Revision), out var revision) || revision.Code != old.Code)
                throw new InvalidDataException(Tr("hub.modifiedRevision", old.Id, old.Revision));
        }
    }

    public async Task<DeckCatalog?> RefreshAsync(TrackerLibrary cards, DeckCatalog previous, CancellationToken token)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(15));
        using var request = new HttpRequestMessage(HttpMethod.Get, Address);
        request.Headers.UserAgent.ParseAdd("MaaSVWB/DeckHub");
        using var response = await (http ?? Client).SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token);
        if (response.StatusCode == HttpStatusCode.NotFound)
            throw new InvalidDataException(Tr("hub.offline"));
        response.EnsureSuccessStatusCode();
        if (response.Content.Headers.ContentLength > DeckCatalog.MaxBytes)
            throw new InvalidDataException(Tr("hub.fileTooLarge"));
        await response.Content.LoadIntoBufferAsync(DeckCatalog.MaxBytes, timeout.Token);
        var bytes = await response.Content.ReadAsByteArrayAsync(timeout.Token);
        return await InstallAsync(cards, previous, bytes, timeout.Token);
    }

    public async Task<DeckCatalog?> ImportAsync(TrackerLibrary cards, DeckCatalog previous, string path, CancellationToken token)
    {
        if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\") || path.StartsWith("//"))
            throw new InvalidDataException(Tr("hub.localOnly"));
        using var stream = File.OpenRead(path);
        if (stream.Length is <= 0 or > DeckCatalog.MaxBytes)
            throw new InvalidDataException(Tr("hub.localLimit"));
        var bytes = new byte[stream.Length];
        await stream.ReadExactlyAsync(bytes, token);
        return await InstallAsync(cards, previous, bytes, token);
    }

    private Task<DeckCatalog?> InstallAsync(TrackerLibrary cards, DeckCatalog previous, byte[] bytes, CancellationToken token) =>
        Task.Run<DeckCatalog?>(() =>
        {
            var next = DeckCatalog.Read(bytes, cards);
            if (next.Version <= previous.Version) return null;
            CheckUpgrade(previous, next);
            Directory.CreateDirectory(directory);
            var temporary = _file + "." + Guid.NewGuid().ToString("N") + ".tmp";
            try
            {
                File.WriteAllBytes(temporary, bytes);
                // Multiple desktop profiles can share this cache. Never replace a newer valid snapshot.
                using var writer = new FileStream(_file + ".lock", FileMode.OpenOrCreate,
                    FileAccess.Write, FileShare.None, 1, FileOptions.DeleteOnClose);
                // Load() may fall back to the bundle for display. Never use that fallback as the
                // on-disk version, and never overwrite the cache when reading it failed with an I/O error.
                var bundled = Bundled(cards);
                CheckUpgrade(bundled, next);
                DeckCatalog? cached;
                try { cached = ReadCache(bundled); }
                catch (Exception ex) when (ex is JsonException or InvalidDataException) { cached = null; }
                if (cached != null)
                {
                    if (cached.Version >= next.Version)
                    {
                        cached.ValidateCards(cards);
                        return cached;
                    }
                    CheckUpgrade(cached, next);
                }
                token.ThrowIfCancellationRequested();
                File.Move(temporary, _file, overwrite: true);
                return next;
            }
            finally { File.Delete(temporary); }
        }, token);
}
