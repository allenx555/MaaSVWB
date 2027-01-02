using System.Text.RegularExpressions;

namespace MaaSVWB.Desktop.Services;

public sealed record CleanupResult(int Count, long Bytes, int Skipped)
{
    public string Summary => Tr("diagnosticRetention.filesMb", Count, Bytes / 1048576d)
        + (Skipped > 0 ? Tr("diagnosticRetention.skippedBusyInaccessibleFiles", Skipped) : "");
}

public static partial class DiagnosticRetention
{
    internal const long MaxImageBytes = 1024L * 1024 * 1024;
    // MaaFramework does not always zero-pad milliseconds.
    private const string Timestamp = @"[0-9]{4}\.[0-9]{2}\.[0-9]{2}-[0-9]{2}\.[0-9]{2}\.[0-9]{2}\.[0-9]{1,3}";

    [GeneratedRegex(@"^maafw\.bak(?:\." + Timestamp + @")?\.log\z")]
    private static partial Regex RotatedLog();
    [GeneratedRegex(@"^startup-\d{8}-\d{6}(?:\d{3})?-\d+\.log\z")]
    private static partial Regex StartupLog();
    // MaaFramework v5.12.3 VisionBase::save_draws and PipelineTask::save_on_error.
    [GeneratedRegex("^" + Timestamp + @"_.+\.jpg\z")]
    private static partial Regex Drawing();
    [GeneratedRegex("^" + Timestamp + @"_.+\.png\z")]
    private static partial Regex ErrorImage();

    // Never enumerate the user data directory, follow links or remove directories.
    // The live maafw.log, smoke.png, arbitrary files and task history are never candidates.
    public static CleanupResult Inspect(string root, int days, bool delete, CancellationToken token) =>
        Inspect(root, days, delete, token, MaxImageBytes);

    internal static CleanupResult Inspect(string root, int days, bool delete, CancellationToken token, long imageLimit)
    {
        if (days is < 1 or > 365) throw new ArgumentOutOfRangeException(nameof(days));
        if (imageLimit < 0) throw new ArgumentOutOfRangeException(nameof(imageLimit));
        if (!Path.IsPathFullyQualified(root) || root.StartsWith(@"\\", StringComparison.Ordinal))
            throw new IOException(Tr("diagnosticRetention.cleanupLimitedLocalProjectFolders"));
        token.ThrowIfCancellationRequested();
        var cutoff = DateTime.UtcNow.AddDays(-days);
        var recent = new List<(FileInfo File, byte[] Header)>();
        int count = 0, skipped = 0;
        long bytes = 0, recentBytes = 0;
        foreach (var client in Enum.GetValues<RunnerPlatform>())
        {
            var (platform, framework) = DiagnosticPaths.For(Path.GetFullPath(root), client);
            if (client != RunnerPlatform.Android) Visit(platform, StartupLog());
            Visit(framework, RotatedLog());
            Visit(Path.Combine(framework, "on_error"), ErrorImage(), [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]);
            Visit(Path.Combine(framework, "vision"), Drawing(), [0xff, 0xd8, 0xff]);
        }
        // All clients share one budget. Avoid opening recent images on every tick
        // when even the unverified filenames fit. Only valid images consume space.
        if (recentBytes > imageLimit)
        {
            recent.Sort((a, b) =>
            {
                var order = a.File.LastWriteTimeUtc.CompareTo(b.File.LastWriteTimeUtc);
                return order != 0 ? order : StringComparer.Ordinal.Compare(a.File.FullName, b.File.FullName);
            });
            var index = recent.Count - 1;
            for (; index >= 0; index--)
            {
                var (file, header) = recent[index];
                imageLimit -= InspectFile(file, header, remove: false);
                if (imageLimit < 0) break;
            }
            // Recheck at deletion time and start with the oldest, even on cancellation.
            for (var i = 0; i <= index; i++)
                InspectFile(recent[i].File, recent[i].Header, remove: true);
        }
        return new(count, bytes, skipped);

        void Visit(string path, Regex allowed, byte[]? expectedHeader = null)
        {
            var directory = new DirectoryInfo(path);
            if (!DiagnosticPaths.SafeDirectory(directory)) return;
            var options = new EnumerationOptions
            {
                AttributesToSkip = FileAttributes.ReparsePoint | FileAttributes.System | FileAttributes.Hidden,
            };
            foreach (var file in directory.EnumerateFiles("*", options))
            {
                token.ThrowIfCancellationRequested();
                if (!allowed.IsMatch(file.Name)) continue;
                if (file.LastWriteTimeUtc < cutoff)
                    InspectFile(file, expectedHeader, remove: true);
                else if (expectedHeader is not null)
                {
                    recentBytes += file.Length;
                    recent.Add((file, expectedHeader));
                }
            }
        }

        long InspectFile(FileInfo file, byte[]? expectedHeader, bool remove)
        {
            token.ThrowIfCancellationRequested();
            try
            {
                var modified = file.LastWriteTimeUtc;
                var size = file.Length;
                file.Refresh();
                if (!file.Exists || (file.Attributes & (FileAttributes.ReparsePoint | FileAttributes.System | FileAttributes.Hidden)) != 0
                    || !DiagnosticPaths.SafeDirectory(file.Directory)) return 0;
                using var handle = File.OpenHandle(file.FullName, FileMode.Open, FileAccess.Read, FileShare.Delete);
                if (File.GetLastWriteTimeUtc(handle) != modified || RandomAccess.GetLength(handle) != size) return 0;
                if (expectedHeader is not null)
                {
                    Span<byte> header = stackalloc byte[expectedHeader.Length];
                    if (RandomAccess.Read(handle, header, 0) != header.Length || !header.SequenceEqual(expectedHeader))
                        return 0;
                }
                if (remove)
                {
                    token.ThrowIfCancellationRequested();
                    if (delete) File.Delete(file.FullName);
                    count++;
                    bytes += size;
                }
                return size;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException)
            {
                skipped++;
                return 0;
            }
        }
    }
}
