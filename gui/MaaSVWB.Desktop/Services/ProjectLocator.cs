using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public static class ProjectLocator
{
    private sealed record DailyCatalog(int SchemaVersion, DailyDefinition[] Tasks, DailyRefresh[] RefreshStrategies);

    // Keep the upgrade check and DailyViewModel on the same catalog and schema.
    public static (DailyDefinition[] Tasks, DailyRefresh[] Strategies) ReadDailyCatalog(string root)
    {
        var catalog = Path.Combine(root, "assets", "catalog");
        if (!Directory.Exists(catalog)) catalog = Path.Combine(root, "catalog");
        var data = JsonSerializer.Deserialize<DailyCatalog>(
            File.ReadAllText(Path.Combine(catalog, "automation_tasks.json")), DailyEvent.Json);
        if (data is not { SchemaVersion: 1, Tasks.Length: > 0, RefreshStrategies.Length: > 0 }
            || data.Tasks.Any(t => t is null || string.IsNullOrWhiteSpace(t.Id) || string.IsNullOrWhiteSpace(t.Label))
            || !data.Tasks.Any(t => t.Available)
            || data.Tasks.DistinctBy(t => t.Id).Count() != data.Tasks.Length
            || data.RefreshStrategies.Any(s => s is null || string.IsNullOrWhiteSpace(s.Id) || string.IsNullOrWhiteSpace(s.Label))
            || data.RefreshStrategies.DistinctBy(s => s.Id).Count() != data.RefreshStrategies.Length)
            throw new JsonException(Tr("projectLocator.incompatibleDailyCatalogRefreshStrategies"));
        return (data.Tasks.Select(t => t with
        {
            Label = I18n.Catalog($"catalog.{t.Id}.label", t.Label),
            Description = I18n.Catalog($"catalog.{t.Id}.description", t.Description)
        }).ToArray(), data.RefreshStrategies.Select(s => s with
        {
            Label = I18n.Catalog($"catalog.{s.Id}.label", s.Label)
        }).ToArray());
    }

    private static bool SameDirectory(string first, string second) =>
        string.Equals(Path.TrimEndingDirectorySeparator(first), Path.TrimEndingDirectorySeparator(second),
            StringComparison.OrdinalIgnoreCase);

    public static string FindProjectRoot(bool useEnvironment = true)
    {
        var configured = Environment.GetEnvironmentVariable("MAASVWB_ROOT");
        if (useEnvironment && IsProjectRoot(configured))
        {
            return Path.GetFullPath(configured!);
        }

        var current = new DirectoryInfo(AppContext.BaseDirectory);
        for (var depth = 0; current is not null && depth < 10; depth++, current = current.Parent)
        {
            if (IsProjectRoot(current.FullName))
            {
                return current.FullName;
            }
        }

        return AppContext.BaseDirectory;
    }

    internal static bool CanLocateBundledRuntime()
    {
        var root = FindProjectRoot(useEnvironment: false);
        // A Windows TEMP path can contain 8.3 names. FindProjectRoot expands them
        // through DirectoryInfo, while AppContext may keep the original spelling.
        var application = new DirectoryInfo(AppContext.BaseDirectory).FullName;
        return SameDirectory(root, application) && IsProjectRoot(root)
            && FindPython(root) == Path.Combine(root, "runtime", "MaaSVWB.Runner.exe");
    }

    public static string FindPython(string projectRoot)
    {
        var candidates = new[]
        {
            Path.Combine(projectRoot, "runtime", "MaaSVWB.Runner.exe"),
            Path.Combine(projectRoot, ".venv", "Scripts", "python.exe"),
        };
        return candidates.FirstOrDefault(File.Exists) ?? "python";
    }

    public static (string Root, string Runner) ResolveRuntime(string projectRoot, string pythonPath)
    {
        // A moved installation must not mix the new catalog with an old executable.
        if (!IsProjectRoot(projectRoot))
        {
            var current = FindProjectRoot();
            return (current, FindPython(current));
        }

        if (!File.Exists(Path.Combine(projectRoot, "tools", "run_android.py")))
        {
            // A release has no Python entry script, even if the old interpreter still exists.
            return (projectRoot, FindPython(projectRoot));
        }
        var validPython = string.Equals(pythonPath, "python", StringComparison.OrdinalIgnoreCase)
            || (File.Exists(pythonPath) && !string.Equals(Path.GetFileNameWithoutExtension(pythonPath),
                "MaaSVWB.Runner", StringComparison.OrdinalIgnoreCase));
        return (projectRoot, validPython ? pythonPath : FindPython(projectRoot));
    }

    public static (string Root, string Runner) ActiveRuntime(string catalogRoot, string projectRoot, string pythonPath)
    {
        if (!SameDirectory(catalogRoot, projectRoot))
            throw new InvalidOperationException(Tr("projectLocator.projectFolderChangedSaveRestartBefore"));
        return (catalogRoot, pythonPath);
    }

    public static (string Root, string Runner) RuntimeForSettings(string projectRoot, string pythonPath,
        string? catalogRoot = null)
    {
        // When moving a default installation, do not carry its old Runner into the new project.
        if (string.IsNullOrWhiteSpace(projectRoot)) return ("", "");
        if (catalogRoot is not null && !SameDirectory(catalogRoot, projectRoot)
            && string.Equals(pythonPath, FindPython(catalogRoot), StringComparison.OrdinalIgnoreCase))
            pythonPath = FindPython(projectRoot);
        // Empty paths follow the app when a new ZIP is extracted alongside the old one.
        if (string.Equals(pythonPath, FindPython(projectRoot), StringComparison.OrdinalIgnoreCase)
            && SameDirectory(projectRoot, FindProjectRoot()))
            return ("", "");
        return (projectRoot, pythonPath);
    }

    public static string FindAdb() => MuMuAdbLocator.Find(WindowsHdAdmin.IsElevated());

    private static bool IsProjectRoot(string? path)
    {
        if (string.IsNullOrWhiteSpace(path))
        {
            return false;
        }
        var hasRuntime = File.Exists(Path.Combine(path, "runtime", "MaaSVWB.Runner.exe"));
        var hasDevelopmentScript = File.Exists(Path.Combine(path, "tools", "run_android.py"));
        if (!hasRuntime && !hasDevelopmentScript)
        {
            return false;
        }
        if (!File.Exists(Path.Combine(path, "assets", "catalog", "puzzle_catalog.json"))
            && !File.Exists(Path.Combine(path, "catalog", "puzzle_catalog.json")))
            return false;
        try
        {
            ReadDailyCatalog(path);
            return true;
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            // Older installs can have a valid Runner and puzzle catalog but no daily tasks.
            return false;
        }
    }
}
