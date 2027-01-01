using System.Diagnostics;

namespace MaaSVWB.Desktop.Services;

public static class AdbService
{
    public static string? SelectDevice(IReadOnlyList<string> devices, string preferred) =>
        string.IsNullOrWhiteSpace(preferred)
            ? devices.Count == 1 ? devices[0] : null
            : devices.FirstOrDefault(device => device == preferred);

    public static async Task<IReadOnlyList<string>> FindDevicesAsync(
        string adbPath,
        CancellationToken cancellationToken = default)
    {
        if (string.IsNullOrWhiteSpace(adbPath))
        {
            throw new InvalidOperationException(Tr("adbService.enterPathAdbExeFirst"));
        }

        var startInfo = new ProcessStartInfo
        {
            FileName = adbPath,
            UseShellExecute = false,
            RedirectStandardOutput = true,
            RedirectStandardError = true,
            CreateNoWindow = true,
        };
        startInfo.ArgumentList.Add("devices");
        startInfo.ArgumentList.Add("-l");

        using var process = Process.Start(startInfo)
            ?? throw new InvalidOperationException(Tr("adbService.couldNotStartAdb"));
        var outputTask = process.StandardOutput.ReadToEndAsync(cancellationToken);
        var errorTask = process.StandardError.ReadToEndAsync(cancellationToken);
        try { await process.WaitForExitAsync(cancellationToken); }
        catch (OperationCanceledException)
        {
            // Stop only this client, never a shared ADB server or emulator process.
            try { if (!process.HasExited) process.Kill(); }
            catch (InvalidOperationException) { }
            throw;
        }
        var output = await outputTask;
        var error = await errorTask;

        if (process.ExitCode != 0)
        {
            throw new InvalidOperationException(
                string.IsNullOrWhiteSpace(error) ? Tr("adbService.adbDeviceDiscoveryFailed") : error.Trim());
        }

        return output
            .Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries)
            .Select(line => line.Trim())
            .Where(line => !line.StartsWith("List of devices", StringComparison.OrdinalIgnoreCase))
            .Select(line => line.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries))
            .Where(parts => parts.Length >= 2 && parts[1] == "device")
            .Select(parts => parts[0])
            .Distinct(StringComparer.Ordinal)
            .ToArray();
    }
}
