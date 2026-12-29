using System.Collections.ObjectModel;
using System.Collections.Specialized;
using System.Text;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed record ActivityLine(string Time, string Message, string Tone)
{
    public DateTimeOffset Timestamp { get; init; }
    // Reuse the time in archived lines and the desktop's start marker.
    public static ActivityLine Parse(string line, DateTimeOffset time)
    {
        var clock = time == default ? "" : time.ToString("HH:mm:ss");
        if (line.Length >= 10 && line[0] == '[' && line[3] == ':' && line[6] == ':' && line[9] == ']')
        {
            clock = line[1..9];
            line = line[10..].TrimStart();
        }
        var state = line.StartsWith("[状态] ", StringComparison.Ordinal);
        if (state) line = line[5..];
        var tone = line.StartsWith("[错误]") || line.Contains("失败") ? "error"
            : line.StartsWith("[警告]") || line.Contains("未确认") || line.Contains("未知") || line.Contains("跳过") || line.Contains("需要人工") ? "warning"
            : line.Contains("已完成") || line.Contains("正常结束") || line.Contains("测试通过") ? "success"
            : state || line.StartsWith("开始任务") ? "accent" : "normal";
        return new(clock, line, tone) { Timestamp = time };
    }
}

public sealed record ActivityRun(DailyHistoryEntry Entry)
{
    public string Time => $"{Entry.Started.ToLocalTime():HH:mm:ss} – {Entry.Finished.ToLocalTime():HH:mm:ss}";
    private TimeSpan Elapsed => Entry.Finished - Entry.Started;
    public string Duration => Elapsed > TimeSpan.Zero ? $"{(int)Elapsed.TotalMinutes}:{Elapsed.Seconds:00}" : "—";
    public string Count => $"{Entry.Results.Count(r => r.Status == "已核实")}/{Entry.Results.Length}";
    public string Tone => Entry.State switch
    {
        "succeeded" => "success", "failed" => "error", "cancelled" => "muted", _ => "warning"
    };
    public string Mark => Entry.State switch
    {
        "succeeded" => "M4.5,8 L7,10.5 L11.5,5.5",
        "failed" => "M5.5,5.5 L10.5,10.5 M10.5,5.5 L5.5,10.5",
        "cancelled" => "M6,6 H10 V10 H6 Z",
        _ => "M8,4.5 V8.5 M8,11 V11.5"
    };
}

public sealed record ActivityDay(string Date, ActivityRun[] Runs);

public sealed class ActivityViewModel : ViewModelBase
{
    private readonly string? _projectRoot;
    public DailyViewModel Daily { get; private set; }
    internal (string Category, string State)? LastRequest { get; set; }
    internal HdrCheck LastHdr { get; set; }
    public ObservableCollection<ActivityLine> Lines { get; } = [];
    private int _logLimit = 2000;
    public int LogLimit
    {
        get => _logLimit;
        set
        {
            _logLimit = Math.Clamp(value, 1, 10000);
            while (Lines.Count > _logLimit) Lines.RemoveAt(0);
        }
    }
    public ActivityDay[] Days => Daily.History.GroupBy(entry => entry.Started.LocalDateTime.Date)
        .Select(day => new ActivityDay(day.Key.ToString("yyyy-MM-dd"),
            day.Select(entry => new ActivityRun(entry)).ToArray())).ToArray();

    public ActivityViewModel(DailyViewModel daily, string? projectRoot = null)
    {
        _projectRoot = projectRoot;
        Daily = daily;
        Daily.History.CollectionChanged += HistoryChanged;
        Lines.CollectionChanged += (_, _) =>
        {
            if (Lines.Count <= 1) OnPropertyChanged(nameof(CanExport));
        };
    }

    public void ChangePlatform(DailyViewModel daily)
    {
        Daily.History.CollectionChanged -= HistoryChanged;
        LastRequest = null;
        LastHdr = HdrCheck.Unknown;
        Daily = daily;
        Daily.History.CollectionChanged += HistoryChanged;
        Lines.Clear();
        Selected = null;
        ShowReport = false;
        Notice = "";
        OnPropertyChanged(nameof(Daily));
        OnPropertyChanged(nameof(Days));
    }

