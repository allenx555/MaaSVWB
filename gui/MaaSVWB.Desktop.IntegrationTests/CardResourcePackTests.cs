using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;
using MaaSVWB.Desktop.Services;
using SkiaSharp;

internal static partial class Program
{
    private static Task CardResourcePackTests()
    {
        using var fixture = new Fixture("normal");
        var cache = Path.Combine(fixture.Root, "卡图缓存");
        var bundled = Path.Combine(fixture.Root, "bundled.zip");
        var baseline = File.ReadAllBytes(Path.Combine(_source, "assets", "cards", "index.json"));
        using var catalog = JsonDocument.Parse(baseline);
        var snapshot = catalog.RootElement.GetProperty("snapshot").GetString()!;
        var id = catalog.RootElement.GetProperty("cards")[0].GetProperty("image_id").GetString()!;
        var filename = $"art/{id}.webp";

        static byte[] Thumbnail(int width = 120, SKEncodedImageFormat format = SKEncodedImageFormat.Webp)
        {
            using var bitmap = new SKBitmap(width, 65);
            bitmap.Erase(SKColors.Green);
            using var data = bitmap.Encode(format, 80);
            return data.ToArray();
        }

        var art = Thumbnail();
        byte[] Make(long version, string? name = null, byte[]? image = null, string? extra = null,
            int count = 1, byte[]? index = null, string? label = null, Dictionary<string, string>? map = null)
        {
            using var output = new MemoryStream();
            using (var zip = new ZipArchive(output, ZipArchiveMode.Create, leaveOpen: true))
            {
                void Add(string key, byte[] data)
                {
                    using var entry = zip.CreateEntry(key, CompressionLevel.Fastest).Open();
                    entry.Write(data);
                }
                Add("resource.json", JsonSerializer.SerializeToUtf8Bytes(new
                {
                    schema_version = 1, version, snapshot = label ?? snapshot, art_version = "11.9.0", image_count = count,
                }));
                Add("index.json", index ?? baseline);
                if (map != null) Add("art-map.json", JsonSerializer.SerializeToUtf8Bytes(map));
                Add(name ?? filename, image ?? art);
                if (extra is not null) Add(extra, art);
            }
            return output.ToArray();
        }

        CardResourcePack? Latest() => CardResourcePack.Latest(cache, bundled, baseline);
        Check(Latest() is null, "A missing cache should work without a bundled pack");
        File.WriteAllBytes(bundled, Make(1));
        Check(Latest()?.Version == 1, "Did not load the bundled resource pack");
        var bytes = Make(2);
        var hash = Convert.ToHexString(SHA256.HashData(bytes));
        var pack = CardResourcePack.Install(bytes, cache, baseline, 1, hash, 2);
        Check(pack is { Version: 2, ImageCount: 1, ArtVersion: "11.9.0" } && pack.Snapshot == snapshot
            && pack.Index.SequenceEqual(baseline) && pack.Sha256 == hash.ToLowerInvariant()
            && Path.IsPathFullyQualified(pack.Path) && File.ReadAllBytes(pack.Path).SequenceEqual(bytes)
            && pack.FindArt(id)!.SequenceEqual(art) && pack.FindArt("no-such-id") is null
            && Latest()?.Path == pack.Path, "Lost resource metadata or thumbnails on install");

        void Reject(byte[] invalid, string reason, string? expectedHash = null, long? expectedVersion = null,
            CardResourceRelease? release = null)
        {
            try
            {
                CardResourcePack.Install(invalid, cache, baseline, 2, expectedHash, expectedVersion, release);
                throw new Exception("Accepted invalid card pack: " + reason);
            }
            catch (InvalidDataException) { }
        }
        Reject(bytes, "same version");
        Reject(Make(1), "older version");
        Reject(Make(3), "wrong SHA-256", expectedHash: hash);
        Reject(Make(3), "wrong version", expectedVersion: 4);
        Reject(Make(3, label: "mismatch"), "incorrect snapshot");
        Reject(Make(3, count: 2), "incorrect image count");
        Reject(Make(3, map: new() { [id] = id }), "overwrite direct art");
        Reject(Make(3, map: new() { ["unknown"] = id }), "unindexed alias");
        var other = catalog.RootElement.GetProperty("cards").EnumerateArray()
            .Select(card => card.GetProperty("image_id").GetString()!).First(value => value != id);
        Reject(Make(3, map: new() { [other] = "9999999999999999" }), "dangling alias");
        var shared = Path.Combine(fixture.Root, "shared.zip");
        File.WriteAllBytes(shared, Make(3, name: "art/9999999999999999.webp",
            map: new() { [id] = "9999999999999999", [other] = "9999999999999999" }));
        var sharedPack = CardResourcePack.Read(shared, baseline);
        Check(sharedPack.ImageCount == 1 && sharedPack.CoveredImageCount == 2
            && ReferenceEquals(sharedPack.FindArt(id), sharedPack.FindArt(other)), "Shared art was lost or duplicated");
        Reject(Make(3, index: "{}"u8.ToArray()), "invalid index");
        Reject(Make(3, index: new byte[4 * 1024 * 1024 + 1]), "oversize index");
        Reject(Make(3, extra: filename, count: 2), "duplicate art");
        Reject(Make(3, extra: "index.json"), "duplicate index");
        Reject(Make(3, extra: "../escape.webp", count: 2), "path traversal");
        Reject(Make(3, name: "art/0.webp"), "orphaned thumbnail");
        Reject(Make(3, image: new byte[64 * 1024 + 1]), "oversize image");
        Reject(Make(3, image: Thumbnail(121)), "wrong WebP dimensions");
        Reject(Make(3, image: Thumbnail(format: SKEncodedImageFormat.Png)), "PNG disguised as WebP");
        Reject(Make(3, image: art[..^1]), "truncated WebP");
        Reject(Make(3)[..^15], "truncated ZIP");
        var damaged = Make(3);
        damaged[damaged.AsSpan().IndexOf("PK\u0001\u0002"u8) + 16] ^= 1;
        Reject(damaged, "invalid ZIP checksum despite a readable file");
        Check(Directory.GetFiles(cache).Single() == pack.Path && Latest()?.Version == 2,
            "A rejected install replaced the cache or left a temporary file");

        var update = Make(10);
        var release = new CardResourceRelease(1, 10, snapshot, "11.9.0", 1, update.Length,
            Convert.ToHexStringLower(SHA256.HashData(update)), "https://example.invalid/cards.zip");
        Reject(update, "feed snapshot mismatch", release: release with { Snapshot = "other" });
        Reject(update, "feed image count mismatch", release: release with { ImageCount = 2 });
        Reject(update, "feed art version mismatch", release: release with { ArtVersion = "other" });
        Check(Latest()?.Version == 2, "A feed mismatch was detected after committing the update");
        var newest = CardResourcePack.Install(update, cache, baseline, 2, release: release);
        Check(Latest()?.Version == 10 && CardResourcePack.Read(pack.Path, baseline).Version == 2,
            "A newer package hid a previous process's ZIP or used lexical ordering");
        File.Copy(newest.Path, newest.Path + ".tmp");
        File.WriteAllBytes(newest.Path, Make(11));
        Check(Latest()?.Path == pack.Path, "Loaded a partial download or a cache entry whose digest changed");
        File.WriteAllBytes(bundled, Make(3));
        Check(Latest()?.Version == 3, "A stale cache took precedence over the bundled version");
        File.WriteAllBytes(bundled, [1]);
        Check(Latest()?.Version == 2, "Damaged built-in pack prevented loading a working cache");
        return Task.CompletedTask;
    }
}
