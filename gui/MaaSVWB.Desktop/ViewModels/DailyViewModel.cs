using System.Collections.ObjectModel;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed record DailyRow(string Label, string Status, string Message, string? ItemId = null, string? State = null,
    string? MessageKey = null, string[]? MessageArgs = null)
{
    public string DisplayMessage => RenderMessage(Message, MessageKey, MessageArgs);

    // Only archives written before state codes were stored need this mapping.
    [System.Text.Json.Serialization.JsonIgnore]
    public string ResultState => State ?? Status switch
    {
        "等待" => "pending", "执行中" => "running", "未确认" => "partial", "已核实" => "succeeded",
        "需人工" => "blocked", "失败" => "failed", "已停止" => "cancelled", "未执行" => "skipped",
        _ => "unknown"
    };

    public string Tone => ResultState switch
    {
        "succeeded" or "running" => "accent", "partial" or "blocked" => "warning",
        "failed" => "error", _ => "muted"
    };
}

public sealed partial class DailyViewModel : ViewModelBase
{
    private readonly Func<DailyQueue, Task> _start;
    private readonly string _folder;
    private bool _changing = true;
    private bool _idle = true;
    private string _hint = "";
    private string _heading = Tr("daily.waitingRun");
    private string _summary = Tr("daily.notScanned");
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
    private MissionSummary? _missionCounts;
    public string Summary { get => _summary; private set => SetProperty(ref _summary, value); }
    public bool Idle { get => _idle; set => SetProperty(ref _idle, value); }
    public bool HasSelection => Items.Any(i => i.Enabled) && !HasEmptyGroup;
    public bool RestoredList { get; }
    public bool HasEmptyGroup => Items.Any(i => i.Enabled && !i.HasOptions);
    public bool MixedOrder => !BuildQueue().Tasks.SequenceEqual(Items.Where(i => i.Enabled).SelectMany(SelectedIds));
    public string CountText => Tr("daily.selected", Items.Count(i => i.Enabled), Items.Count(i => i.Available));
    public string? StrategyLabel => _strategy?.Label;
    public string MissionOptions => Tr("daily.upMatchesMin", StrategyLabel, MaxMatches, RunMinutes);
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
    public string DeckSummary => string.IsNullOrWhiteSpace(DeckName) ? Tr("dungeon.autoSelect") :
        $"{(DeckFormatIndex == 1 ? Tr("deck.ranked") : Tr("hub.unlimited"))} · {DeckName.Trim()}";
    public int RunMinutes
    {
        get => _runMinutes;
        set { if (TimeLimits.Contains(value) && SetProperty(ref _runMinutes, value)) SelectionChanged(); }
    }

    private readonly Func<string> _gameLocale;

