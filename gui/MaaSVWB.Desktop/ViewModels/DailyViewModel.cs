using System.Collections.ObjectModel;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class DailyItem : ViewModelBase
{
    private bool _enabled;
    public DailyViewModel Owner { get; }
    public bool IsMissions => Task.Id == "advance_solo_missions";
    public DailyDefinition Task { get; }
    public AsyncCommand Run { get; }
    public RelayCommand MoveUp { get; }
    public RelayCommand MoveDown { get; }
    public bool Enabled
    {
        get => _enabled;
        set
        {
            if (SetProperty(ref _enabled, value && Task.Available)) Owner.SelectionChanged();
        }
    }

    public DailyItem(DailyViewModel owner, DailyDefinition task)
    {
        Owner = owner;
        Task = task;
        Run = new AsyncCommand(() => owner.RunSingle(task), () => task.Available);
        MoveUp = new RelayCommand(() => owner.Move(this, -1), () => owner.Items.IndexOf(this) > 0);
        MoveDown = new RelayCommand(() => owner.Move(this, 1), () => owner.Items.IndexOf(this) < owner.Items.Count - 1);
    }
}

public sealed record DailyRow(string Label, string Status, string Message)
{
    public string StatusColor => Status switch
    {
        "已核实" => "#25746B", "执行中" => "#216399",
        "未确认" or "需人工" => "#97610B", "失败" => "#B63737", _ => "#647384"
    };
}

public sealed class DailyViewModel : ViewModelBase
{
    private readonly Func<DailyQueue, Task> _start;
    private readonly string _folder;
    private bool _changing = true;
    private bool _idle = true;
    private string _hint = "";
    private string _heading = "等待运行";
    private string _summary = "尚未扫描";
    private DailyRefresh? _strategy;
    private int _maxMatches = 3;
    private int _runMinutes = 30;
    private bool _autoStart;
    public bool Android { get; }
    public bool AutoStart
    {
        get => _autoStart;
        set { if (Android && SetProperty(ref _autoStart, value)) SelectionChanged(); }
    }
    private DailyProgress _progress = new();
    public ObservableCollection<DailyItem> Items { get; } = [];
    public DailyRefresh[] RefreshStrategies { get; } = [];
    public int[] MatchLimits { get; } = Enumerable.Range(1, 10).ToArray();
    public int[] TimeLimits { get; } = Enumerable.Range(1, 30).ToArray();
    public ObservableCollection<DailyRow> Results { get; } = [];
    public ObservableCollection<DailyGoal> Goals { get; } = [];
    public ObservableCollection<DailyMatch> Matches { get; } = [];
    public AsyncCommand Start { get; }
    public RelayCommand Stop { get; }
    public ScheduleViewModel? Schedule { get; }
    public bool CanSchedule => Schedule is not null;

    public string Hint
    {
        get => _hint;
        private set { if (SetProperty(ref _hint, value)) OnPropertyChanged(nameof(HasHint)); }
    }
    public bool HasHint => !string.IsNullOrEmpty(Hint);
    public string Heading { get => _heading; private set => SetProperty(ref _heading, value); }
    public string Summary { get => _summary; private set => SetProperty(ref _summary, value); }
    public bool Idle { get => _idle; set => SetProperty(ref _idle, value); }
    public bool Succeeded => _progress.MatchesExit(0);
    public bool HasSelection => Items.Any(i => i.Enabled);
    public string CountText => $"已勾选 {Items.Count(i => i.Enabled)} / {Items.Count(i => i.Task.Available)}";
    public string MissionOptions => $"{SelectedStrategy?.Label} · 最多 {MaxMatches} 局 · {RunMinutes} 分钟";
    public DailyRefresh? SelectedStrategy
    {
        get => _strategy;
        set { if (value is not null && RefreshStrategies.Contains(value) && SetProperty(ref _strategy, value)) SelectionChanged(); }
    }
    public int MaxMatches
    {
        get => _maxMatches;
        set { if (MatchLimits.Contains(value) && SetProperty(ref _maxMatches, value)) SelectionChanged(); }
    }
    public int RunMinutes
    {
        get => _runMinutes;
        set { if (TimeLimits.Contains(value) && SetProperty(ref _runMinutes, value)) SelectionChanged(); }
    }

