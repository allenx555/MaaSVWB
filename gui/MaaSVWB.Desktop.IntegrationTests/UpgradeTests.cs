using MaaSVWB.Desktop.Services;

internal static partial class Program
{
    private static class UpgradeTests
    {
        public static void Run()
        {
            using var fixture = new Fixture("normal");
            var daily = Path.Combine(_source, "assets", "catalog", "automation_tasks.json");
            (string Root, string Runner) Package(string name)
            {
                var root = Path.Combine(fixture.Root, name);
                var runner = Path.Combine(root, "runtime", "MaaSVWB.Runner.exe");
                Directory.CreateDirectory(Path.Combine(root, "runtime"));
                Directory.CreateDirectory(Path.Combine(root, "catalog"));
                File.WriteAllText(runner, "fixture");
                File.WriteAllText(Path.Combine(root, "catalog", "puzzle_catalog.json"), """{"items":[]}""");
                return (root, runner);
            }

            var old = Package("install");
            var current = Package("新版");
            var previous = Environment.GetEnvironmentVariable("MAASVWB_ROOT");
            try
            {
                File.Copy(daily, Path.Combine(current.Root, "catalog", "automation_tasks.json"));
                Environment.SetEnvironmentVariable("MAASVWB_ROOT", current.Root);
                var stale = old.Root + Path.DirectorySeparatorChar;
                var oldDaily = Path.Combine(old.Root, "catalog", "automation_tasks.json");
                void CheckFallback() =>
                    Check(ProjectLocator.ResolveRuntime(stale, old.Runner) == current,
                        "An incompatible daily catalog kept the old package or mixed the two Runners");

                CheckFallback(); // A pre-daily package still has a working puzzle catalog.
                foreach (var invalid in new[]
                {
                    "{",
                    """{"schema_version":1,"tasks":[{"id":"login_rewards","label":"登录奖励"}]}""",
                    """{"schema_version":1,"tasks":[{"id":"login_rewards","label":"登录奖励"}],"refresh_strategies":[]}""",
                    """{"schema_version":1,"tasks":[],"refresh_strategies":[{"id":"never","label":"不变更"}]}""",
                    """{"schema_version":2,"tasks":[{"id":"login_rewards","label":"登录奖励"}],"refresh_strategies":[{"id":"never","label":"不变更"}]}""",
                })
                {
                    File.WriteAllText(oldDaily, invalid);
                    CheckFallback();
                }

                File.Copy(daily, oldDaily, overwrite: true);
                Check(ProjectLocator.ResolveRuntime(old.Root, current.Runner) == old,
                    "A valid custom release did not use its own Runner");
                var trailing = current.Root + Path.DirectorySeparatorChar;
                Check(ProjectLocator.RuntimeForSettings(trailing, current.Runner) == ("", ""),
                    "A trailing separator pinned the default package");
                Check(ProjectLocator.ActiveRuntime(current.Root, trailing, current.Runner) == current,
                    "An equivalent directory required a restart");

                // The development layout has priority in the UI and the Python catalog loader.
                var devCatalog = Directory.CreateDirectory(Path.Combine(fixture.Root, "assets", "catalog"));
                File.Copy(daily, Path.Combine(devCatalog.FullName, "automation_tasks.json"));
                File.Copy(Path.Combine(current.Root, "catalog", "puzzle_catalog.json"),
                    Path.Combine(devCatalog.FullName, "puzzle_catalog.json"));
                Check(ProjectLocator.ResolveRuntime(fixture.Root, old.Runner) ==
                    (fixture.Root, ProjectLocator.FindPython(fixture.Root)),
                    "A stale release Runner replaced the development interpreter");
            }
            finally
            {
                Environment.SetEnvironmentVariable("MAASVWB_ROOT", previous);
            }
        }
    }
}
