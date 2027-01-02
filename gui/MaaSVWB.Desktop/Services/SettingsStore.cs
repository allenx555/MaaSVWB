using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public static class SettingsStore
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
    };

    // The integration host redirects all desktop stores to a temporary profile before creating a view model.
    public static string SettingsPath { get; internal set; } = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData),
        "MaaSVWB",
        "settings.json");

    private static string ProfilePath(bool windowsProfile) =>
        windowsProfile ? Path.ChangeExtension(SettingsPath, "windows.json") : SettingsPath;

    // Shared by the regular desktop, the HD admin window and unattended notifications.
    private static string LanguagePath => Path.Combine(Path.GetDirectoryName(SettingsPath)!, "languages.json");

    public static Languages LoadLanguages()
    {
        try
        {
            return File.Exists(LanguagePath)
                ? JsonSerializer.Deserialize<Languages>(File.ReadAllText(LanguagePath), JsonOptions) ?? new()
                : new();
        }
        catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException)
        {
            return new();
        }
    }

    public static void SaveLanguages(Languages languages) =>
        Write(LanguagePath, JsonSerializer.Serialize(languages, JsonOptions));

    // Startup and settings writes must not resolve (or replace) a custom Runner.
    internal static FrontendSettings ReadStored(bool windowsProfile = false)
    {
        var path = ProfilePath(windowsProfile);
        FrontendSettings? settings;
        try
        {
            // File.Exists also returns false on access errors. Only a missing profile
            // should opt in to the first-run cleanup defaults.
            settings = JsonSerializer.Deserialize<FrontendSettings>(File.ReadAllText(path), JsonOptions);
        }
        catch (Exception e) when (e is FileNotFoundException or DirectoryNotFoundException)
        {
            return new();
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException)
        {
            settings = null;
        }
        if (settings?.Maintenance is null)
        {
            settings ??= new();
            settings.Maintenance = new(autoClean: false) { LoadFailed = true };
        }
        settings.Preferences ??= new();
        return settings;
    }

    public static FrontendSettings Load(bool windowsProfile = false, bool elevated = false)
    {
        var settings = ReadStored(windowsProfile);
        (settings.ProjectRoot, settings.PythonPath) = elevated
            ? WindowsHdAdmin.LocalRuntime()
            : ProjectLocator.ResolveRuntime(settings.ProjectRoot, settings.PythonPath);
        return settings;
    }

    public static void Save(FrontendSettings settings, bool windowsProfile = false)
    {
        Write(ProfilePath(windowsProfile), JsonSerializer.Serialize(settings, JsonOptions));
    }

    // Saving geometry must not persist paths resolved for this run. In particular, blank
    // paths are how portable installs follow upgrades to a different folder.
    public static void SaveLayout(WindowLayout? layout, bool windowsProfile)
    {
        var path = ProfilePath(windowsProfile);
        var json = File.Exists(path) ? File.ReadAllText(path) : "{}";
        var updated = WithLayout(json, layout);
        if (updated != json) Write(path, updated);
    }

    public static string WithLayout(string json, WindowLayout? layout)
    {
        var document = System.Text.Json.Nodes.JsonNode.Parse(json)?.AsObject() ?? throw new JsonException();
        if (document[nameof(FrontendSettings.Preferences)]?.Deserialize<DesktopPreferences>()?.RememberWindow == false)
            layout = null;
        if (document[nameof(FrontendSettings.Layout)]?.Deserialize<WindowLayout>() == layout) return json;
        document[nameof(FrontendSettings.Layout)] = JsonSerializer.SerializeToNode(layout);
        return document.ToJsonString(JsonOptions);
    }

    private static void Write(string path, string json)
    {
        var directory = Path.GetDirectoryName(SettingsPath)!;
        Directory.CreateDirectory(directory);
        var temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllText(temp, json);
            File.Move(temp, path, true);
        }
        finally { File.Delete(temp); }
    }
}