    public DailyViewModel(string root, Func<DailyQueue, Task> start, RelayCommand stop,
        string? folder = null, bool windowsHd = false, Func<ScheduleTarget>? target = null)
    {
        _start = start;
        Android = !windowsHd;
        var baseFolder = folder ?? Path.GetDirectoryName(SettingsStore.SettingsPath)!;
        _folder = windowsHd ? Path.Combine(baseFolder, "windows") : baseFolder;
        Stop = stop;
        Start = new AsyncCommand(() => Begin(Snapshot()));
        try
        {
            var catalog = Path.Combine(root, "assets", "catalog");
            if (!Directory.Exists(catalog)) catalog = Path.Combine(root, "catalog");
            using var document = JsonDocument.Parse(File.ReadAllText(Path.Combine(catalog, "automation_tasks.json")));
            var data = document.RootElement;
            if (data.GetProperty("schema_version").GetInt32() != 1) throw new JsonException();
            RefreshStrategies = data.GetProperty("refresh_strategies").Deserialize<DailyRefresh[]>(DailyEvent.Json) ?? [];
            _strategy = RefreshStrategies.First();
            foreach (var task in data.GetProperty("tasks").Deserialize<DailyDefinition[]>(DailyEvent.Json) ?? [])
                Items.Add(new DailyItem(this, task) { Enabled = windowsHd ? task.Id == "login_rewards" : task.Enabled });
            if (File.Exists(ListPath))
            {
                try
                {
                    var state = JsonSerializer.Deserialize<DailyListState>(File.ReadAllText(ListPath), DailyEvent.Json);
                    if (state is not { Order: not null, Queue: not null } || !LoadQueue(state.Queue, state.Order))
                        throw new JsonException();
                }
                catch (Exception error) when (error is IOException or JsonException or UnauthorizedAccessException)
                {
                    foreach (var item in Items) item.Enabled = false;
                    Hint = "上次日常列表读取失败，请重新勾选。";
                }
            }
            _changing = false;
            if (!windowsHd && target is not null)
                Schedule = new ScheduleViewModel(baseFolder, target, this);
            if (File.Exists(LastResult) &&
                JsonSerializer.Deserialize<DailyEvent>(File.ReadAllText(LastResult), DailyEvent.Json) is { } last)
                Show(last);
        }
        catch (Exception error) when (error is IOException or JsonException or UnauthorizedAccessException
            or KeyNotFoundException or InvalidOperationException)
        {
            Hint = "日常配置或上次结果读取失败，请检查项目目录。";
        }
    }

    private string ListPath => Path.Combine(_folder, "daily-queue.json");
    private string LastResult => Path.Combine(_folder, "daily-last.json");

    public DailyQueue Snapshot() => new(Items.Where(i => i.Enabled).Select(i => i.Task.Id).ToArray(),
        SelectedStrategy?.Id ?? "", MaxMatches, RunMinutes, AutoStart);

    internal bool LoadQueue(DailyQueue queue, string[]? order = null)
    {
        var strategy = RefreshStrategies.FirstOrDefault(s => s.Id == queue.RefreshStrategy);
        order ??= queue.Tasks;
        if (!queue.Valid() || strategy is null || order.Distinct().Count() != order.Length
            || queue.Tasks.Any(id => Items.All(item => item.Task.Id != id || !item.Task.Available))
            || order.Any(id => Items.All(item => item.Task.Id != id))
            || !order.Where(queue.Tasks.Contains).SequenceEqual(queue.Tasks)) return false;
        var wasChanging = _changing;
        _changing = true;
        foreach (var item in Items) item.Enabled = queue.Tasks.Contains(item.Task.Id);
        for (var i = 0; i < order.Length; i++)
        {
            var item = Items.First(item => item.Task.Id == order[i]);
            if (Items.IndexOf(item) != i) Items.Move(Items.IndexOf(item), i);
        }
        SelectedStrategy = strategy;
        MaxMatches = queue.MaxMatches;
        RunMinutes = queue.RunMinutes;
        AutoStart = queue.AutoStart;
        _changing = wasChanging;
        SelectionChanged();
        return true;
    }

