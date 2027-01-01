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
    public string WriteZip(Stream output)
    {
        using var archive = new ZipArchive(output, ZipArchiveMode.Create, leaveOpen: true, Encoding.UTF8);
        void WriteText(string name, string body)
        {
            using var writer = new StreamWriter(archive.CreateEntry(name).Open(), new UTF8Encoding(false));
            writer.Write(body);
        }
        WriteText("log.txt", Text);
        int count = 0, drawings = 0, skipped = 0;
        foreach (var file in FindImages())
        {
            FileStream input;
            try
            {
                if (file.LastWriteTimeUtc < Started.UtcDateTime || file.LastWriteTimeUtc > Finished.UtcDateTime) continue;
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
                if (!ImageHeader(input)) { skipped++; continue; }
                var name = Path.GetRelativePath(ProjectRoot!, file.FullName).Replace('\\', '/');
                using var destination = archive.CreateEntry(name, CompressionLevel.NoCompression).Open();
                input.CopyTo(destination);
                count++;
                if (name.Contains("/vision/", StringComparison.Ordinal)) drawings++;
            }
        }
        var summary = Tr("diagnosticExport.exportedLogScreenshots", count);
        if (drawings == 0)
            summary += Tr("diagnosticExport.noDebugImagesFoundPeriodEnable");
        if (skipped > 0) summary += Tr("diagnosticExport.skippedInvalidUnreadableImages");
        WriteText(Tr("diagnostics.readmeFile"), $"{Platform.Title()}\n" +
            $"{Started.ToLocalTime():yyyy-MM-dd HH:mm:ss zzz} – {Finished.ToLocalTime():yyyy-MM-dd HH:mm:ss zzz}\n" +
            Tr("diagnosticExport.imagesSelectedByModificationTimeMay", summary));
        return summary;
    }

    private IEnumerable<FileInfo> FindImages()
    {
        if (string.IsNullOrWhiteSpace(ProjectRoot) || !Path.IsPathFullyQualified(ProjectRoot)
            || Started == default || Finished <= Started) yield break;
        var (platform, framework) = DiagnosticPaths.For(ProjectRoot, Platform);
        var options = new EnumerationOptions
        {
            RecurseSubdirectories = true, IgnoreInaccessible = true,
            AttributesToSkip = FileAttributes.ReparsePoint | FileAttributes.System | FileAttributes.Hidden
        };
        foreach (var folder in new[] { "on_error", "vision" })
        {
            var directory = new DirectoryInfo(Path.Combine(framework, folder));
            if (!DiagnosticPaths.SafeDirectory(directory)) continue;
            foreach (var file in directory.EnumerateFiles("*", options))
                if (file.Extension.ToLowerInvariant() is ".png" or ".jpg" or ".jpeg") yield return file;
        }
        // The probe file is shared across runs. Only include it if this log announced the save.
        if (ProbeSaved is { } at && DiagnosticPaths.SafeDirectory(new DirectoryInfo(platform)))
        {
            var probe = new FileInfo(Path.Combine(platform, "smoke.png"));
            if (probe.Exists && probe.LastWriteTimeUtc <= at.UtcDateTime) yield return probe;
        }
    }

    private bool Eligible(FileInfo file) =>
        file.Exists && !file.Attributes.HasFlag(FileAttributes.ReparsePoint)
        && file.LastWriteTimeUtc >= Started.UtcDateTime && file.LastWriteTimeUtc <= Finished.UtcDateTime
        && DiagnosticPaths.SafeDirectory(file.Directory);

    private static bool ImageHeader(Stream input)
    {
        Span<byte> header = stackalloc byte[8];
        if (input.ReadAtLeast(header, header.Length, throwOnEndOfStream: false) < header.Length) return false;
        input.Position = 0;
        return header is [0xff, 0xd8, 0xff, ..] or [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10];
    }
}
