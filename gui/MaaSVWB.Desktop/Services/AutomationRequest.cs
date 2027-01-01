using System.Globalization;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

// Values also correspond to the existing client selector indices.
public enum RunnerPlatform { Android = 0, Windows = 1, Steam = 2, Epic = 3 }

public static class RunnerPlatforms
{
    public static bool IsInternational(this RunnerPlatform platform) => platform is RunnerPlatform.Steam or RunnerPlatform.Epic;

    public static string CliValue(this RunnerPlatform platform) => platform switch
    {
        RunnerPlatform.Android => "android",
        RunnerPlatform.Windows => "windows",
        RunnerPlatform.Steam => "steam",
        RunnerPlatform.Epic => "epic",
        _ => throw new ArgumentOutOfRangeException(nameof(platform))
    };

    public static string Title(this RunnerPlatform platform) => platform switch
    {
        RunnerPlatform.Android => Tr("automationRequest.cnAndroidBackground"),
        RunnerPlatform.Windows => Tr("automationRequest.cnHdForeground"),
        RunnerPlatform.Steam => Tr("automationRequest.globalSteamForeground"),
        RunnerPlatform.Epic => Tr("automationRequest.epicForeground"),
        _ => throw new ArgumentOutOfRangeException(nameof(platform))
    };
}

public sealed record RunnerTarget(string AdbPath = "", string Serial = "", RunnerPlatform Platform = RunnerPlatform.Android,
    GameWindow? Window = null, WindowsStartup? Startup = null, string GameLocale = Languages.Default)
{
    public bool IsPc => Platform != RunnerPlatform.Android;
    public bool International => Platform.IsInternational();
}

public abstract record AutomationRequest
{
    public sealed record ListWindows : AutomationRequest;
    public sealed record SelfCheck(Action<string> Passed) : AutomationRequest;
    public sealed record Probe : AutomationRequest;
    public sealed record Launch : AutomationRequest;
    public sealed record Execute(string Category, string? SolutionId = null, string? ProfileId = null,
        int BattleCount = 1, string? DeckCode = null, DailyQueue? DailyQueue = null, string[]? Batch = null,
        bool PuzzleListOrder = false, DungeonDeck? PreferredDeck = null,
        int PuzzleRetries = 0, bool SkipFailedPuzzles = false)
        : AutomationRequest;

    public bool IsExecution => this is Execute or Launch;

    public bool UsesForeground(RunnerTarget target) => target.IsPc &&
        (this is Execute { Category: not "tracker" } || this is Launch && target.Startup?.Foreground == true);

