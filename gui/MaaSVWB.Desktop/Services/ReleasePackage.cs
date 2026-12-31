using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;

namespace MaaSVWB.Desktop.Services;

internal sealed record ReleasePackage(string Tag, string Name, long Bytes, string Sha256)
{
    private const long MaxBytes = 512L * 1024 * 1024;
    private static readonly HttpClient Client = new(new HttpClientHandler
    {
        UseCookies = false, AllowAutoRedirect = false
    });

    internal static ReleasePackage? Find(JsonElement release, string tag, Architecture architecture)
    {
        var arch = architecture switch { Architecture.X64 => "x86_64", Architecture.Arm64 => "aarch64", _ => null };
        if (arch is null || ReleaseTag.Parse(tag) is null ||
            !release.TryGetProperty("assets", out var assets) || assets.ValueKind != JsonValueKind.Array) return null;
        var name = $"MaaSVWB-win-{arch}-{tag}.zip";
        ReleasePackage? result = null;
        foreach (var item in assets.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.Object || !item.TryGetProperty("name", out var file) ||
                file.ValueKind != JsonValueKind.String || !file.ValueEquals(name)) continue;
            if (result != null ||
                !item.TryGetProperty("state", out var state) || state.ValueKind != JsonValueKind.String || !state.ValueEquals("uploaded") ||
                !item.TryGetProperty("size", out var size) || size.ValueKind != JsonValueKind.Number ||
                !size.TryGetInt64(out var bytes) || bytes is <= 0 or > MaxBytes ||
                !item.TryGetProperty("digest", out var digest) || digest.ValueKind != JsonValueKind.String ||
                digest.GetString() is not { Length: 71 } hash || !hash.StartsWith("sha256:", StringComparison.Ordinal) ||
                !hash[7..].All(char.IsAsciiHexDigit)) return null;
            result = new(tag, name, bytes, hash[7..]);
        }
        return result;
    }

    private async Task<HttpResponseMessage> OpenAsync(HttpClient client, CancellationToken token)
    {
        // Only follow the signed asset redirect from the fixed repository. Never use
        // browser_download_url, arbitrary mirrors or a URL from the release notes.
        var uri = new Uri($"{ReleaseCatalog.Repository}/releases/download/{Tag}/{Name}");
        for (var hop = 0; hop < 3; hop++)
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, uri);
            request.Headers.UserAgent.ParseAdd("MaaSVWB-Desktop");
            var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, token)
                .ConfigureAwait(false);
            if (response.StatusCode == HttpStatusCode.OK) return response;
            using (response)
            {
                if (response.StatusCode is not (HttpStatusCode.Redirect or HttpStatusCode.TemporaryRedirect or
                    HttpStatusCode.PermanentRedirect or HttpStatusCode.MovedPermanently) ||
                    response.Headers.Location is not { IsAbsoluteUri: true, Scheme: "https", IsDefaultPort: true,
                        UserInfo: "", Host: "release-assets.githubusercontent.com" or "objects.githubusercontent.com" } next)
                    throw new HttpRequestException("下载地址或服务器响应无效。", null, response.StatusCode);
                uri = next;
            }
        }
        throw new HttpRequestException("下载重定向次数过多。");
    }

    internal async Task<UpdateDownload> DownloadAsync(string root, IProgress<int> progress, CancellationToken token,
        HttpClient? http = null)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromMinutes(20));
        using var response = await OpenAsync(http ?? Client, timeout.Token).ConfigureAwait(false);
        if (response.Content.Headers.ContentLength is long length && length != Bytes)
            throw new InvalidDataException("安装包大小与发布信息不符。");
        await using var input = await response.Content.ReadAsStreamAsync(timeout.Token).ConfigureAwait(false);
        var download = new UpdateDownload(root, Guid.NewGuid(), this);
        try
        {
            await using var file = new FileStream(download.Path, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                81920, FileOptions.Asynchronous | FileOptions.SequentialScan);
            using var hash = IncrementalHash.CreateHash(HashAlgorithmName.SHA256);
            var buffer = new byte[81920];
            long total = 0;
            int last = -1, count;
            while ((count = await input.ReadAsync(buffer, timeout.Token).ConfigureAwait(false)) != 0)
            {
                total += count;
                if (total > Bytes) throw new InvalidDataException("安装包超过发布大小。");
                hash.AppendData(buffer, 0, count);
                await file.WriteAsync(buffer.AsMemory(0, count), timeout.Token).ConfigureAwait(false);
                var percent = (int)(total * 100 / Bytes);
                if (percent != last) progress.Report(last = percent);
            }
            if (total != Bytes || !Convert.ToHexString(hash.GetHashAndReset()).Equals(Sha256, StringComparison.OrdinalIgnoreCase))
                throw new InvalidDataException("安装包不完整或 SHA-256 校验失败。");
            return download;
        }
        catch
        {
            download.Dispose();
            throw;
        }
    }
}

internal sealed record UpdateDownload(string Root, Guid Id, ReleasePackage Package) : IDisposable
{
    public string Path => System.IO.Path.Combine(Root, $".MaaSVWB-{Id:N}.zip");
    public void Dispose()
    {
        try { File.Delete(Path); }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException) { }
    }
}
