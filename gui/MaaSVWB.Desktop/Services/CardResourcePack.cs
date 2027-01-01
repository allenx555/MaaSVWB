using System.Buffers.Binary;
using System.Globalization;
using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;
using SkiaSharp;
using IOPath = System.IO.Path;

namespace MaaSVWB.Desktop.Services;

/// <summary>A validated index and its thumbnails. ZIP entries are never extracted to the file system.</summary>
public sealed class CardResourcePack
{
    public const int MaxBytes = 32 * 1024 * 1024;
    private const int MaxImages = 10_000;
    private const string Prefix = "card-resources-";
    private readonly Dictionary<string, byte[]> _art = new(StringComparer.Ordinal);

    public long Version { get; }
    public string Snapshot { get; }
    public string ArtVersion { get; }
    public int ImageCount { get; }
    public int CoveredImageCount { get; }
    public byte[] Index { get; }
    public string Path { get; private set; } = "";
    public string Sha256 { get; }
    public byte[]? FindArt(string imageId) => _art.GetValueOrDefault(imageId);

    private CardResourcePack(byte[] content, byte[] baseline, string? expectedHash, long? expectedVersion)
    {
        CheckSize(content.Length);
        Sha256 = Convert.ToHexStringLower(SHA256.HashData(content));
        if (expectedHash is not null && !Sha256.Equals(expectedHash, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException(Tr("cardResourcePack.cardPackShaVerificationFailed"));

        try
        {
            using var zip = new ZipArchive(new MemoryStream(content, writable: false), ZipArchiveMode.Read);
            if (zip.Entries.Count is < 3 or > MaxImages + 3 || zip.Entries.Sum(e => e.Length) > 48 * 1024 * 1024)
                throw new InvalidDataException(Tr("cardResourcePack.unexpectedFileCountExtractedSizeCard"));
            var entries = zip.Entries.ToDictionary(e => e.FullName, StringComparer.Ordinal);
            if (!entries.Remove("resource.json", out var manifest) || !entries.Remove("index.json", out var index))
                throw new InvalidDataException(Tr("cardResourcePack.cardPackManifestIndexMissing"));
            entries.Remove("art-map.json", out var map);
            ImageCount = entries.Count;

            var options = new JsonDocumentOptions { AllowDuplicateProperties = false };
            using var metadata = JsonDocument.Parse(ReadEntry(manifest, 16 * 1024), options);
            var root = metadata.RootElement;
            Version = root.GetProperty("version").GetInt64();
            Snapshot = root.GetProperty("snapshot").GetString() ?? "";
            ArtVersion = root.GetProperty("art_version").GetString() ?? "";
            if (root.EnumerateObject().Count() != 5 || root.GetProperty("schema_version").GetInt32() != 1 || Version <= 0
                || (expectedVersion.HasValue && Version != expectedVersion)
                || ImageCount is < 1 or > MaxImages || root.GetProperty("image_count").GetInt32() != ImageCount
                || !ValidLabel(Snapshot) || !ValidLabel(ArtVersion))
                throw new InvalidDataException(Tr("cardResourcePack.invalidCardPackVersionSnapshotImage"));

            Index = ReadEntry(index, 4 * 1024 * 1024);
            if (TrackerLibrary.ValidateIndex(Index, baseline) != Snapshot)
                throw new InvalidDataException(Tr("cardResourcePack.cardIndexResourcePackSnapshotsDiffer"));
            using var catalog = JsonDocument.Parse(Index, options);
            var ids = catalog.RootElement.GetProperty("cards").EnumerateArray()
                .Select(card => card.GetProperty("image_id").GetString()!).ToHashSet(StringComparer.Ordinal);
            var aliases = new Dictionary<string, string>(StringComparer.Ordinal);
            if (map != null)
            {
                using var refs = JsonDocument.Parse(ReadEntry(map, 512 * 1024), options);
                foreach (var pair in refs.RootElement.EnumerateObject())
                {
                    var target = pair.Value.GetString();
                    if (!ids.Contains(pair.Name) || target is not { Length: > 0 and <= 16 }
                        || !target.All(char.IsAsciiDigit) || !entries.ContainsKey($"art/{target}.webp")
                        || entries.ContainsKey($"art/{pair.Name}.webp"))
                        throw new InvalidDataException(Tr("cardResourcePack.invalidSharedCardArtMapping"));
                    aliases.Add(pair.Name, target);
                }
                if (aliases.Count == 0) throw new InvalidDataException(Tr("cardResourcePack.emptySharedCardArtMapping"));
            }
            var targets = aliases.Values.ToHashSet(StringComparer.Ordinal);
            using var pixels = new SKBitmap(120, 65);
            foreach (var (name, entry) in entries)
            {
                if (name.Length is < 10 or > 25 || !name.StartsWith("art/", StringComparison.Ordinal)
                    || !name.EndsWith(".webp", StringComparison.Ordinal))
                    throw new InvalidDataException(Tr("cardResourcePack.cardPackContainsUnsupportedFile"));
                var id = name[4..^5];
                if (!id.All(char.IsAsciiDigit) || !(ids.Contains(id) || targets.Contains(id)))
                    throw new InvalidDataException(Tr("cardResourcePack.invalidCardImageNameMissingImage"));
                var image = ReadEntry(entry, 64 * 1024);
                ValidateWebP(image, pixels);
                _art.Add(id, image);
            }
            foreach (var (source, target) in aliases) _art.Add(source, _art[target]);
            CoveredImageCount = ids.Count(_art.ContainsKey);
        }
        catch (Exception ex) when (ex is JsonException or KeyNotFoundException or ArgumentException
            or InvalidOperationException or OverflowException or FormatException or IOException or NotSupportedException)
        {
            throw new InvalidDataException(Tr("cardResourcePack.cardPackDamagedMalformedContainsDuplicate"), ex);
        }
    }

    private static bool ValidLabel(string value) =>
        value.Length <= 128 && !string.IsNullOrWhiteSpace(value) && !value.Any(char.IsControl);

    private static void CheckSize(long length)
    {
        if (length is <= 0 or > MaxBytes) throw new InvalidDataException(Tr("cardResourcePack.cardPackEmptyExceedsMib"));
    }

    // ZipArchive does not verify entry checksums on read. Python's zipfile does,
    // so check local imports here before choosing an index the runner may reject.
    private static readonly uint[] CrcTable = Enumerable.Range(0, 256).Select(value =>
    {
        var crc = (uint)value;
        for (var bit = 0; bit < 8; bit++)
            crc = (crc >> 1) ^ ((crc & 1) == 0 ? 0 : 0xedb88320u);
        return crc;
    }).ToArray();

    private static byte[] ReadEntry(ZipArchiveEntry entry, int limit)
    {
        if (entry.Length <= 0 || entry.Length > limit)
            throw new InvalidDataException(Tr("cardResourcePack.cardPackContainsEmptyOversizedFile"));
        using var stream = entry.Open();
        var data = new byte[entry.Length];
        stream.ReadExactly(data);
        if (stream.ReadByte() != -1) throw new InvalidDataException(Tr("cardResourcePack.cardPackFileLengthMismatch"));
        var crc = uint.MaxValue;
        foreach (var b in data) crc = (crc >> 8) ^ CrcTable[(crc ^ b) & 255];
        if (~crc != entry.Crc32) throw new InvalidDataException(Tr("cardResourcePack.cardPackFileVerificationFailed"));
        return data;
    }

    private static void ValidateWebP(byte[] image, SKBitmap pixels)
    {
        if (image.Length < 12 || !image.AsSpan(0, 4).SequenceEqual("RIFF"u8)
            || BinaryPrimitives.ReadUInt32LittleEndian(image.AsSpan(4)) != image.Length - 8
            || !image.AsSpan(8, 4).SequenceEqual("WEBP"u8))
            throw new InvalidDataException(Tr("cardResourcePack.cardArtRequiresCompleteWebpFiles"));
        using var data = SKData.CreateCopy(image);
        using var codec = SKCodec.Create(data);
        if (codec is null || codec.EncodedFormat != SKEncodedImageFormat.Webp || codec.FrameCount > 1
            || codec.Info.Width != pixels.Width || codec.Info.Height != pixels.Height
            || codec.GetPixels(pixels.Info, pixels.GetPixels()) != SKCodecResult.Success)
            throw new InvalidDataException(Tr("cardResourcePack.invalidCardArtUseStaticWebp"));
    }

    public static CardResourcePack Read(string path, byte[] baseline) => Read(path, baseline, null, null);

    private static CardResourcePack Read(string path, byte[] baseline, string? hash, long? version)
    {
        using var stream = File.OpenRead(path);
        CheckSize(stream.Length);
        var bytes = new byte[stream.Length];
        stream.ReadExactly(bytes);
        return new CardResourcePack(bytes, baseline, hash, version) { Path = stream.Name };
    }

    public static CardResourcePack Install(byte[] content, string cacheDir, byte[] baseline, long currentVersion,
        string? expectedHash = null, long? expectedVersion = null, CardResourceRelease? release = null)
    {
        var pack = new CardResourcePack(content, baseline, expectedHash ?? release?.Sha256, expectedVersion ?? release?.Version);
        if (release is not null && (release.SchemaVersion != 1 || release.Version != pack.Version
            || release.Bytes != content.Length || release.Sha256 != pack.Sha256
            || release.Snapshot != pack.Snapshot || release.ArtVersion != pack.ArtVersion
            || release.ImageCount != pack.ImageCount))
            throw new InvalidDataException(Tr("cardResourcePack.cardPackDoesNotMatchRelease"));
        if (pack.Version <= currentVersion) throw new InvalidDataException(Tr("cardResourcePack.cardPackMustBeNewerThan"));
        var directory = Directory.CreateDirectory(cacheDir).FullName;
        var name = FormattableString.Invariant($"{Prefix}{pack.Version}-{pack.Sha256}.zip");
        pack.Path = IOPath.Combine(directory, name);
        var temp = IOPath.Combine(directory, IOPath.GetRandomFileName() + ".tmp");
        try
        {
            File.WriteAllBytes(temp, content);
            // Only an identical version AND digest share a name. Reinstalling can repair
            // a corrupt cache entry without replacing any previous release's ZIP.
            File.Move(temp, pack.Path, overwrite: true);
        }
        finally { File.Delete(temp); }
        return pack;
    }

    public static CardResourcePack? Latest(string cacheDir, string bundledPath, byte[] baseline)
    {
        CardResourcePack? TryRead(string path, string? hash = null, long? version = null)
        {
            try { return Read(path, baseline, hash, version); }
            catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or InvalidDataException
                                           or ArgumentException or NotSupportedException) { return null; }
        }

        var bundled = TryRead(bundledPath);
        try
        {
            var candidates = new List<(long Version, string Hash, string File)>();
            foreach (var file in Directory.EnumerateFiles(cacheDir, Prefix + "*.zip"))
            {
                var parts = IOPath.GetFileNameWithoutExtension(file)[Prefix.Length..].Split('-');
                if (parts.Length == 2 && parts[1].Length == 64 && parts[1].All(char.IsAsciiHexDigit)
                    && long.TryParse(parts[0], NumberStyles.None, CultureInfo.InvariantCulture, out var version)
                    && version > (bundled?.Version ?? 0))
                    candidates.Add((version, parts[1], file));
            }
            foreach (var candidate in candidates.OrderByDescending(c => c.Version))
                if (TryRead(candidate.File, candidate.Hash, candidate.Version) is { } pack) return pack;
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or ArgumentException
                                       or NotSupportedException) { /* An unavailable cache never disables the built-in pack. */ }
        return bundled;
    }
}
