namespace MaaSVWB.Desktop.Services;

public static class ProjectLocator
{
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
            || File.Exists(pythonPath);
        return (projectRoot, validPython ? pythonPath : FindPython(projectRoot));
    }

    public static (string Root, string Runner) ActiveRuntime(string catalogRoot, string projectRoot, string pythonPath)
    {
        if (!string.Equals(catalogRoot, projectRoot, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException("项目目录已更改，请保存设置并重启助手后再运行或创建计划。");
        return (catalogRoot, pythonPath);
    }

    public static (string Root, string Runner) RuntimeForSettings(string projectRoot, string pythonPath,
        string? catalogRoot = null)
    {
        // When moving a default installation, do not carry its old Runner into the new project.
        if (catalogRoot is not null && !string.Equals(catalogRoot, projectRoot, StringComparison.OrdinalIgnoreCase)
            && string.Equals(pythonPath, FindPython(catalogRoot), StringComparison.OrdinalIgnoreCase))
            pythonPath = FindPython(projectRoot);
        // Empty paths follow the app when a new ZIP is extracted alongside the old one.
        var bundled = Path.Combine(projectRoot, "runtime", "MaaSVWB.Runner.exe");
        if (string.Equals(pythonPath, bundled, StringComparison.OrdinalIgnoreCase)
            && string.Equals(projectRoot, FindProjectRoot(), StringComparison.OrdinalIgnoreCase))
            return ("", "");
        return (projectRoot, pythonPath);
    }

    public static string FindAdb()
    {
        var candidates = new[]
        {
            @"C:\Program Files\Netease\MuMuPlayer-12.0\nx_device\12.0\shell\adb.exe",
            @"C:\Program Files\Netease\MuMuPlayer-12.0\nx_main\adb.exe",
        };
        return candidates.FirstOrDefault(File.Exists) ?? "adb";
    }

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
        return File.Exists(Path.Combine(path, "assets", "catalog", "puzzle_catalog.json"))
            || File.Exists(Path.Combine(path, "catalog", "puzzle_catalog.json"));
    }
}
