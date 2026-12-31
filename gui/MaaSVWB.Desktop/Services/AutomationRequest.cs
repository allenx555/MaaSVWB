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
        RunnerPlatform.Android => "国服-安卓（后台）",
        RunnerPlatform.Windows => "国服-高清客户端（前台）",
        RunnerPlatform.Steam => "国际服-Steam（前台）",
        RunnerPlatform.Epic => "国际服-Epic（前台）",
        _ => throw new ArgumentOutOfRangeException(nameof(platform))
    };
}

public sealed record RunnerTarget(string AdbPath = "", string Serial = "", RunnerPlatform Platform = RunnerPlatform.Android,
    GameWindow? Window = null, WindowsStartup? Startup = null)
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
        bool PuzzleListOrder = false, DungeonDeck? PreferredDeck = null, LiquefyOptions? Liquefy = null)
        : AutomationRequest;

    public bool IsExecution => this is Execute or Launch;

    public bool UsesForeground(RunnerTarget target) => target.IsPc &&
        (this is Execute { Category: not "tracker" } || this is Launch && target.Startup?.Foreground == true);

    public List<string> BuildArguments(RunnerTarget target, string stopFile, bool saveDraw = false)
    {
        var args = new List<string>();
        if (this is SelfCheck)
        {
            if (target != new RunnerTarget(Platform: target.Platform) || saveDraw)
                throw new ArgumentException("环境自检不能包含设备、启动或截图选项。");
            return ["--self-check"];
        }
        if (target.International && (target.AdbPath != "" || target.Serial != ""))
            throw new ArgumentException("国际服只能连接 Windows 游戏窗口。");
        if (target.Startup is { } startup && (!target.IsPc ||
            (target.International ? startup.Route != target.Platform.CliValue() : startup.Route is "steam" or "epic")
            || this is not (Launch or Execute { Category: "daily" })))
            throw new ArgumentException("启动方式与当前客户端或任务不匹配。");
        if (this is Launch && (!target.IsPc || target.Window is not null ||
            target.Startup is not { Route: "launcher" or "mumu" or "steam" or "epic", Restart: false, Close: false,
                LoginPlatform: "current" }))
            throw new ArgumentException("仅启动游戏需要独立的客户端启动操作。");
        if (target.IsPc)
        {
            args.AddRange(["--platform", target.Platform.CliValue()]);
            target.Startup?.AddArguments(args);
            if (this is ListWindows)
            {
                if (target.Window is not null) throw new ArgumentException("查找窗口不能同时指定窗口。");
                args.Add("--list-windows");
            }
            else if (target.Window is { } window)
            {
                args.AddRange(["--hwnd", window.Handle.ToString(CultureInfo.InvariantCulture),
                    "--window-pid", window.Pid.ToString(CultureInfo.InvariantCulture)]);
            }
            else if (this is Probe && !target.International) args.Add("--probe-launcher");
            else if (target.Startup is null) throw new ArgumentException("请先选择游戏窗口。");
        }
        else
        {
            if (this is ListWindows || target.Window is not null)
                throw new ArgumentException("只有 Windows 客户端可以选择或查询游戏窗口。");
            if (IsExecution && string.IsNullOrWhiteSpace(target.Serial))
                throw new ArgumentException("请先选择安卓设备。");
            if (!string.IsNullOrWhiteSpace(target.AdbPath)) args.AddRange(["--adb", target.AdbPath]);
            if (!string.IsNullOrWhiteSpace(target.Serial)) args.AddRange(["--serial", target.Serial]);
        }

        args.Add("--task");
        switch (this)
        {
            case ListWindows or Probe: args.Add("puzzle"); break;
            case Launch: args.Add("launch"); break;
            case Execute task: AddTask(args, task, target); break;
            default: throw new ArgumentException("未知操作。");
        }
        if (saveDraw && (this is Execute || this is Probe && (!target.IsPc || target.Window is not null)))
            args.Add("--save-draw");
        if (IsExecution) args.AddRange(["--execute", "--stop-file", stopFile]);
        return args;
    }

    private static void AddTask(List<string> args, Execute task, RunnerTarget target)
    {
        if ((task.Category == "liquefy") != (task.Liquefy is not null))
            throw new ArgumentException("请明确指定普卡分解策略。");
        if (task.PreferredDeck is { } deck && (task.Category != "dungeon" || !deck.Valid() ||
            task.ProfileId is not null || task.DeckCode is not null))
            throw new ArgumentException("自动选牌仅用于地城试炼，不能同时指定策略或牌组码。");
        if (task.Category != "dungeon" && task.ProfileId is not null)
            throw new ArgumentException("只有地城试炼可以指定策略。");
        if (task.Category != "dungeon" && task.BattleCount != 1)
            throw new ArgumentException("只有地城试炼可以指定场次。");
        if (task.Category is not ("puzzle" or "tutorial") && (task.SolutionId is not null || task.Batch is not null))
            throw new ArgumentException("只有解密和教程可以指定解法。");
        if (task.PuzzleListOrder && (task.Category != "puzzle" || task.Batch is null))
            throw new ArgumentException("只有批量盘面解密可以按游戏列表顺序选关。");
        if (task.Category != "daily" && task.DailyQueue is not null)
            throw new ArgumentException("只有日常任务可以指定日常队列。");
        args.Add(task.Category);
        switch (task.Category)
        {
            case "liquefy":
                if (target.International || task.DeckCode is not null || task.Liquefy is not { Valid: true } options)
                    throw new ArgumentException("请选择国服客户端，并检查普卡分解上限。");
                args.Add(options.KeepThreeNormal ? "--keep-three-normal" : "--keep-three-total");
                args.AddRange(["--max-kinds", options.MaxKinds.ToString(CultureInfo.InvariantCulture),
                    "--max-copies", options.MaxCopies.ToString(CultureInfo.InvariantCulture)]);
                if (options.Automatic)
                    args.AddRange(["--auto-liquefy", "--max-batches", options.MaxBatches.ToString(CultureInfo.InvariantCulture)]);
                else args.Add("--select-for-preview");
                return;
            case "daily":
                var queue = task.DailyQueue;
                if (queue is null || !queue.Valid(target.IsPc) || queue.Tasks.Length == 0)
                    throw new ArgumentException("请选择有效的日常任务。");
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
                        throw new ArgumentException("请指定安卓 MuMu 实例的设备序列号（127.0.0.1:端口）。");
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
                        throw new ArgumentException("自动调整分辨率需要启用自动启动。");
                    args.AddRange(["--resolution", queue.Resolution]);
                }
                if (queue.CloseGame && target.Startup?.Close != true) args.Add("--close-game");
                if (queue.RestoreResolution) args.Add("--restore-resolution");
                return;
            case "puzzle" or "tutorial":
                if (task.Batch is not null && (task.Batch.Length == 0 || task.SolutionId is not null))
                    throw new ArgumentException("批量执行需要解法列表，且不能同时指定单关。");
                if (task.Batch is not null) args.AddRange(["--batch", string.Join(",", task.Batch)]);
                else if (!string.IsNullOrWhiteSpace(task.SolutionId)) args.AddRange(["--solution", task.SolutionId]);
                else throw new ArgumentException("请选择解法。");
                if (task.PuzzleListOrder) args.Add("--puzzle-list-order");
                return;
            case "dungeon":
                if (task.PreferredDeck is { } preferred) AddDeck(args, preferred);
                else if (!string.IsNullOrWhiteSpace(task.ProfileId)) args.AddRange(["--profile", task.ProfileId]);
                else throw new ArgumentException("请选择地城策略。");
                args.AddRange(["--battle-count", task.BattleCount.ToString(CultureInfo.InvariantCulture)]);
                break;
            case "tracker": break;
            default: throw new ArgumentException("未知任务类型。");
        }
        if (task.DeckCode is null && task.Category == "dungeon") return;
        if (string.IsNullOrWhiteSpace(task.DeckCode)) throw new ArgumentException("牌组码不能为空。");
        args.AddRange(["--deck-code", task.DeckCode]);
    }

    private static void AddDeck(List<string> args, DungeonDeck deck) =>
        args.AddRange(["--deck-format", deck.Format, $"--deck-name={deck.Name.Trim()}"]);
}
