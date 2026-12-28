using System.Text.RegularExpressions;

namespace MaaSVWB.Desktop.Services;

public sealed record CleanupResult(int Count, long Bytes, int Skipped)
{
    public string Summary => $"{Count} 个文件，共 {Bytes / 1048576d:0.##} MB"
        + (Skipped > 0 ? $"，跳过 {Skipped} 个占用或无权访问的文件" : "");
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

    private static bool Safe(DirectoryInfo? directory)
    {
        for (var current = directory; current is not null; current = current.Parent)
            if (!current.Exists || current.Attributes.HasFlag(FileAttributes.ReparsePoint)) return false;
        return directory is not null;
    }

    // Never enumerate the user data directory, follow links or remove directories.
    // The live maafw.log, smoke.png, arbitrary files and account journals are never candidates.
    public static CleanupResult Inspect(string root, int days, bool delete, CancellationToken token)
    {
        if (days is < 1 or > 365) throw new ArgumentOutOfRangeException(nameof(days));
        if (!Path.IsPathFullyQualified(root) || root.StartsWith(@"\\", StringComparison.Ordinal))
            throw new IOException("清理仅适用于本机项目目录。");
        var debug = Path.Combine(Path.GetFullPath(root), "debug");
        var windows = Path.Combine(debug, "windows");
        var cutoff = DateTime.UtcNow.AddDays(-days);
        int count = 0, skipped = 0;
        long bytes = 0;
        foreach (var framework in new[] { debug, Path.Combine(windows, "debug") })
        {
            Visit(framework, RotatedLog());
            Visit(Path.Combine(framework, "on_error"), ErrorImage(), [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10]);
            Visit(Path.Combine(framework, "vision"), Drawing(), [0xff, 0xd8, 0xff]);
        }
        Visit(windows, StartupLog());
        return new(count, bytes, skipped);

        void Visit(string path, Regex allowed, byte[]? expectedHeader = null)
        {
            var directory = new DirectoryInfo(path);
            if (!Safe(directory)) return;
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
                        || !Safe(file.Directory)) continue;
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
