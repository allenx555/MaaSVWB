using System.Text.Json;
using System.Text.Json.Serialization;

namespace MaaSVWB.Desktop.Models;

public sealed record DailyDefinition(string Id, string Label, string Description, bool Enabled, bool Available = true);
public sealed record DailyRefresh(string Id, string Label)
{
    public override string ToString() => Label;
}

public sealed record AndroidEmulator(string Cli, int Index = -1, int TimeoutSeconds = 120, bool Close = false,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)] bool AutoDetect = false)
{
    public static bool ValidCli(string cli) => !string.IsNullOrWhiteSpace(cli) && Path.IsPathFullyQualified(cli) &&
        !cli.StartsWith(@"\\") && !cli.StartsWith("//", StringComparison.Ordinal) &&
        !cli.Split('\\', '/').Contains("..") &&
        string.Equals(Path.GetFileName(cli), "mumu-cli.exe", StringComparison.OrdinalIgnoreCase);

    public bool Valid() => TimeoutSeconds is >= 10 and <= 300 &&
        (AutoDetect ? Cli == "" && Index == -1 : Index >= 0 && ValidCli(Cli));

    public static bool ValidSerial(string serial) =>
        serial.StartsWith("127.0.0.1:", StringComparison.Ordinal) &&
        ushort.TryParse(serial.AsSpan(10), out var port) && port != 0 && serial == $"127.0.0.1:{port}";
}

public sealed record DungeonDeck(string Format, string Name)
{
    public const string DefaultName = "快梦";
    public bool Valid() => Format is "unlimited" or "ranked" && Name is { Length: <= 32 } && !Name.Any(char.IsControl);
}

public sealed record DailyQueue(string[] Tasks, string RefreshStrategy, int MaxMatches, int RunMinutes,
    bool AutoStart = false,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)] string? Resolution = null,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)] bool CloseGame = false,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)] bool RestoreResolution = false,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingNull)] AndroidEmulator? Emulator = null,
    int RecoveryAttempts = 2, string Finish = "home", string DeckFormat = "unlimited",
    string DeckName = DungeonDeck.DefaultName)
{
    [JsonIgnore] public DungeonDeck PreferredDeck => new(DeckFormat, DeckName);
    public const string HdDefault = "1920x1080";
    private static readonly string[] AndroidSizes = ["1280x720", "1600x900", "1920x1080"];
    private static readonly string[] HdSizes = ["1280x720", HdDefault, "2560x1440"];
    public static string[] SizesFor(bool windowsHd) => windowsHd ? HdSizes : AndroidSizes;

    public bool Valid(bool windowsHd = false) => Tasks is not null && Tasks.All(id => !string.IsNullOrWhiteSpace(id)) &&
        Tasks.Distinct().Count() == Tasks.Length && !string.IsNullOrWhiteSpace(RefreshStrategy) &&
        (Resolution is null || SizesFor(windowsHd).Contains(Resolution)) && (!RestoreResolution || Resolution is not null) &&
        RecoveryAttempts is >= 0 and <= 5 && Finish is "home" or "stay" &&
        PreferredDeck.Valid() &&
        (Emulator is null || AutoStart && Emulator.Valid() && (!Emulator.Close || CloseGame)) &&
        MaxMatches is >= 1 and <= 10 && RunMinutes is >= 1 and <= 30;
}

// Keep list-only drafts and preferences out of the Runner's scheduled snapshots.
public sealed record DailyListState(string[] Order, DailyQueue Queue, string[]? InactiveOptions = null,
    bool ExitAssistant = false, string? PreferredResolution = null, bool? OnlyNewWindow = null,
    AndroidEmulator? EmulatorDraft = null, bool EditingEmulator = false,
    [property: JsonIgnore(Condition = JsonIgnoreCondition.WhenWritingDefault)] bool SpecifyOnStart = false,
    bool PreferredRestoreResolution = true, bool? PreferEmulator = null);

