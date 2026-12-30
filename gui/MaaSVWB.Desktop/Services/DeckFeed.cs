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
            ?? throw new InvalidDataException("未找到内置牌组。");
        using var bytes = new MemoryStream();
        stream.CopyTo(bytes);
        return DeckCatalog.Read(bytes.ToArray(), cards);
    }

    public DeckCatalog Load(TrackerLibrary cards, out string status)
    {
        var catalog = Bundled(cards);
        status = "内置牌组";
        try
        {
            if (File.Exists(_file))
            {
                if (new FileInfo(_file).Length > DeckCatalog.MaxBytes) throw new InvalidDataException();
                var cached = DeckCatalog.Read(File.ReadAllBytes(_file), cards);
                if (cached.Version > catalog.Version)
                {
                    CheckUpgrade(catalog, cached);
                    status = "本地缓存";
                    return cached;
                }
            }
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or JsonException or UnauthorizedAccessException)
        {
            status = "缓存不可用，使用内置牌组";
        }
        return catalog;
    }

    public static void CheckUpgrade(DeckCatalog current, DeckCatalog next)
    {
        if (next.Version <= current.Version) throw new InvalidDataException("请递增牌组库版本。");
        var ids = next.Decks.Select(d => d.Id).ToHashSet();
        var revisions = next.Decks.ToDictionary(d => (d.Id, d.Revision));
        foreach (var old in current.Decks)
        {
            if (!ids.Contains(old.Id)) continue; // A maintainer can withdraw the entire entry.
            if (!revisions.TryGetValue((old.Id, old.Revision), out var revision) || revision.Code != old.Code)
                throw new InvalidDataException($"{old.Id}@{old.Revision} 的历史牌表有变化，请保留旧版并新增修订版。");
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
            throw new InvalidDataException("暂未发布在线牌组库，仍可浏览本地内容。");
        response.EnsureSuccessStatusCode();
        if (response.Content.Headers.ContentLength > DeckCatalog.MaxBytes)
            throw new InvalidDataException("牌组文件过大。");
        await response.Content.LoadIntoBufferAsync(DeckCatalog.MaxBytes, timeout.Token);
        var bytes = await response.Content.ReadAsByteArrayAsync(timeout.Token);
        return await InstallAsync(cards, previous, bytes, timeout.Token);
    }

    public async Task<DeckCatalog?> ImportAsync(TrackerLibrary cards, DeckCatalog previous, string path, CancellationToken token)
    {
        if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\") || path.StartsWith("//"))
            throw new InvalidDataException("请选择本地牌组库 JSON。");
        using var stream = File.OpenRead(path);
        if (stream.Length is <= 0 or > DeckCatalog.MaxBytes)
            throw new InvalidDataException("请选择 2 MB 以内的牌组库 JSON。");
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
                var cached = Load(cards, out _);
                if (cached.Version >= next.Version) return cached;
                CheckUpgrade(cached, next);
                token.ThrowIfCancellationRequested();
                File.Move(temporary, _file, overwrite: true);
                return next;
            }
            finally { File.Delete(temporary); }
        }, token);
}
