using System.Net;
using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public sealed record CardResourceRelease(int SchemaVersion, long Version, string Snapshot, string ArtVersion,
    int ImageCount, int Bytes, string Sha256, string Url);

/// <summary>Follow the resource branch, then fetch the pack at its exact version tag.</summary>
public sealed class CardResourceFeed(HttpClient? http = null)
{
    private const string Refs = "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/";
    private static readonly HttpClient Client = new(new HttpClientHandler
    {
        UseCookies = false, AllowAutoRedirect = false,
    });

    public async Task<CardResourceRelease> CheckAsync(CancellationToken token)
    {
        var bytes = await FetchAsync(new Uri(Refs + "heads/card-resources/version.json"), 16 * 1024, token);
        var release = JsonSerializer.Deserialize<CardResourceRelease>(bytes, TrackerSnapshot.Json);
        if (release is not { SchemaVersion: 1, Version: > 0, ImageCount: > 0 and <= 10000,
                Snapshot.Length: > 0 and <= 128, ArtVersion.Length: > 0 and <= 128,
                Bytes: > 0 and <= 32 * 1024 * 1024, Sha256.Length: 64 }
            || !release.Sha256.All(char.IsAsciiHexDigitLower)
            || release.Url != $"{Refs}tags/cards-{release.Version}/cards.zip")
            throw new InvalidDataException(Tr("cardResourceFeed.invalidCardResourceManifest"));
        return release;
    }

    public async Task<byte[]> DownloadAsync(CardResourceRelease release, CancellationToken token)
    {
        var bytes = await FetchAsync(new Uri($"{Refs}tags/cards-{release.Version}/cards.zip"),
            release.Bytes, token);
        if (bytes.Length != release.Bytes) throw new InvalidDataException(Tr("cardResourceFeed.cardPackLengthMismatch"));
        return bytes;
    }

    private async Task<byte[]> FetchAsync(Uri uri, int limit, CancellationToken token)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(limit <= 16384 ? 15 : 90));
        using var request = new HttpRequestMessage(HttpMethod.Get, uri);
        request.Headers.UserAgent.ParseAdd("MaaSVWB/CardResources");
        using var response = await (http ?? Client).SendAsync(request,
            HttpCompletionOption.ResponseHeadersRead, timeout.Token);
        if (response.StatusCode == HttpStatusCode.NotFound)
            throw new InvalidDataException(Tr("cardResourceFeed.noPublishedCardResourcesFoundImport"));
        response.EnsureSuccessStatusCode();
        if (response.Content.Headers.ContentLength > limit) throw new InvalidDataException(Tr("cardResourceFeed.resourceFileTooLarge"));
        await response.Content.LoadIntoBufferAsync(limit, timeout.Token);
        return await response.Content.ReadAsByteArrayAsync(timeout.Token);
    }
}
