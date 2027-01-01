using System.Text.Json;
using System.Text.RegularExpressions;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop;

// Start-up snapshot. Do not call ProjectLocator here: validating a project reads translated task labels.
internal sealed class LanguagePacks
{
    private static readonly Regex Tag = new(@"\A[a-z]{2,3}(?:-[A-Z][a-z]{3})?(?:-(?:[A-Z]{2}|[0-9]{3}))?\z");
    public Dictionary<string, Dictionary<string, string>> Ui { get; } = new();
    public Dictionary<string, string> Games { get; } = new();

    internal static string FindRoot()
    {
        static string At(string root) => Directory.Exists(Path.Combine(root, "assets", "i18n"))
            ? Path.Combine(root, "assets", "i18n") : Path.Combine(root, "i18n");
        if (Environment.GetEnvironmentVariable("MAASVWB_ROOT") is { Length: > 0 } configured)
            return At(configured);
        var root = AppContext.BaseDirectory;
        if (File.Exists(Path.Combine(root, "runtime", "MaaSVWB.Runner.exe"))) return At(root);
        for (var dir = new DirectoryInfo(root); dir != null; dir = dir.Parent)
            if (File.Exists(Path.Combine(dir.FullName, "tools", "run_android.py"))) return At(dir.FullName);
        return At(root);
    }

    internal LanguagePacks(string root)
    {
        // Keep a usable UI even when repairing a missing or damaged installation.
        using var stream = typeof(LanguagePacks).Assembly.GetManifestResourceStream("MaaSVWB.i18n.zh-Hans.json")!;
        Ui[Languages.Default] = JsonSerializer.Deserialize<Dictionary<string, string>>(stream)!;
        var ui = Path.Combine(root, "ui");
        if (Directory.Exists(ui))
            foreach (var file in Directory.EnumerateFiles(ui, "*.json").Order(StringComparer.Ordinal))
            {
                var locale = Path.GetFileNameWithoutExtension(file);
                if (!Tag.IsMatch(locale)) continue;
                try
                {
                    using var document = JsonDocument.Parse(File.ReadAllText(file));
                    if (document.RootElement.ValueKind != JsonValueKind.Object) continue;
                    var strings = new Dictionary<string, string>();
                    foreach (var field in document.RootElement.EnumerateObject())
                    {
                        if (field.Value.ValueKind != JsonValueKind.String || string.IsNullOrWhiteSpace(field.Value.GetString())
                            || !strings.TryAdd(field.Name, field.Value.GetString()!))
                        {
                            strings.Clear();
                            break;
                        }
                    }
                    if (!strings.Keys.Any(k => k is not ("locale.name" or "locale.maa"))) continue;
                    if (locale == Languages.Default)
                        foreach (var (key, value) in strings) Ui[locale][key] = value;
                    else Ui[locale] = strings;
                }
                catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { }
            }
        var game = Path.Combine(root, "game");
        if (!Directory.Exists(game)) return;
        foreach (var dir in Directory.EnumerateDirectories(game).Order(StringComparer.Ordinal))
        {
            var locale = Path.GetFileName(dir);
            if (!Tag.IsMatch(locale) || !File.Exists(Path.Combine(dir, "pack.json"))) continue;
            try
            {
                using var document = JsonDocument.Parse(File.ReadAllText(Path.Combine(dir, "pack.json")));
                var pack = document.RootElement;
                if (pack.ValueKind != JsonValueKind.Object || !pack.TryGetProperty("enabled", out var enabled)
                    || enabled.ValueKind != JsonValueKind.True || !File.Exists(Path.Combine(dir, "solutions.json"))
                    || !File.Exists(Path.Combine(dir, "recognition.json"))
                    || !pack.TryGetProperty("pipelines", out var files) || files.ValueKind != JsonValueKind.Array
                    || files.GetArrayLength() == 0) continue;
                var names = files.EnumerateArray().Select(v => v.ValueKind == JsonValueKind.String ? v.GetString() : null);
                if (!Directory.EnumerateFiles(Path.Combine(dir, "pipeline"), "*.json")
                    .Select(Path.GetFileName).ToHashSet().SetEquals(names)) continue;
                Games[locale] = pack.TryGetProperty("name", out var name) && name.ValueKind == JsonValueKind.String
                    ? name.GetString()! : locale;
            }
            catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException) { }
        }
    }
}
