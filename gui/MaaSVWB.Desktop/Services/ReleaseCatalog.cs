using System.Runtime.InteropServices;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace MaaSVWB.Desktop.Services;

// Keep the tag grammar in sync with tools/release_notes.py. Compare numeric
// identifiers numerically, including preview dates, beta.10 and rc.2.
public sealed partial record ReleaseTag(Version Number, string Suffix) : IComparable<ReleaseTag>
{
    [GeneratedRegex(@"^v(?<number>[0-9]+\.[0-9]+\.[0-9]+)(?:-(?<suffix>(?:alpha|beta|rc|preview|dev|ci)[0-9]*(?:\.[0-9a-zA-Z]+)*))?\z")]
    private static partial Regex VersionPattern();
    [GeneratedRegex(@"^([a-z]+)([0-9]+)")]
    private static partial Regex AttachedNumber();

    public static ReleaseTag? Parse(string? value)
    {
        if (value is not { Length: > 0 and <= 128 }) return null;
        var match = VersionPattern().Match(value);
        return match.Success && Version.TryParse(match.Groups["number"].Value, out var number)
            ? new(number, AttachedNumber().Replace(match.Groups["suffix"].Value, "$1.$2")) : null;
    }

    public int CompareTo(ReleaseTag? other)
    {
        if (other is null) return 1;
        var result = Number.CompareTo(other.Number);
        if (result != 0) return result;
        if (Suffix == "" || other.Suffix == "")
            return (Suffix == "").CompareTo(other.Suffix == "");
        var left = Suffix.Split('.');
        var right = other.Suffix.Split('.');
        for (var i = 0; i < Math.Min(left.Length, right.Length); i++)
        {
            if (left[i] == right[i]) continue;
            var a = long.TryParse(left[i], out var av);
            var b = long.TryParse(right[i], out var bv);
            if (a != b) return a ? -1 : 1;
            result = a ? av.CompareTo(bv) : string.CompareOrdinal(left[i], right[i]);
            if (result != 0) return result;
        }
        return left.Length.CompareTo(right.Length);
    }
}

public sealed record PublishedRelease(string Tag, ReleaseTag Version, string Notes)
{
    internal ReleasePackage? Package { get; init; }

    // Only construct links from validated tags. Never open URLs supplied by release metadata.
    public string Page => PageFor(Tag);
    internal static string PageFor(string tag) => $"{ReleaseCatalog.Repository}/releases/tag/{Uri.EscapeDataString(tag)}";
}

public static class ReleaseCatalog
{
    public const string Repository = "https://github.com/allenx555/MaaSVWB";
    private const string Feed = "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/heads/update-resources/version.json";
    private const string Api = "https://api.github.com/repos/allenx555/MaaSVWB/releases";
    private static readonly HttpClient Client = new(new HttpClientHandler { UseCookies = false, AllowAutoRedirect = false });

    public static string CurrentVersion(string installDirectory)
    {
        // The source interface is a template. Only a packaged interface has the release tag.
        var path = Path.Combine(installDirectory, "interface.json");
        if (!File.Exists(path)) return Tr("app.devBuild");
        try
        {
            using var stream = File.OpenRead(path);
            using var json = JsonDocument.Parse(stream);
            if (json.RootElement.TryGetProperty("version", out var version)
                && version.GetString() is { Length: > 0 and <= 128 } tag) return tag;
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException or InvalidOperationException) { }
        return Tr("releaseCatalog.unknownVersion");
    }

    public static string FrameworkVersion()
    {
        using var stream = typeof(ReleaseCatalog).Assembly.GetManifestResourceStream("MaaSVWB.project_versions.json");
        if (stream is null) return Tr("status.unknown");
        using var json = JsonDocument.Parse(stream);
        return json.RootElement.GetProperty("maafw").GetString() ?? Tr("status.unknown");
    }