    public List<string> BuildArguments(RunnerTarget target, string stopFile, bool saveDraw = false)
    {
        Languages.RequireSupported(target.GameLocale);
        var args = new List<string>();
        if (this is SelfCheck)
        {
            if (target != new RunnerTarget(Platform: target.Platform) || saveDraw)
                throw new ArgumentException(Tr("automationRequest.selfCheckCannotIncludeDeviceStartup"));
            return ["--self-check"];
        }
        if (target.International && (target.AdbPath != "" || target.Serial != ""))
            throw new ArgumentException(Tr("automationRequest.globalRequiresWindow"));
        if (target.Startup is { } startup && (!target.IsPc ||
            (target.International ? startup.Route != target.Platform.CliValue() : startup.Route is "steam" or "epic")
            || this is not (Launch or Execute { Category: "daily" })))
            throw new ArgumentException(Tr("automationRequest.launchMethodDoesNotMatchClient"));
        if (this is Launch && (!target.IsPc || target.Window is not null ||
            target.Startup is not { Route: "launcher" or "mumu" or "steam" or "epic", Restart: false, Close: false,
                LoginPlatform: "current" }))
            throw new ArgumentException(Tr("automationRequest.useSeparateLaunchRequestStartGame"));
        if (target.IsPc)
        {
            args.AddRange(["--platform", target.Platform.CliValue()]);
            target.Startup?.AddArguments(args);
            if (this is ListWindows)
            {
                if (target.Window is not null) throw new ArgumentException(Tr("automationRequest.cannotSpecifyWindowWhileSearchingWindows"));
                args.Add("--list-windows");
            }
            else if (target.Window is { } window)
            {
                args.AddRange(["--hwnd", window.Handle.ToString(CultureInfo.InvariantCulture),
                    "--window-pid", window.Pid.ToString(CultureInfo.InvariantCulture)]);
            }
            else if (this is Probe && !target.International) args.Add("--probe-launcher");
            else if (target.Startup is null) throw new ArgumentException(Tr("automationRequest.selectGameWindowFirst"));
        }
        else
        {
            if (this is ListWindows || target.Window is not null)
                throw new ArgumentException(Tr("automationRequest.windowSelectionSearchRequireWindowsClient"));
            if (IsExecution && string.IsNullOrWhiteSpace(target.Serial))
                throw new ArgumentException(Tr("automationRequest.selectAndroidDeviceFirst"));
            if (!string.IsNullOrWhiteSpace(target.AdbPath)) args.AddRange(["--adb", target.AdbPath]);
            if (!string.IsNullOrWhiteSpace(target.Serial)) args.AddRange(["--serial", target.Serial]);
        }

        args.Add("--task");
        switch (this)
        {
            case ListWindows or Probe: args.Add("puzzle"); break;
            case Launch: args.Add("launch"); break;
            case Execute task: AddTask(args, task, target); break;
            default: throw new ArgumentException(Tr("automationRequest.unknownOperation"));
        }
        if (saveDraw && (this is Execute || this is Probe && (!target.IsPc || target.Window is not null)))
            args.Add("--save-draw");
        if (IsExecution) args.AddRange(["--execute", "--stop-file", stopFile]);
        return args;
    }