    private void HistoryChanged(object? sender, NotifyCollectionChangedEventArgs args)
    {
        if (Selected is not null && !Daily.History.Contains(Selected.Entry)) Selected = null;
        OnPropertyChanged(nameof(Days));
    }

    public void Append(DateTimeOffset at, string text)
    {
        if (string.IsNullOrWhiteSpace(text)) return;
        if (Lines.Count >= LogLimit) Lines.RemoveAt(0);
        Lines.Add(ActivityLine.Parse(text, at));
    }

    private bool _expanded = true, _browsingHistory, _exporting;
    private bool _showReport;
    public bool ShowReport { get => _showReport; set => SetProperty(ref _showReport, value); }
    public bool Expanded { get => _expanded; set => SetProperty(ref _expanded, value); }
    public bool BrowsingHistory
    {
        get => _browsingHistory;
        set
        {
            if (!SetProperty(ref _browsingHistory, value)) return;
            Notice = "";
            OnPropertyChanged(nameof(CanExport));
        }
    }
    public bool Exporting
    {
        get => _exporting;
        set { if (SetProperty(ref _exporting, value)) OnPropertyChanged(nameof(CanExport)); }
    }
    public bool CanExport => !Exporting && (BrowsingHistory ? HasSelection : Lines.Count > 0);
    private string _notice = "";
    public string Notice { get => _notice; set => SetProperty(ref _notice, value); }
    private ActivityRun? _selected;
    public ActivityRun? Selected
    {
        get => _selected;
        set
        {
            if (!SetProperty(ref _selected, value)) return;
            Notice = "";
            OnPropertyChanged(nameof(HasSelection));
            OnPropertyChanged(nameof(ArchivedLines));
            OnPropertyChanged(nameof(CanExport));
        }
    }
    public bool HasSelection => Selected is not null;
    internal (string Category, string? State) ReportTask()
    {
        if (BrowsingHistory && Selected is { } selected)
            return (selected.Entry.Scheduled ? "scheduled" : "daily", selected.Entry.State);
        if (LastRequest is { } request) return request;
        var latest = Daily.History.FirstOrDefault();
        return latest is null ? ("unknown", null) : (latest.Scheduled ? "scheduled" : "daily", latest.State);
    }

    public ActivityLine[] ArchivedLines => Selected?.Entry.LogText.Split('\n', StringSplitOptions.RemoveEmptyEntries)
        .Select(line => ActivityLine.Parse(line.TrimEnd('\r'), default)).ToArray() ?? [];

    // Capture both the visible text and its time range before the file picker opens.
    public DiagnosticExport? CaptureExport()
    {
        if (!CanExport) return null;
        if (!BrowsingHistory)
        {
            var text = string.Join(Environment.NewLine, Lines.Select(line => $"[{line.Time}] {line.Message}"));
            var probe = Lines.LastOrDefault(line => line.Message.StartsWith("截图已保存: ", StringComparison.Ordinal));
            return new(_projectRoot, Daily.Android, Lines[0].Timestamp,
                Daily.Idle ? Lines[^1].Timestamp : DateTimeOffset.Now, text, probe?.Timestamp, Daily.Steam);
        }
        var entry = Selected!.Entry;
        var report = new StringBuilder()
            .AppendLine($"{entry.Started.ToLocalTime():yyyy-MM-dd HH:mm:ss} – {entry.Finished.ToLocalTime():yyyy-MM-dd HH:mm:ss}")
            .AppendLine(entry.Status).AppendLine(entry.Summary);
        foreach (var row in entry.Results) report.AppendLine($"{row.Label} · {row.Status}  {row.Message}");
        foreach (var goal in entry.Goals) report.AppendLine($"{goal.Title} · {goal.Status}");
        foreach (var match in entry.Matches) report.AppendLine(match.Title).AppendLine(match.Details);
        report.AppendLine().AppendLine("运行日志")
            .AppendLine(string.IsNullOrWhiteSpace(entry.LogText) ? "该次运行仅保存了结果，没有逐行日志。" : entry.LogText);
        return new(_projectRoot, Daily.Android, entry.Started, entry.Finished, report.ToString(), Steam: Daily.Steam);
    }
}
