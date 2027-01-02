using System.IO.Compression;
using System.Text;

namespace MaaSVWB.Desktop.Services;

internal static class DiagnosticPaths
{
    public static (string Platform, string Framework) For(string root, RunnerPlatform client)
    {
        var debug = Path.Combine(root, "debug");
        if (client == RunnerPlatform.Android) return (debug, debug);
        var platform = Path.Combine(debug, client.CliValue());
        return (platform, Path.Combine(platform, "debug"));
    }

    public static bool SafeDirectory(DirectoryInfo? directory)
    {
        for (var current = directory; current is not null; current = current.Parent)
            if (!current.Exists || current.Attributes.HasFlag(FileAttributes.ReparsePoint)) return false;
        return directory is not null;
    }
}

public sealed record DiagnosticExport(string? ProjectRoot, RunnerPlatform Platform, DateTimeOffset Started,
    DateTimeOffset Finished, string Text, DateTimeOffset? ProbeSaved = null)
{
    private const int MaxImages = 50;
    private const int MaxImageMiB = 20;
    private const int MaxImageBytes = MaxImageMiB * 1024 * 1024;
    private static readonly IComparer<(DateTime Time, string Path)> ImageOrder =
        Comparer<(DateTime Time, string Path)>.Create((a, b) =>
            a.Time != b.Time ? a.Time.CompareTo(b.Time) : string.CompareOrdinal(a.Path, b.Path));

    public static string ZipHint => Tr("export.zipTime", MaxImages, MaxImageMiB);

    public string WriteZip(Stream output)
    {
        using var archive = new ZipArchive(output, ZipArchiveMode.Create, leaveOpen: true, Encoding.UTF8);
        void WriteText(string name, string body)
        {
            using var writer = new StreamWriter(archive.CreateEntry(name).Open(), new UTF8Encoding(false));
            writer.Write(body);
        }
        WriteText("log.txt", Text);
        long remaining = MaxImageBytes;
        int count = 0, drawings = 0, skipped = 0, omitted = 0;
        void AddImage(FileInfo file)
        {
            if (count == MaxImages || remaining == 0) { omitted++; return; }
            FileStream input;
            try
            {
                file.Refresh();
                if (!Eligible(file)) return;
                input = file.OpenRead();
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            {
                skipped++;
                return;
            }
            using (input)
            {
                var size = input.Length;
                if (size > remaining) { omitted++; return; }
                if (!ImageHeader(input)) { skipped++; return; }
                var name = Path.GetRelativePath(ProjectRoot!, file.FullName).Replace('\\', '/');
                using var destination = archive.CreateEntry(name, CompressionLevel.NoCompression).Open();
                input.CopyTo(destination);
                remaining -= size;
                count++;
                if (name.Contains("/vision/", StringComparison.Ordinal)) drawings++;
            }
        }
        var unvisited = VisitImages(AddImage, () => count == MaxImages ? 0 : remaining);
        omitted += unvisited;
        var summary = Tr("diagnosticExport.exportedLogScreenshots", count);
        if (omitted > 0)
            summary += " " + Tr("diagnosticExport.omittedImages", omitted);
        else if (drawings == 0)
            summary += " " + Tr("diagnosticExport.noDebugImagesFoundPeriodEnable");
        if (skipped > 0) summary += " " + Tr("diagnosticExport.skippedInvalidUnreadableImages");
        WriteText(Tr("diagnostics.readmeFile"), $"{Platform.Title()}\n" +
            $"{Started.ToLocalTime():yyyy-MM-dd HH:mm:ss zzz} – {Finished.ToLocalTime():yyyy-MM-dd HH:mm:ss zzz}\n" +
            Tr("diagnosticExport.imagesSelectedByModificationTimeMay", summary));
        return summary;
    }

    private int VisitImages(Action<FileInfo> visit, Func<long> remainingBytes)
    {
        if (string.IsNullOrWhiteSpace(ProjectRoot) || !Path.IsPathFullyQualified(ProjectRoot)
            || Started == default || Finished <= Started) return 0;
        var (platform, framework) = DiagnosticPaths.For(ProjectRoot, Platform);
        var unvisited = 0;
        var options = new EnumerationOptions
        {
            RecurseSubdirectories = true, IgnoreInaccessible = true,
            AttributesToSkip = FileAttributes.ReparsePoint | FileAttributes.System | FileAttributes.Hidden
        };
        AddRecent("on_error");
        // The probe file is shared across runs. Only include it if this log announced the save.
        if (ProbeSaved is { } at && DiagnosticPaths.SafeDirectory(new DirectoryInfo(platform)))
        {
            var probe = new FileInfo(Path.Combine(platform, "smoke.png"));
            if (probe.Exists && InRange(probe) && probe.LastWriteTimeUtc <= at.UtcDateTime) visit(probe);
        }
        AddRecent("vision");
        return unvisited;

        void AddRecent(string folder)
        {
            var directory = new DirectoryInfo(Path.Combine(framework, folder));
            // Bound memory even for long runs. If a batch leaves room, continue with older
            // files in this category before considering any lower-priority screenshots.
            (DateTime Time, string Path)? before = null;
            var pending = 0;
            while (DiagnosticPaths.SafeDirectory(directory))
            {
                var budget = remainingBytes();
                var recent = new PriorityQueue<FileInfo, (DateTime Time, string Path)>(ImageOrder);
                var more = false;
                foreach (var file in directory.EnumerateFiles("*", options))
                {
                    if (!InRange(file) || file.Extension.ToLowerInvariant() is not (".png" or ".jpg" or ".jpeg")) continue;
                    var key = (file.LastWriteTimeUtc, file.FullName);
                    if (before is null) pending++;
                    else if (ImageOrder.Compare(key, before.Value) >= 0) continue;
                    if (budget == 0 || file.Length > budget) continue;
                    recent.Enqueue(file, key);
                    if (recent.Count <= MaxImages) continue;
                    recent.Dequeue();
                    more = true;
                }
                foreach (var (file, key) in recent.UnorderedItems.OrderByDescending(item => item.Priority, ImageOrder))
                {
                    before = key;
                    pending--;
                    visit(file);
                }
                if (!more || remainingBytes() == 0) break;
            }
            unvisited += Math.Max(0, pending);
        }
    }

    private bool InRange(FileInfo file) =>
        file.LastWriteTimeUtc >= Started.UtcDateTime && file.LastWriteTimeUtc <= Finished.UtcDateTime;

    private bool Eligible(FileInfo file) =>
        file.Exists && InRange(file) && !file.Attributes.HasFlag(FileAttributes.ReparsePoint)
        && DiagnosticPaths.SafeDirectory(file.Directory);

    private static bool ImageHeader(Stream input)
    {
        Span<byte> header = stackalloc byte[8];
        if (input.ReadAtLeast(header, header.Length, throwOnEndOfStream: false) < header.Length) return false;
        input.Position = 0;
        return header is [0xff, 0xd8, 0xff, ..] or [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10];
    }
}