    private static void AddTask(List<string> args, Execute task, RunnerTarget target)
    {
        if (task.PreferredDeck is { } deck && (task.Category != "dungeon" || !deck.Valid() ||
            task.ProfileId is not null || task.DeckCode is not null))
            throw new ArgumentException(Tr("automationRequest.autoDeckConflict"));
        if (task.Category != "dungeon" && task.ProfileId is not null)
            throw new ArgumentException(Tr("automationRequest.onlyDungeonRunsAcceptBattleStrategy"));
        if (task.Category != "dungeon" && task.BattleCount != 1)
            throw new ArgumentException(Tr("automationRequest.onlyDungeonRunsAcceptBattleCount"));
        if (task.Category is not ("puzzle" or "tutorial") && (task.SolutionId is not null || task.Batch is not null))
            throw new ArgumentException(Tr("automationRequest.onlyPuzzlesTutorialsAcceptSolution"));
        if (task.PuzzleListOrder && (task.Category != "puzzle" || task.Batch is null))
            throw new ArgumentException(Tr("automationRequest.puzzleListOrderOnly"));
        if (task.PuzzleRetries is < 0 or > 3 || task.PuzzleRetries != 0 && task.Category != "puzzle")
            throw new ArgumentException(Tr("automationRequest.invalidRetries"));
        if (task.SkipFailedPuzzles && (task.Category != "puzzle" || task.Batch is null))
            throw new ArgumentException(Tr("automationRequest.cannotSkip"));
        if (task.Category != "daily" && task.DailyQueue is not null)
            throw new ArgumentException(Tr("automationRequest.onlyDailyRunsAcceptDailyQueue"));
        args.Add(task.Category);
        switch (task.Category)
        {
            case "daily":
                var queue = task.DailyQueue;
                if (queue is null || !queue.Valid(target.IsPc) || queue.Tasks.Length == 0)
                    throw new ArgumentException(Tr("automationRequest.selectValidDailyTasks"));
                args.AddRange(["--daily-tasks", string.Join(",", queue.Tasks),
                    "--refresh-strategy", queue.RefreshStrategy,
                    "--max-matches", queue.MaxMatches.ToString(CultureInfo.InvariantCulture),
                    "--run-minutes", queue.RunMinutes.ToString(CultureInfo.InvariantCulture)]);
                if (!string.IsNullOrWhiteSpace(queue.DeckName) &&
                    queue.Tasks.Any(id => id is "advance_solo_missions" or "dungeon_once"))
                    AddDeck(args, queue.PreferredDeck);
                if (queue.RecoveryAttempts != 2)
                    args.AddRange(["--recovery-attempts", queue.RecoveryAttempts.ToString(CultureInfo.InvariantCulture)]);
                if (queue.Finish != "home") args.AddRange(["--finish", queue.Finish]);
                if (queue.AutoStart && !target.IsPc) args.Add("--auto-start");
                if (queue.Emulator is { } emulator)
                {
                    var local = AndroidEmulator.ValidSerial(target.Serial);
                    if (target.IsPc || !local && !emulator.AutoDetect)
                        throw new ArgumentException(Tr("automationRequest.enterMumuDeviceSerialPort"));
                    if (local)
                    {
                        if (emulator.AutoDetect) args.Add("--detect-mumu");
                        else args.AddRange(["--android-mumu-cli", emulator.Cli,
                            "--android-mumu-index", emulator.Index.ToString(CultureInfo.InvariantCulture)]);
                        args.AddRange(["--emulator-timeout", emulator.TimeoutSeconds.ToString(CultureInfo.InvariantCulture)]);
                        if (emulator.Close) args.Add("--close-emulator");
                    }
                }
                if (queue.Resolution is not null)
                {
                    if (target.IsPc ? target.Startup is null : !queue.AutoStart)
                        throw new ArgumentException(Tr("automationRequest.automaticResolutionAdjustmentRequiresAutoStart"));
                    args.AddRange(["--resolution", queue.Resolution]);
                }
                if (queue.CloseGame && target.Startup?.Close != true) args.Add("--close-game");
                if (queue.RestoreResolution) args.Add("--restore-resolution");
                return;
            case "puzzle" or "tutorial":
                if (task.Batch is not null && (task.Batch.Length == 0 || task.SolutionId is not null))
                    throw new ArgumentException(Tr("automationRequest.batchRequiresSolutionListCannotInclude"));
                if (task.Batch is not null) args.AddRange(["--batch", string.Join(",", task.Batch)]);
                else if (!string.IsNullOrWhiteSpace(task.SolutionId)) args.AddRange(["--solution", task.SolutionId]);
                else throw new ArgumentException(Tr("automationRequest.selectSolution"));
                if (task.PuzzleListOrder) args.Add("--puzzle-list-order");
                if (task.PuzzleRetries > 0)
                    args.AddRange(["--puzzle-retries", task.PuzzleRetries.ToString(CultureInfo.InvariantCulture)]);
                if (task.SkipFailedPuzzles) args.Add("--skip-failed-puzzles");
                return;
            case "dungeon":
                if (task.PreferredDeck is { } preferred) AddDeck(args, preferred);
                else if (!string.IsNullOrWhiteSpace(task.ProfileId)) args.AddRange(["--profile", task.ProfileId]);
                else throw new ArgumentException(Tr("automationRequest.selectDungeonStrategy"));
                args.AddRange(["--battle-count", task.BattleCount.ToString(CultureInfo.InvariantCulture)]);
                break;
            case "tracker": break;
            default: throw new ArgumentException(Tr("automationRequest.unknownTaskType"));
        }
        if (task.DeckCode is null && task.Category == "dungeon") return;
        if (string.IsNullOrWhiteSpace(task.DeckCode)) throw new ArgumentException(Tr("automationRequest.enterDeckCode"));
        args.AddRange(["--deck-code", task.DeckCode]);
    }

    private static void AddDeck(List<string> args, DungeonDeck deck) =>
        args.AddRange(["--deck-format", deck.Format, $"--deck-name={deck.Name.Trim()}"]);
}