    public static async Task<PublishedRelease?> LatestAsync(bool includePrereleases, CancellationToken token,
        HttpClient? client = null)
    {
        token.ThrowIfCancellationRequested();
        client ??= Client;
        try
        {
            using var feed = await FetchAsync(client, Feed, token).ConfigureAwait(false);
            if (ReadFeed(feed.RootElement, includePrereleases) is { } release) return release;
        }
        catch (Exception e) when (e is HttpRequestException or IOException or JsonException
                                  or InvalidOperationException or OperationCanceledException)
        {
            // JsonElement.GetString also rejects malformed Unicode with InvalidOperationException.
            // Allow a Raw timeout to fall back, but never retry a caller cancellation.
        }

        token.ThrowIfCancellationRequested();
        var url = Api + (includePrereleases ? "?per_page=30" : "/latest");
        using var json = await FetchAsync(client, url, token).ConfigureAwait(false);
        var root = json.RootElement;
        if (!includePrereleases) return Read(root, false);
        if (root.ValueKind != JsonValueKind.Array) throw new JsonException();
        return root.EnumerateArray().Select(item => Read(item, true))
            .OfType<PublishedRelease>().MaxBy(item => item.Version);
    }

    private static async Task<JsonDocument> FetchAsync(HttpClient client, string url, CancellationToken token)
    {
        bool raw = url == Feed;
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(raw ? 4 : 12));
        using var request = new HttpRequestMessage(HttpMethod.Get, url);
        request.Headers.UserAgent.ParseAdd("MaaSVWB-Desktop");
        if (!raw) request.Headers.Accept.ParseAdd("application/vnd.github+json");
        using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token)
            .ConfigureAwait(false);
        response.EnsureSuccessStatusCode();
        await response.Content.LoadIntoBufferAsync((raw ? 1 : 4) * 1024 * 1024, timeout.Token).ConfigureAwait(false);
        return JsonDocument.Parse(await response.Content.ReadAsByteArrayAsync(timeout.Token).ConfigureAwait(false));
    }

    private static PublishedRelease? ReadFeed(JsonElement root, bool includePrereleases)
    {
        if (root.ValueKind != JsonValueKind.Object ||
            !root.TryGetProperty("schema_version", out var schema) || schema.ValueKind != JsonValueKind.Number ||
            !schema.TryGetInt32(out var version) || version != 1 ||
            !root.TryGetProperty("releases", out var releases) || releases.ValueKind != JsonValueKind.Array) return null;

        PublishedRelease? latest = null;
        foreach (var item in releases.EnumerateArray())
        {
            // An incomplete snapshot must not hide a newer release or bypass package verification.
            if (Read(item, true) is not { Package: not null } candidate ||
                !item.TryGetProperty("prerelease", out var preview) ||
                preview.ValueKind != (candidate.Version.Suffix == "" ? JsonValueKind.False : JsonValueKind.True))
                return null;
            if (!includePrereleases && preview.ValueKind == JsonValueKind.True) continue;
            if (latest is null || candidate.Version.CompareTo(latest.Version) > 0) latest = candidate;
        }
        return latest;
    }

    private static PublishedRelease? Read(JsonElement item, bool includePrereleases)
    {
        if (item.ValueKind != JsonValueKind.Object
            || !item.TryGetProperty("draft", out var draft) || draft.ValueKind != JsonValueKind.False
            || !item.TryGetProperty("tag_name", out var tag) || tag.ValueKind != JsonValueKind.String
            || ReleaseTag.Parse(tag.GetString()) is not { } version) return null;
        if (!includePrereleases && (version.Suffix != "" || !item.TryGetProperty("prerelease", out var preview)
            || preview.ValueKind != JsonValueKind.False)) return null;
        var notes = item.TryGetProperty("body", out var body) && body.ValueKind == JsonValueKind.String
            ? body.GetString()?.Trim() : null;
        var name = tag.GetString()!;
        return new(name, version, DisplayNotes(notes))
        {
            Package = ReleasePackage.Find(item, name, RuntimeInformation.ProcessArchitecture)
        };
    }

    // Render the release template's headings and lists as plain text in both
    // the update tab and the notice. Never render HTML or load remote content.
    internal static string DisplayNotes(string? notes, bool truncate = true)
    {
        if (string.IsNullOrEmpty(notes)) return Tr("releaseCatalog.noReleaseNotesVersion");
        if (truncate && notes.Length > 4000)
        {
            var length = char.IsHighSurrogate(notes[3999]) ? 3999 : 4000;
            notes = notes[..length] + "\n…前往发布页查看完整说明。";
        }
        return string.Join('\n', notes.ReplaceLineEndings("\n").Split('\n').Select(line =>
            line.StartsWith("### ", StringComparison.Ordinal) ? line[4..] :
            line.StartsWith("## ", StringComparison.Ordinal) ? line[3..] :
            line.StartsWith("- ", StringComparison.Ordinal) ? "• " + line[2..] : line));
    }
}
