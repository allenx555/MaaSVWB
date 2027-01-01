using System.Text.RegularExpressions;

namespace MaaSVWB.Desktop.Services;

public sealed record CleanupResult(int Count, long Bytes, int Skipped)
{
    public string Summary => Tr("diagnosticRetention.filesMb", Count, Bytes / 1048576d)
        + (Skipped > 0 ? Tr("diagnosticRetention.skippedBusyInaccessibleFiles", Skipped) : "");
}

public static partial class DiagnosticRetention
{
    private const string Timestamp = @"[0-9]{4}\.[0-9]{2}\.[0-9]{2}-[0-9]{2}\.[0-9]{2}\.[0-9]{2}\.[0-9]{3}";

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
    public static CleanupResult Inspect(string root, int days, bool delete, CancellationToken token)
    {
        if (days is < 1 or > 365) throw new ArgumentOutOfRangeException(nameof(days));
        if (!Path.IsPathFullyQualified(root) || root.StartsWith(@"\\", StringComparison.Ordinal))
            throw new IOException(Tr("diagnosticRetention.cleanupLimitedLocalProjectFolders"));
        var cutoff = DateTime.UtcNow.AddDays(-days);
        int count = 0, skipped = 0;
        long bytes = 0;
        foreach (var client in Enum.GetValues<RunnerPlatform>())
        {
            var (platform, framework) = DiagnosticPaths.For(Path.GetFullPath(root), client);
            if (client != RunnerPlatform.Android) Visit(platform, StartupLog());
            Visit(framework, RotatedLog());
            Visit(Path.Combine(framework, "on_error"), ErrorImage(), [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]);
            Visit(Path.Combine(framework, "vision"), Drawing(), [0xff, 0xd8, 0xff]);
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
                if (file.LastWriteTimeUtc >= cutoff || !allowed.IsMatch(file.Name)) continue;
                try
                {
                    file.Refresh();
                    if (!file.Exists || file.Attributes.HasFlag(FileAttributes.ReparsePoint)
                        || !DiagnosticPaths.SafeDirectory(file.Directory)) continue;
                    using var handle = File.OpenHandle(file.FullName, FileMode.Open, FileAccess.Read, FileShare.Delete);
                    if (File.GetLastWriteTimeUtc(handle) >= cutoff) continue;
                    if (expectedHeader is not null)
                    {
                        var bytesRead = new byte[expectedHeader.Length];
                        if (RandomAccess.Read(handle, bytesRead, 0) != expectedHeader.Length
                            || !bytesRead.AsSpan().SequenceEqual(expectedHeader)) continue;
                    }
                    var size = RandomAccess.GetLength(handle);
                    if (delete) File.Delete(file.FullName);
                    count++;
                    bytes += size;
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException) { skipped++; }
            }
        }
    }
}
