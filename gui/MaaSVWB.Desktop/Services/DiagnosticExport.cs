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
        var (images, omitted) = FindImages();
        long remaining = MaxImageBytes;
        int count = 0, drawings = 0, skipped = 0;
        foreach (var file in images)
        {
            if (count == MaxImages || remaining == 0) { omitted++; continue; }
            FileStream input;
            try
            {
                file.Refresh();
                if (!Eligible(file)) continue;
                input = file.OpenRead();
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            {
                skipped++;
                continue;
            }
            using (input)
            {
                var size = input.Length;
                if (size > remaining) { omitted++; continue; }
                if (!ImageHeader(input)) { skipped++; continue; }
                var name = Path.GetRelativePath(ProjectRoot!, file.FullName).Replace('\\', '/');
                using var destination = archive.CreateEntry(name, CompressionLevel.NoCompression).Open();
                input.CopyTo(destination);
                remaining -= size;
                count++;
                if (name.Contains("/vision/", StringComparison.Ordinal)) drawings++;
            }
        }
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

    private (List<FileInfo> Images, int Omitted) FindImages()
    {
        if (string.IsNullOrWhiteSpace(ProjectRoot) || !Path.IsPathFullyQualified(ProjectRoot)
            || Started == default || Finished <= Started) return ([], 0);
        var (platform, framework) = DiagnosticPaths.For(ProjectRoot, Platform);
        var images = new List<FileInfo>();
        var omitted = 0;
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
            if (probe.Exists && InRange(probe) && probe.LastWriteTimeUtc <= at.UtcDateTime) images.Add(probe);
        }
        AddRecent("vision");
        return (images, omitted);

        void AddRecent(string folder)
        {
            var directory = new DirectoryInfo(Path.Combine(framework, folder));
            if (!DiagnosticPaths.SafeDirectory(directory)) return;
            // Keep only the newest candidates per category, even for very long runs.
            var recent = new PriorityQueue<FileInfo, (DateTime Time, string Path)>();
            foreach (var file in directory.EnumerateFiles("*", options))
            {
                if (!InRange(file) || file.Extension.ToLowerInvariant() is not (".png" or ".jpg" or ".jpeg")) continue;
                if (file.Length > MaxImageBytes) { omitted++; continue; }
                recent.Enqueue(file, (file.LastWriteTimeUtc, file.FullName));
                if (recent.Count <= MaxImages) continue;
                recent.Dequeue();
                omitted++;
            }
            images.AddRange(recent.UnorderedItems.OrderByDescending(item => item.Priority).Select(item => item.Element));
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
