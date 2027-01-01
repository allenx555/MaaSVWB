using System.Collections.ObjectModel;
using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

public sealed record DailyHistoryEntry(string RunId, DateTimeOffset Started, DateTimeOffset Finished,
    string State, string Status, string Summary, string LogText, DailyRow[] Results, DailyGoal[] Goals,
    DailyMatch[] Matches, bool Scheduled = false, MissionSummary? MissionCounts = null)
{
    public string Title => Tr("history.title", Started.ToLocalTime(), (Scheduled ? Tr("history.scheduled") : ""), Results.Length);
}

public sealed partial class DailyViewModel
{
    private const int HistoryLimit = 30, LogLimit = 300;
    private sealed record HistoryArchive(DateTimeOffset ClearedAt, DailyHistoryEntry[] Entries);
    private static readonly JsonSerializerOptions HistoryJson = new(DailyEvent.Json) { IgnoreReadOnlyProperties = true };
    private string HistoryPath => Path.Combine(_folder, "daily-history.json");
    private DateTimeOffset _clearedAt;
    public ObservableCollection<DailyHistoryEntry> History { get; } = [];

    // Standard output and error arrive independently of the UI-thread event stream.
    private readonly object _logGate = new();
    private RunLog? _capture;

    private sealed class RunLog
    {
        public DateTimeOffset Started { get; init; } = DateTimeOffset.Now;
        public string RunId { get; private set; } = Guid.NewGuid().ToString("N");
        private readonly Queue<string> _lines = new();
        private string? _last, _echo;
        public string Text => string.Join(Environment.NewLine, _lines);

        public void AddEvent(DailyEvent update, bool accepted = true)
        {
            // Even rejected events are echoed by FormatOutputLine as plain [状态] messages.
            _echo = update.DisplayMessage;
            if (!accepted) return;
            RunId = update.RunId;
            if (_last != update.DisplayMessage)
                Append(Tr("log.statusLine", update.DisplayMessage), update.Timestamp == default ? DateTimeOffset.Now : update.Timestamp.ToLocalTime());
            _last = update.DisplayMessage;
        }

        public void Add(string line, DateTimeOffset at)
        {
            if (string.IsNullOrWhiteSpace(line)) return;
            var message = Stamped(line) ? line[10..].TrimStart() : line;
            if (message.StartsWith(Tr("log.statusPrefix"), StringComparison.Ordinal)) message = message[Tr("log.statusPrefix").Length..];
            if (_echo == message) { _echo = null; return; }
            _last = message;
            Append(line, at);
        }

        public void Finish(string status, DateTimeOffset at)
        {
            if (_last != status) Append(status, at);
        }

        private static bool Stamped(string line) =>
            line.Length >= 10 && line[0] == '[' && line[3] == ':' && line[6] == ':' && line[9] == ']';

        private void Append(string text, DateTimeOffset at)
        {
            using var reader = new StringReader(text);
            while (reader.ReadLine() is { } line)
            {
                if (string.IsNullOrWhiteSpace(line)) continue;
                if (_lines.Count == LogLimit) _lines.Dequeue();
                _lines.Enqueue(Stamped(line) ? line : $"[{at:HH:mm:ss}] {line}");
            }
        }
    }

    public void RecordLog(string line)
    {
        lock (_logGate) _capture?.Add(line, DateTimeOffset.Now);
    }

