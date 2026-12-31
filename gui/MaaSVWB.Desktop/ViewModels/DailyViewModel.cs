using System.Collections.ObjectModel;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed record DailyRow(string Label, string Status, string Message)
{
    public string Tone => Status switch
    {
        "已核实" or "执行中" => "accent", "未确认" or "需人工" => "warning",
        "失败" => "error", _ => "muted"
    };
}

public sealed partial class DailyViewModel : ViewModelBase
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
    private int _deckFormatIndex;
    private string _deckName = DungeonDeck.DefaultName;
    private int _runMinutes = 10;
    private string[] _order = [];
    private readonly Dictionary<string, DailyOption> _options = [];
    public RunnerPlatform Platform { get; }
    public bool Android => Platform == RunnerPlatform.Android;
    public bool International => Platform.IsInternational();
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
    public bool HasSelection => Items.Any(i => i.Enabled) && !HasEmptyGroup;
    public bool RestoredList { get; }
    public bool HasEmptyGroup => Items.Any(i => i.Enabled && !i.HasOptions);
    public bool MixedOrder => !BuildQueue().Tasks.SequenceEqual(Items.Where(i => i.Enabled).SelectMany(SelectedIds));
    public string CountText => $"已勾选 {Items.Count(i => i.Enabled)} / {Items.Count(i => i.Available)}";
    public string? StrategyLabel => _strategy?.Label;
    public string MissionOptions => $"{StrategyLabel} · 最多 {MaxMatches} 局 · {RunMinutes} 分钟";
    public DailyRefresh? SelectedStrategy
    {
        get => _strategy is not null && RefreshStrategies.Contains(_strategy) ? _strategy : null;
        set { if (value is not null && RefreshStrategies.Contains(value) && SetProperty(ref _strategy, value)) SelectionChanged(); }
    }
    public int MaxMatches
    {
        get => _maxMatches;
        set { if (MatchLimits.Contains(value) && SetProperty(ref _maxMatches, value)) SelectionChanged(); }
    }
    public int DeckFormatIndex
    {
        get => _deckFormatIndex;
        set { if (value is 0 or 1 && SetProperty(ref _deckFormatIndex, value)) SelectionChanged(); }
    }
    public string DeckName
    {
        get => _deckName;
        set { if (SetProperty(ref _deckName, value ?? "")) SelectionChanged(); }
    }
    public DungeonDeck PreferredDeck => new(DeckFormatIndex == 1 ? "ranked" : "unlimited", DeckName.Trim());
    public string DeckSummary => string.IsNullOrWhiteSpace(DeckName) ? "自动选牌" :
        $"{(DeckFormatIndex == 1 ? "阶位" : "无限制")} · {DeckName.Trim()}";
    public int RunMinutes
    {
        get => _runMinutes;
        set { if (TimeLimits.Contains(value) && SetProperty(ref _runMinutes, value)) SelectionChanged(); }
    }

    public DailyViewModel(string root, Func<DailyQueue, Task> start, RelayCommand stop,
        string? folder = null, RunnerPlatform platform = RunnerPlatform.Android, Func<ScheduleTarget>? target = null,
        WindowsStartupViewModel? startup = null, Action<int>? switchPlatform = null, Action? saveStartup = null)
    {
        _start = start;
        Platform = platform;
        var windowsHd = !Android;
        _resolution = windowsHd ? DailyQueue.HdDefault : Resolutions[0];
        _specifyResolution = windowsHd;
        var startupPlatform = Android ? RunnerPlatform.Windows : Platform;
        Startup = startup ?? new WindowsStartupViewModel(new FrontendSettings(), startupPlatform);
        if (Startup.Platform != startupPlatform) throw new ArgumentException("启动设置与当前客户端不匹配。");
        _closeGame = OnlyNew;
        _switchPlatform = switchPlatform;
        _saveStartup = saveStartup;
        ConfigureStartup = new RelayCommand(() => Configure(null, startup: !StartupExpanded));
        ConfigureClose = new RelayCommand(() => Configure(null, close: !CloseExpanded));
        SaveStartup = new RelayCommand(SaveLaunchSettings);
        var baseFolder = folder ?? Path.GetDirectoryName(SettingsStore.SettingsPath)!;
        _folder = Android ? baseFolder : Path.Combine(baseFolder, Platform.CliValue());
        Stop = stop;
        Start = new AsyncCommand(() => Begin(Snapshot()));
        try
        {
            var (tasks, strategies) = ProjectLocator.ReadDailyCatalog(root);
            RefreshStrategies = strategies;
            _strategy = strategies.First();
            foreach (var group in tasks.Where(t => !DailyItem.IsRetired(t.Id)).GroupBy(t => DailyItem.GroupId(t.Id)))
            {
                var row = new DailyItem(this, group.Key, group.ToArray());
                Items.Add(row);
                foreach (var option in row.Options) _options.Add(option.Task.Id, option);
            }
            _order = Items.SelectMany(i => i.Options).Select(o => o.Task.Id).ToArray();
            if (File.Exists(ListPath))
            {
                try
                {
                    var state = JsonSerializer.Deserialize<DailyListState>(File.ReadAllText(ListPath), DailyEvent.Json);
                    if (state is not { Order: not null, Queue: not null } || !LoadQueue(state.Queue, state.Order, state.InactiveOptions))
                        throw new JsonException();
                    if (windowsHd && state.OnlyNewWindow is { } onlyNew)
                    {
                        Startup.WindowsClose = onlyNew;
                        CloseGame = state.Queue.CloseGame || onlyNew;
                    }
                    if (Android && state.Queue.Emulator is null)
                    {
                        var draft = state.EmulatorDraft;
                        // Lists predating automatic detection saved an empty draft even when no VM was configured.
                        LoadEmulator(draft, state.PreferEmulator ?? (state.EditingEmulator ||
                            draft is null or { Cli: "", Index: -1 }));
                    }
                    ExitAssistant = CloseGame && state.ExitAssistant;
                    // Older lists omitted false, including when the option was disabled.
                    RestoreResolution = state.PreferredRestoreResolution;
                    if (state.Queue.Resolution is null && state.PreferredResolution is { } preferred)
                        Resolution = preferred;
                    // The executable queue omits the size in manual mode.
                    if (windowsHd && state.SpecifyOnStart) SpecifyResolution = true;
                    RestoredList = true;
                }
                catch (Exception error) when (error is IOException or JsonException or UnauthorizedAccessException)
                {
                    foreach (var item in Items) item.Enabled = false;
                    Hint = "上次日常列表读取失败，请重新勾选。";
                }
            }
            Editing = Items.FirstOrDefault(item => item.Weekly && item.Enabled);
            _changing = false;
            if (!windowsHd && target is not null)
                Schedule = new ScheduleViewModel(baseFolder, target, this);
        }
        catch (Exception error) when (error is IOException or JsonException or UnauthorizedAccessException
            or KeyNotFoundException or InvalidOperationException)
        {
            Hint = Items.Count == 0
                ? $"无法读取日常任务目录 automation_tasks.json，请检查项目目录 {root}。"
                : "定时计划读取失败，仍可使用日常任务。";
        }
        RestoreHistory();
        RefreshHistory();
    }

    private string ListPath => Path.Combine(_folder, "daily-queue.json");
    private string LastResult => Path.Combine(_folder, "daily-last.json");

    private IEnumerable<string> SelectedIds(DailyItem item) =>
        _order.Where(id => DailyItem.GroupId(id) == item.Id && _options[id].Selected);

    public DailyQueue Snapshot() => HasEmptyGroup ? BuildQueue() with { Tasks = [] } : BuildQueue();

    private DailyQueue BuildQueue()
    {
        var selected = Items.Where(i => i.Enabled).Select(i => i.Id).ToHashSet();
        var tasks = _order.Where(id => selected.Contains(DailyItem.GroupId(id)) && _options[id].Selected).ToArray();
        var close = CloseGame && (!OnlyNew || Startup.CanLaunchGame);
        var deck = PreferredDeck;
        return new(tasks, _strategy?.Id ?? "", MaxMatches, RunMinutes, Android && AutoStart,
            UseResolution ? Resolution : null, close, UseResolution && RestoreResolution,
            StartEmulator ? EmulatorOptions : null, RecoveryAttempts, ReturnHome ? "home" : "stay",
            deck.Format, deck.Name);
    }

    internal bool LoadQueue(DailyQueue queue, string[]? order = null, string[]? inactive = null, bool tasksOnly = false)
    {
        // Older HD lists allowed 1600x900. Migrate only the saved size before validating the queue.
        if (!Android && queue.Resolution == "1600x900")
            queue = queue with { Resolution = DailyQueue.HdDefault };
        // Keep old policies as placeholders until the user explicitly chooses a current option.
        var strategy = RefreshStrategies.FirstOrDefault(s => s.Id == queue.RefreshStrategy) ?? queue.RefreshStrategy switch
        {
            "random_then_win" => new DailyRefresh("random_then_win", "旧版 · 优先阶位对战，其次未开始的胜场任务"),
            "random_then_low" => new DailyRefresh("random_then_low", "旧版 · 优先阶位对战，其次未开始的 70 金币任务"),
            _ => null
        };
        if (!queue.Valid(!Android)) return false;
        // Old lists and presets include every task in the order, even unchecked ones.
        order = (order ?? queue.Tasks).Where(id => !DailyItem.IsRetired(id)).ToArray();
        var tasks = queue.Tasks.Where(id => !DailyItem.IsRetired(id)).ToArray();
        // Never substitute default actions for an old read-only selection.
        if (tasks.Length != queue.Tasks.Length) inactive ??= [];
        if ((Android && queue.Resolution is not null && !queue.AutoStart)
            || (!Android && queue.Emulator is not null)
            || strategy is null || order.Distinct().Count() != order.Length
            || tasks.Any(id => !_options.TryGetValue(id, out var option) || !option.Task.Available)
            || order.Any(id => string.IsNullOrEmpty(id) || !_options.ContainsKey(id))
            || !order.Where(tasks.Contains).SequenceEqual(tasks)) return false;
        var wasChanging = _changing;
        _changing = true;
        // A legacy list can interleave different groups. Only a manual move regroups it.
        _order = order.Concat(_order.Except(order)).ToArray();
        var groups = _order.Select(DailyItem.GroupId).Distinct().ToArray();
        for (var i = 0; i < groups.Length; i++)
        {
            var item = Items.First(row => row.Id == groups[i]);
            if (Items.IndexOf(item) != i) Items.Move(Items.IndexOf(item), i);
            var enabled = item.Options.Any(o => tasks.Contains(o.Task.Id));
            if (item.IsGroup && (enabled ? tasks : inactive) is { } chosen)
                foreach (var option in item.Options) option.Selected = chosen.Contains(option.Task.Id);
            item.Enabled = enabled;
            item.Refresh();
        }
        SetProperty(ref _strategy, strategy, nameof(SelectedStrategy));
        MaxMatches = queue.MaxMatches;
        DeckFormatIndex = queue.DeckFormat == "ranked" ? 1 : 0;
        DeckName = queue.DeckName;
        RunMinutes = queue.RunMinutes;
        RecoveryAttempts = queue.RecoveryAttempts;
        ReturnHome = queue.Finish == "home";
        if (!tasksOnly)
        {
            if (Android) AutoStart = queue.AutoStart;
            SpecifyResolution = queue.Resolution is not null;
            if (queue.Resolution is not null) Resolution = queue.Resolution;
            CloseGame = queue.CloseGame || OnlyNew;
            if (Android) LoadEmulator(queue.Emulator, queue.Emulator is not null);
            if (queue.Resolution is not null) RestoreResolution = queue.RestoreResolution;
            ExitAssistant = false;
        }
        _changing = wasChanging;
        SelectionChanged();
        return true;
    }

    internal void SelectionChanged()
    {
        if (_changing) return;
        OnPropertyChanged(nameof(HasSelection));
        OnPropertyChanged(nameof(CountText));
        OnPropertyChanged(nameof(StrategyLabel));
        OnPropertyChanged(nameof(MissionOptions));
        OnPropertyChanged(nameof(DeckSummary));
        OnPropertyChanged(nameof(HasEmptyGroup));
        OnPropertyChanged(nameof(MixedOrder));
        OnPropertyChanged(nameof(InvalidEmulator));
        OnPropertyChanged(nameof(LaunchSummary));
        foreach (var item in Items) item.Refresh();
        Hint = "";
        var inactive = Items.Where(i => i.IsGroup && !i.Enabled).SelectMany(SelectedIds).ToArray();
        // Keep an incomplete path or instance edit outside the executable queue.
        var queue = BuildQueue();
        if (InvalidEmulator) queue = queue with { Emulator = null };
        var state = new DailyListState(_order, queue, inactive, CloseGame && ExitAssistant, Resolution,
            Android ? null : OnlyNew, Android && queue.Emulator is null ? EmulatorOptions : null, InvalidEmulator,
            SpecifyOnStart: !Android && !AutoStart && SpecifyResolution,
            PreferredRestoreResolution: RestoreResolution, PreferEmulator: Android ? _preferEmulator : null);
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
        if (!Idle || from < 0 || to < 0 || to >= Items.Count || to == from) return;
        Items.Move(from, to);
        _order = Items.SelectMany(row => _order.Where(id => DailyItem.GroupId(id) == row.Id)).ToArray();
        SelectionChanged();
    }

    private async Task Begin(DailyQueue queue)
    {
        if (!Idle) return;
        if (InvalidEmulator)
        {
            Hint = "请将 MuMu 程序路径与实例编号同时留空或同时填写，等待时间为 10～300 秒。";
            return;
        }
        if (!queue.Valid(!Android) || queue.Tasks.Length == 0)
        {
            Hint = "请至少勾选一个日常任务。";
            return;
        }
        _progress = new();
        GameClosed = false;
        lock (_logGate) _capture = new();
        Results.Clear();
        Goals.Clear();
        Matches.Clear();
        Heading = "正在连接设备…";
        Summary = "尚未扫描";
        foreach (var id in queue.Tasks) Results.Add(new DailyRow(Label(id), "等待", ""));
        try { await _start(queue); }
        catch (Exception error)
        {
            RecordLog($"[错误] {error.Message}");
            End(-1, error is OperationCanceledException);
        }
    }

    public bool GameClosed { get; private set; }
    public bool CanExitAfterRun(int code, bool stopped) => !stopped && GameClosed && code == 0 &&
        _progress.MatchesExit(code) && _progress.Final?.State == "succeeded";

    public bool Apply(DailyEvent update)
    {
        var accepted = (update.Platform is null || update.Platform == Platform.CliValue())
            && ValidDetails(update) && _progress.Accept(update);
        lock (_logGate) _capture?.AddEvent(update, accepted);
        if (accepted && update.Event == "game_closed") GameClosed = true;
        if (accepted) Show(update);
        return accepted;
    }

    private string Label(string id) => _options.GetValueOrDefault(id)?.Task.Label ?? id;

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
        if (update.Event is "window_state" or "game_closed" or "match_started" or "match_finished" or "missions_rechecked" or "receipt_recovered")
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

    public string End(int code, bool stopped, string? startError = null)
    {
        if (code == 3 && _progress.MatchesExit(code)) stopped = false;
        var status = startError ?? _progress.Status(code, stopped);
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
                WriteResult(LastResult, final, DailyEvent.Json);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
            {
                Hint = "本轮结果未能保存到桌面端。";
            }
        }
        FinishHistory(code, stopped, status);
        return status;
    }
}
