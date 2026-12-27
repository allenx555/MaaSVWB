using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public static class SettingsStore
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
    };

    public static string SettingsPath => Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
        "MaaSVWB",
        "settings.json");

    private static string ProfilePath(bool windowsProfile) =>
        windowsProfile ? Path.ChangeExtension(SettingsPath, "windows.json") : SettingsPath;

    public static FrontendSettings Load(bool windowsProfile = false)
    {
        var path = ProfilePath(windowsProfile);
        FrontendSettings settings;
        try
        {
            settings = File.Exists(path)
                ? JsonSerializer.Deserialize<FrontendSettings>(File.ReadAllText(path), JsonOptions)
                    ?? new FrontendSettings()
                : new FrontendSettings();
        }
        catch
        {
            settings = new FrontendSettings();
        }

        if (string.IsNullOrWhiteSpace(settings.ProjectRoot))
        {
            settings.ProjectRoot = ProjectLocator.FindProjectRoot();
        }
        if (string.IsNullOrWhiteSpace(settings.PythonPath)
            || (!string.Equals(settings.PythonPath, "python", StringComparison.OrdinalIgnoreCase)
                && !File.Exists(settings.PythonPath)))
        {
            settings.PythonPath = ProjectLocator.FindPython(settings.ProjectRoot);
        }
        if (!windowsProfile && string.IsNullOrWhiteSpace(settings.AdbPath))
        {
            settings.AdbPath = ProjectLocator.FindAdb();
        }
        return settings;
    }

    public static void Save(FrontendSettings settings, bool windowsProfile = false)
    {
        var directory = Path.GetDirectoryName(SettingsPath)!;
        Directory.CreateDirectory(directory);
        File.WriteAllText(ProfilePath(windowsProfile), JsonSerializer.Serialize(settings, JsonOptions));
    }
}