    public DailyViewModel(string root, Func<DailyQueue, Task> start, RelayCommand stop,
        string? folder = null, RunnerPlatform platform = RunnerPlatform.Android, Func<ScheduleTarget>? target = null,
        WindowsStartupViewModel? startup = null, Action<int>? switchPlatform = null, Action? saveStartup = null,
        Func<string>? gameLocale = null)
    {
        _start = start;
        _gameLocale = gameLocale ?? (() => Languages.Default);
        Platform = platform;
        var windowsHd = !Android;
        _resolution = windowsHd ? DailyQueue.HdDefault : Resolutions[0];
        _specifyResolution = windowsHd;
        var startupPlatform = Android ? RunnerPlatform.Windows : Platform;
        Startup = startup ?? new WindowsStartupViewModel(new FrontendSettings(), startupPlatform);
        if (Startup.Platform != startupPlatform) throw new ArgumentException(Tr("daily.startupSettingsDoNotMatchClient"));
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
                    Hint = Tr("daily.couldNotLoadDailyListSelect");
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
                ? Tr("daily.cannotReadAutomationTasksJsonCheck", root)
                : Tr("daily.couldNotLoadSchedulesDailyRuns");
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
            "random_then_win" => new DailyRefresh("random_then_win", Tr("daily.legacyRankedFirstThenUnstartedWin")),
            "random_then_low" => new DailyRefresh("random_then_low", Tr("daily.legacyRankedFirstThenUnstartedGold")),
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
            Hint = Tr("daily.couldNotSaveDailyListPrevious");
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
            Hint = Tr("daily.fillBothMumuPathInstanceId");
            return;
        }
        if (!queue.Valid(!Android) || queue.Tasks.Length == 0)
        {
            Hint = Tr("daily.selectLeastOneDailyTask");
            return;
        }
        _progress = new();
        GameClosed = false;
        lock (_logGate) _capture = new();
        Results.Clear();
        Goals.Clear();
        Matches.Clear();
        Heading = Tr("daily.connecting");
        _missionCounts = null;
        Summary = Tr("daily.notScanned");
        foreach (var id in queue.Tasks) Results.Add(Row(id, "pending", ""));
        try { await _start(queue); }
        catch (Exception error)
        {
            RecordLog(Tr("log.errorLine", error.Message));
            End(-1, error is OperationCanceledException);
        }
    }

    public bool GameClosed { get; private set; }
    public bool CanExitAfterRun(int code, bool stopped) => !stopped && GameClosed && code == 0 &&
        _progress.MatchesExit(code) && _progress.Final?.State == "succeeded";

    public bool Apply(DailyEvent update)
    {
        var accepted = (update.Platform is null || update.Platform == Platform.CliValue())
            && (update.GameLocale ?? Languages.Default) == _gameLocale()
            && ValidDetails(update) && _progress.Accept(update);
        lock (_logGate) _capture?.AddEvent(update, accepted);
        if (accepted && update.Event == "game_closed") GameClosed = true;
        if (accepted) Show(update);
        return accepted;
    }

    private string Label(string id) => _options.GetValueOrDefault(id)?.Task.Label ?? id;

    private DailyRow Row(string id, string? state, string message, string? messageKey = null,
        string[]? messageArgs = null, string? legacyLabel = null) =>
        new(legacyLabel ?? Label(id), state switch
        {
            "pending" => Tr("status.pending"), "running" => Tr("status.running"), "partial" => Tr("status.partial"), "succeeded" => Tr("status.succeeded"),
            "blocked" => Tr("status.blocked"), "failed" => Tr("status.failed"), "cancelled" => Tr("status.cancelled"),
            "skipped" => Tr("status.skipped"), _ => Tr("status.unknown")
        }, message, id, state ?? "unknown", messageKey, messageArgs);

    private void Show(DailyEvent update)
    {
        if (update.Event == "run_started") Heading = Tr("daily.running");
        if (update.Event is "window_state" or "game_closed" or "match_started" or "match_finished" or "missions_rechecked")
            Heading = update.DisplayMessage;
        if (update.ItemId is { } itemId)
        {
            var row = Results.FirstOrDefault(i => i.ItemId == itemId);
            if (row is not null)
                Results[Results.IndexOf(row)] = update.State == "running" ? Row(itemId, update.State, "")
                    : Row(itemId, update.State, update.Message, update.MessageKey, update.MessageArgs);
        }
        if (update.MissionSummary is { Total: > 0, Goals: not null } missions)
        {
            _missionCounts = missions with { Goals = null };
            Summary = MissionText(missions);
            Goals.Clear();
            foreach (var goal in missions.Goals)
                Goals.Add(goal with { Number = Goals.Count + 1 });
        }
        if (update is { Event: "run_finished", Items: not null })
        {
            Heading = $"{update.Timestamp.ToLocalTime():MM-dd HH:mm}   {update.DisplayMessage}";
            Matches.Clear();
            foreach (var match in update.Matches ?? []) Matches.Add(match);
            Results.Clear();
            foreach (var (id, result) in update.Items)
                Results.Add(Row(id, result.State, result.Message, result.MessageKey, result.MessageArgs));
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
                if (Results[i].ResultState is "running" or "pending")
                    Results[i] = Row(Results[i].ItemId!, "partial", Results[i].Message);
        }
        else
        {
            try
            {
                WriteResult(LastResult, final, DailyEvent.Json);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
            {
                Hint = Tr("daily.couldNotSaveResultDesktopApp");
            }
        }
        FinishHistory(code, stopped, status);
        return status;
    }
}