    internal void SelectionChanged()
    {
        if (_changing) return;
        OnPropertyChanged(nameof(HasSelection));
        OnPropertyChanged(nameof(CountText));
        OnPropertyChanged(nameof(MissionOptions));
        foreach (var item in Items)
        {
            item.MoveUp.RaiseCanExecuteChanged();
            item.MoveDown.RaiseCanExecuteChanged();
        }
        Hint = "";
        var state = new DailyListState(Items.Select(i => i.Task.Id).ToArray(), Snapshot());
        try
        {
            Directory.CreateDirectory(_folder);
            var temp = ListPath + ".tmp";
            File.WriteAllText(temp, JsonSerializer.Serialize(state, DailyEvent.Json));
            File.Move(temp, ListPath, true);
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Hint = "日常列表未能保存，下次启动可能恢复为原设置。";
        }
    }

    internal void Move(DailyItem item, int offset)
    {
        var from = Items.IndexOf(item);
        var to = from + offset;
        if (to < 0 || to >= Items.Count) return;
        Items.Move(from, to);
        SelectionChanged();
    }

    internal Task RunSingle(DailyDefinition task) =>
        task.Available ? Begin(Snapshot() with { Tasks = [task.Id] }) : Task.CompletedTask;

    private Task Begin(DailyQueue queue)
    {
        if (!Idle) return Task.CompletedTask;
        if (!queue.Valid() || queue.Tasks.Length == 0)
        {
            Hint = "请至少勾选一个日常任务。";
            return Task.CompletedTask;
        }
        _progress = new();
        Results.Clear();
        Goals.Clear();
        Matches.Clear();
        Heading = "正在连接设备…";
        Summary = "尚未扫描";
        foreach (var id in queue.Tasks) Results.Add(new DailyRow(Label(id), "等待", ""));
        return _start(queue);
    }

    public void Apply(DailyEvent update)
    {
        if (_progress.Accept(update)) Show(update);
    }

    private string Label(string id) => Items.FirstOrDefault(i => i.Task.Id == id)?.Task.Label ?? id;

    private static DailyRow Row(string label, string? state, string message) =>
        new(label, state switch
        {
            "running" => "执行中", "partial" => "未确认", "succeeded" => "已核实",
            "blocked" => "需人工", "failed" => "失败", "cancelled" => "已停止",
            "skipped" => "未执行", _ => "未知"
        }, message);

    private void Show(DailyEvent update)
    {
        if (update.Event == "run_started") Heading = "正在执行";
        if (update.Event is "window_state" or "match_started" or "match_finished" or "missions_rechecked" or "receipt_recovered")
            Heading = update.Message;
        if (update.ItemId is { } itemId)
        {
            var label = Label(itemId);
            var row = Results.FirstOrDefault(i => i.Label == label);
            if (row is not null)
                Results[Results.IndexOf(row)] = Row(label, update.State, update.State == "running" ? "" : update.Message);
        }
        if (update.MissionSummary is { Total: > 0, Goals: not null } missions)
        {
            Summary = $"完成 {missions.Complete}/{missions.Total}    未完成 {missions.Manual}    未知 {missions.Unknown}";
            Goals.Clear();
            foreach (var goal in missions.Goals)
                Goals.Add(goal with { Label = $"任务 {Goals.Count + 1}   {goal.Label}" });
        }
        if (update is { Event: "run_finished", Items: not null })
        {
            Heading = $"{update.Timestamp.ToLocalTime():MM-dd HH:mm}   {update.Message}";
            Matches.Clear();
            foreach (var match in update.Matches ?? []) Matches.Add(match);
            Results.Clear();
            foreach (var (id, result) in update.Items)
                Results.Add(Row(Label(id), result.State, result.Message));
        }
    }

    public string End(int code, bool stopped)
    {
        var status = _progress.Status(code, stopped);
        if (_progress.Final is not { } final || stopped || !_progress.MatchesExit(code))
        {
            Heading = status;
            for (int i = 0; i < Results.Count; i++)
                if (Results[i].Status is "执行中" or "等待")
                    Results[i] = Results[i] with { Status = "未确认" };
        }
        else
        {
            try
            {
                Directory.CreateDirectory(_folder);
                File.WriteAllText(LastResult, JsonSerializer.Serialize(final, DailyEvent.Json));
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException)
            {
                Hint = "本轮结果未能保存到桌面端。";
            }
        }
        return status;
    }
}
