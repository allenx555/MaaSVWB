using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace MaaSVWB.Desktop.Services;

internal static class UpdateRuntimeCheck
{
    private static readonly TimeSpan DesktopTimeout = TimeSpan.FromSeconds(30);
    private static readonly TimeSpan NativeTimeout = TimeSpan.FromMinutes(2);
    internal static TimeSpan TotalTimeout => DesktopTimeout + NativeTimeout + NativeTimeout;

    // Match tools/smoke_release.py. A successful desktop lookup alone says
    // nothing about either executable's imports, resources or native libraries.
    internal static async Task VerifyAsync(string stage, Func<ProcessStartInfo, TimeSpan, Task<string>>? run = null)
    {
        run ??= RunAsync;
        await Verify(UpdateInstallation.Desktop);
        await Verify(UpdateInstallation.Runner, "runner", "resource_registration");
        await Verify(UpdateInstallation.Agent, "agent", "agent_library_load");

        async Task Verify(string file, string? role = null, string? native = null)
        {
            // Only the helper may communicate with the old desktop over stdio.
            var start = new ProcessStartInfo(Path.Combine(stage, file))
            {
                WorkingDirectory = stage, UseShellExecute = false, CreateNoWindow = true,
                RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
                StandardOutputEncoding = Encoding.UTF8,
                ArgumentList = { role == null ? "--check-runtime" : "--self-check" }
            };
            foreach (var key in new[] { "MAASVWB_ROOT", "MAAFW_BINARY_PATH", "PYTHONPATH", "PYTHONHOME" })
                start.Environment.Remove(key);
            start.Environment["PYTHONUTF8"] = "1";
            start.Environment["PYTHONIOENCODING"] = "utf-8";
            try
            {
                var output = await run(start, role == null ? DesktopTimeout : NativeTimeout);
                if (role != null && !Passed(output, stage, role, native!))
                    throw new InvalidDataException("未收到暂存目录的完整自检结果。");
            }
            catch (TimeoutException error)
            {
                throw new TimeoutException($"新版 {Path.GetFileName(file)} 自检超时，已保留当前版本。", error);
            }
            catch (Exception error) when (error is IOException or InvalidDataException or JsonException
                or System.ComponentModel.Win32Exception or UnauthorizedAccessException)
            {
                throw new InvalidDataException($"新版 {Path.GetFileName(file)} 自检失败，已保留当前版本。", error);
            }
        }
    }

    internal static async Task<string> RunAsync(ProcessStartInfo start, TimeSpan timeout)
    {
        using var child = Process.Start(start) ?? throw new IOException("无法启动自检进程。");
        child.StandardInput.Close();
        var output = child.StandardOutput.ReadToEndAsync();
        var errors = child.StandardError.BaseStream.CopyToAsync(Stream.Null);
        try
        {
            await Task.WhenAll(child.WaitForExitAsync(), output, errors).WaitAsync(timeout);
        }
        catch (TimeoutException)
        {
            try
            {
                if (!child.HasExited) child.Kill(entireProcessTree: true);
                child.WaitForExit(5000);
            }
            catch (InvalidOperationException) { } // Exited during cancellation.
            throw;
        }
        if (child.ExitCode != 0) throw new InvalidDataException($"自检进程退出码 {child.ExitCode}。");
        return await output;
    }

    private sealed record Report(string? Event, string? State, string? Role, string? NativeCheck, string? ProjectRoot);
    private static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };

    private static bool Passed(string output, string stage, string role, string native)
    {
        const string prefix = "@maasvwb-event ";
        var seen = false;
        using var reader = new StringReader(output);
        while (reader.ReadLine() is { } line)
        {
            if (!line.StartsWith(prefix, StringComparison.Ordinal)) continue;
            var report = JsonSerializer.Deserialize<Report>(line.AsSpan(prefix.Length), Json);
            if (report?.Event != "self_check") continue;
            if (seen || report.State != "succeeded" || report.Role != role || report.NativeCheck != native ||
                report.ProjectRoot is not { } root || !Path.IsPathFullyQualified(root) ||
                !Path.TrimEndingDirectorySeparator(Path.GetFullPath(root)).Equals(
                    Path.TrimEndingDirectorySeparator(Path.GetFullPath(stage)), StringComparison.OrdinalIgnoreCase))
                return false;
            seen = true;
        }
        return seen;
    }
}