    private void FinishHistory(int code, bool stopped, string status)
    {
        RunLog? log;
        lock (_logGate)
        {
            log = _capture;
            _capture = null;
        }
        if (log is null) return;
        var finished = DateTimeOffset.Now;
        var trusted = !stopped && _progress.MatchesExit(code);
        var state = stopped || code == 130 ? "cancelled" : trusted ? _progress.Final!.State! : "unknown";
        log.Finish(status, finished);
        History.Insert(0, SnapshotEntry(log, finished, state, status, trusted));
        if (History.Count > HistoryLimit) History.RemoveAt(HistoryLimit);
        try { WriteResult(HistoryPath, new HistoryArchive(_clearedAt, [.. History]), HistoryJson); }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            HistoryWarning(Tr("dailyHistory.couldNotSaveRunRemainsAvailable"));
        }
    }

    private static string MissionText(MissionSummary missions) =>
        Tr("daily.summary", missions.Complete, missions.Total, missions.Manual, missions.Unknown);

    private static string VerifiedCount(DailyRow[] rows) =>
        Tr("history.verifiedCount", rows.Count(row => row.ResultState == "succeeded"), rows.Length);

    private static string RestoredStatus(DailyHistoryEntry entry)
    {
        // Match only known desktop summaries. Keep custom errors and diagnostic details verbatim.
        foreach (var key in new[] { "daily.selectedTasksCompleted", "daily.someTasksUnconfirmed", "daily.dailyRunFailed",
            "daily.dailyRunStopped", "daily.missingFinalEventResultUnconfirmed", "daily.exitStatusMismatchResultUnconfirmed" })
            if (I18n.Matches(key, entry.Status)) return Tr(key);
        return entry.Status;
    }

    private DailyHistoryEntry SnapshotEntry(RunLog log, DateTimeOffset finished, string state, string status, bool trusted)
    {
        var rows = Results.Select(row => !trusted && row.ResultState == "succeeded"
            ? Row(row.ItemId!, "partial", row.Message, row.MessageKey, row.MessageArgs) : row).ToArray();
        var summary = VerifiedCount(rows);
        if (Goals.Count != 0) summary += $" · {Summary}";
        return new(log.RunId, log.Started, finished, state, status, summary, log.Text, rows, [.. Goals], [.. Matches], MissionCounts: _missionCounts);
    }

    public void ClearHistory()
    {
        try
        {
            // Keep the underlying Runner records and daily-last intact. Older records
            // must stay hidden when the user reopens the history tab or restarts.
            var cutoff = DateTimeOffset.UtcNow;
            WriteResult(HistoryPath, new HistoryArchive(cutoff, []), HistoryJson);
            _clearedAt = cutoff;
            History.Clear();
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            HistoryWarning(Tr("dailyHistory.couldNotClearHistoryPreviousRecords"));
        }
    }

    private static bool ValidMatches(DailyMatch[]? matches) => matches is null
        || matches.All(match => match is not null && (match.DurationSeconds is not double seconds || double.IsFinite(seconds))
            && (match.Progress is null || match.Progress.All(change => change is not null)));

    private static bool ValidDetails(DailyEvent value) =>
        (value.MissionSummary?.Goals?.All(goal => goal is not null) ?? true) && ValidMatches(value.Matches)
        && (value.Items?.Values.All(item => item is { State: not null, Message: not null }) ?? true)
        && (value.Event != "run_finished" || value.State != "succeeded"
            || (value.Items is { Count: > 0 } && value.Items.Values.All(item => item.State == "succeeded")));

    private static bool ValidEntry(DailyHistoryEntry entry) =>
        !string.IsNullOrWhiteSpace(entry.RunId) && entry.Started != default && entry.Finished != default
        && entry.State is "succeeded" or "failed" or "partial" or "blocked" or "cancelled" or "unknown"
        && !string.IsNullOrWhiteSpace(entry.Status) && entry.Summary is not null
        && entry.LogText is not null && entry.LogText.Count(c => c == '\n') < LogLimit
        && entry.Results is not null && entry.Results.All(row => row is { Label: not null, Status: not null })
        && (entry.State != "succeeded" || (entry.Results.Length > 0 && entry.Results.All(row => row.ResultState == "succeeded")))
        && entry.Goals is not null && entry.Goals.All(goal => goal is not null)
        && entry.Matches is not null && ValidMatches(entry.Matches);

    // Runner exports are written atomically on completion, including scheduled
    // runs that took place while the desktop app was closed. They contain
    // per-item outcomes, but cannot reconstruct the original log stream.
    private sealed record ExportedPlan(string? Category, string? Id)
    {
        public bool IsDaily => Category == "daily" || (Category is null && Id is not ("batch_puzzle" or "batch_tutorial"));
    }

    private sealed record ExportedRun(int SchemaVersion, string RunId, DateTimeOffset Started,
        DateTimeOffset Finished, string State, string? Reason, string? ScheduleId,
        Dictionary<string, DailyResult> Items, MissionSummary? MissionSummary, DailyMatch[]? Matches, ExportedPlan? Plan);

    // Journal writes the plan before the potentially large items and matches.
    // Skip large batches without deserializing the entire file for each one.
    private static bool HasDailyHeader(FileStream stream)
    {
        Span<byte> header = stackalloc byte[16384];
        if (stream.Length <= header.Length) return true;
        stream.ReadExactly(header);
        stream.Position = 0;
        var reader = new Utf8JsonReader(header, isFinalBlock: false, state: default);
        while (reader.Read())
            if (reader.CurrentDepth == 1 && reader.TokenType == JsonTokenType.PropertyName
                && reader.ValueTextEquals("plan"u8) && reader.Read())
                return JsonSerializer.Deserialize<ExportedPlan>(ref reader, DailyEvent.Json)?.IsDaily == true;
        return false;
    }

    public void RefreshHistory()
    {
        var folder = new DirectoryInfo(Path.Combine(_folder, "results"));
        if (!Idle || !folder.Exists) return;
        try
        {
            var files = folder.EnumerateFiles("*.json").OrderByDescending(file => file.LastWriteTimeUtc);
            int remaining = HistoryLimit;
            foreach (var file in files)
            {
                if (remaining == 0) break;
                var id = Path.GetFileNameWithoutExtension(file.Name);
                if (!Guid.TryParseExact(id, "N", out _) || file.Length > 2_000_000
                    || file.Attributes.HasFlag(FileAttributes.ReparsePoint)) continue;
                var previous = History.FirstOrDefault(entry => entry.RunId == id);
                if (previous is not null && previous.Started != previous.Finished) { remaining--; continue; }
                try
                {
                    using var stream = file.OpenRead();
                    if (!HasDailyHeader(stream)) continue;
                    var run = JsonSerializer.Deserialize<ExportedRun>(stream, DailyEvent.Json);
                    if (run is not { SchemaVersion: 1, Items.Count: > 0 } || run.Plan?.IsDaily == false || run.RunId != id ||
                        run.Started == default || run.Finished < run.Started || run.Finished <= _clearedAt ||
                        !ValidMatches(run.Matches) || run.MissionSummary?.Goals?.Any(g => g is null) == true ||
                        run.Items.Values.Any(item => item is not { Message: not null, State: not null })) continue;
                    if (previous is not null)
                    {
                        // A legacy daily-last entry has only a finish time.
                        History[History.IndexOf(previous)] = previous with { Started = run.Started };
                        remaining--;
                        continue;
                    }
                    var rows = run.Items.Select(pair => Row(pair.Key, pair.Value.State, pair.Value.Message,
                        pair.Value.MessageKey, pair.Value.MessageArgs)).ToArray();
                    var state = run.State switch
                    {
                        "succeeded" => Tr("status.completed"), "partial" => Tr("daily.someTasksUnconfirmed"), "cancelled" => Tr("status.cancelled"),
                        "blocked" => Tr("dailyHistory.manualCheckRequired"), "failed" => Tr("diagnosticReport.runFailed"), _ => Tr("status.partial")
                    };
                    var source = run.ScheduleId is null ? Tr("dailyHistory.localRun") : Tr("dailyHistory.scheduledRun");
                    var entry = new DailyHistoryEntry(id, run.Started, run.Finished, run.State, $"{source} · {state}",
                        run.Reason ?? "", "", rows, run.MissionSummary?.Goals ?? [], run.Matches ?? [], run.ScheduleId is not null);
                    if (!ValidEntry(entry)) continue;
                    remaining--;
                    var index = History.TakeWhile(other => other.Finished >= entry.Finished).Count();
                    if (index >= HistoryLimit) continue;
                    History.Insert(index, entry);
                    if (History.Count > HistoryLimit) History.RemoveAt(HistoryLimit);
                }
                catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
                {
                    HistoryWarning(Tr("dailyHistory.skippedUnreadableLocalRuns"));
                }
            }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            HistoryWarning(Tr("dailyHistory.couldNotReadLocalRunsFolder"));
        }
    }

    private void RestoreHistory()
    {
        // Load the last confirmed result independently. A bad archive must not hide it or prevent task selection.
        if (File.Exists(LastResult))
        {
            try
            {
                var last = JsonSerializer.Deserialize<DailyEvent>(File.ReadAllText(LastResult), DailyEvent.Json);
                if (last is not { Protocol: 1, Event: "run_finished", RunId.Length: > 0, Message.Length: > 0,
                        State: "succeeded" or "partial" or "failed" or "blocked" or "cancelled", Items: not null }
                    || last.Timestamp == default || !ValidDetails(last))
                    throw new JsonException();
                Show(last);
                if (!File.Exists(HistoryPath))
                {
                    var log = new RunLog { Started = last.Timestamp };
                    log.AddEvent(last);
                    History.Add(SnapshotEntry(log, last.Timestamp, last.State, last.DisplayMessage, true) with { LogText = "" });
                }
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
            {
                HistoryWarning(Tr("dailyHistory.couldNotReadLastResult"));
            }
        }
        if (!File.Exists(HistoryPath)) return;
        try
        {
            using var stream = File.OpenRead(HistoryPath);
            using var document = JsonDocument.Parse(stream);
            var root = document.RootElement;
            if (root.ValueKind != JsonValueKind.Object || !root.TryGetProperty("cleared_at", out var cleared)
                || cleared.ValueKind != JsonValueKind.String || !cleared.TryGetDateTimeOffset(out _clearedAt)
                || !root.TryGetProperty("entries", out var entries) || entries.ValueKind != JsonValueKind.Array)
                throw new JsonException();
            foreach (var element in entries.EnumerateArray())
            {
                try
                {
                    var entry = element.Deserialize<DailyHistoryEntry>(HistoryJson);
                    if (entry is null || !ValidEntry(entry)) throw new JsonException();
                    // Old archives could cache imported batch results without a plan.
                    if (entry.LogText.Length == 0 && entry.Results.Length > 0 && entry.Results.All(row =>
                        (row.ItemId ?? row.Label).StartsWith("puzzle_", StringComparison.Ordinal)
                        || (row.ItemId ?? row.Label).StartsWith("tutorial_", StringComparison.Ordinal))) continue;
                    var rows = entry.Results.Select(row => Row(row.ItemId ?? "", row.ResultState,
                        row.Message, row.MessageKey, row.MessageArgs, string.IsNullOrEmpty(row.ItemId) ? row.Label : null)).ToArray();
                    var summary = entry.Summary;
                    if (entry.MissionCounts is { } counts)
                        summary = $"{VerifiedCount(rows)} · {MissionText(counts)}";
                    else if (entry.LogText.Length > 0 && entry.Goals.Length == 0)
                        summary = VerifiedCount(rows);
                    History.Add(entry with { Results = rows, Status = RestoredStatus(entry), Summary = summary });
                    if (History.Count == HistoryLimit) break;
                }
                catch (JsonException) { HistoryWarning(Tr("dailyHistory.skippedInvalidHistoryEntries")); }
            }
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
        {
            HistoryWarning(Tr("dailyHistory.cannotReadHistoryDailyRunsStill"));
        }
    }

    private void HistoryWarning(string warning)
    {
        if (!Hint.Contains(warning, StringComparison.Ordinal)) Hint += warning;
    }

    private void WriteResult<T>(string path, T data, JsonSerializerOptions options)
    {
        Directory.CreateDirectory(_folder);
        var temp = Path.Combine(_folder, $"{Guid.NewGuid():N}.tmp");
        try
        {
            using (var stream = File.Create(temp)) JsonSerializer.Serialize(stream, data, options);
            File.Move(temp, path, true);
        }
        finally { File.Delete(temp); }
    }
}