public sealed record DailyGoal(string Label, string State, int? Current, int? Total, string Mode, int? Number = null)
{
    public string Title
    {
        get
        {
            var label = Number is int index ? Tr("daily.mission", index, Label) : Label;
            return Current.HasValue ? $"{label}   {Current}/{Total}" : label;
        }
    }
    public string Status => State switch
    {
        "manual" => Mode == "pvp" ? Tr("daily.pvpSkipped") : Mode == "battle" ? Tr("daily.incomplete") : Tr("daily.manual"),
        "complete" => Tr("status.completed"), "claimable" => Tr("daily.readyClaim"), "claimed" => Tr("daily.claimed"), _ => Tr("status.unknown")
    };
}

public sealed record MissionSummary(int Complete, int Manual, int Unknown, int Total, DailyGoal[]? Goals);
public sealed record DailyChange(string Label, int? Before, int? After, int? Total);
public sealed record DailyMatch(int Number, string Outcome, double? DurationSeconds, DailyChange[]? Progress)
{
    [JsonIgnore]
    public string Title
    {
        get
        {
            var result = Outcome switch
            {
                "victory" => Tr("daily.victory"), "defeat" => Tr("status.failed"), "settled" => Tr("daily.settled"), _ => Tr("daily.resultUnconfirmed")
            };
            var duration = DurationSeconds is double seconds ? Tr("daily.s", seconds) : "";
            return Tr("daily.match", Number, result, duration);
        }
    }

    [JsonIgnore]
    public string Details => string.Join(Environment.NewLine, (Progress ?? []).Select(change =>
        $"{change.Label}   {change.Before?.ToString() ?? "?"} → {change.After?.ToString() ?? Tr("status.partial")}"));
}
public sealed record DailyResult(string State, string Message, string? MessageKey = null, string[]? MessageArgs = null);
public sealed record DailyEvent(int Protocol, string RunId, long Seq, string Event, string Message,
    string? State, string? ItemId, MissionSummary? MissionSummary, Dictionary<string, DailyResult>? Items,
    DateTimeOffset Timestamp, DailyMatch[]? Matches = null, long? Hwnd = null, int? Pid = null,
    string? Platform = null, string? Region = null, string? MessageKey = null, string[]? MessageArgs = null,
    string? UiLocale = null, string? GameLocale = null, string? Level = null)
{
    [JsonIgnore]
    public string DisplayMessage => RenderMessage(Message, MessageKey, MessageArgs);

    public static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
}

// One stream per child. Neither a stale event nor exit code zero can manufacture success.
public sealed class DailyProgress
{
    private string? _id;
    private long _seq;
    public DailyEvent? Final { get; private set; }

    public bool Accept(DailyEvent update)
    {
        if (Final is not null || update.Protocol != 1 || update.Seq <= _seq ||
            string.IsNullOrEmpty(update.RunId) || string.IsNullOrEmpty(update.Message)) return false;
        if (_id is null)
        {
            if (update.Event != "run_started") return false;
            _id = update.RunId;
        }
        else if (_id != update.RunId || update.Event == "run_started") return false;
        _seq = update.Seq;
        if (update.Event == "run_finished") Final = update;
        return true;
    }

    public bool MatchesExit(int code) => (code, Final?.State) is
        (0, "succeeded") or (1, "failed") or (2, "partial") or (3, "blocked") or (130, "cancelled");

    public string Status(int code, bool stopped)
    {
        if (stopped || code == 130) return Tr("daily.dailyRunStopped");
        if (Final is null) return Tr("daily.missingFinalEventResultUnconfirmed");
        if (!MatchesExit(code)) return Tr("daily.exitStatusMismatchResultUnconfirmed");
        return Final.State switch
        {
            "succeeded" => Tr("daily.selectedTasksCompleted"),
            "partial" => Tr("daily.someTasksUnconfirmed"),
            "blocked" or "failed" => Final.DisplayMessage,
            _ => Tr("daily.dailyRunFailed")
        };
    }
}
