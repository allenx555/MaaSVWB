using System.Collections.ObjectModel;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class ScheduleDay(int number) : ViewModelBase
{
    private bool _active = true;
    public int Number { get; } = number;
    public string Label => "一二三四五六日"[Number - 1].ToString();
    public bool Active { get => _active; set => SetProperty(ref _active, value); }
}

public sealed class ScheduleViewModel : ViewModelBase
{
    public sealed record ScheduleRow(string Title, string Summary, string Target, bool Enabled,
        RelayCommand Edit, AsyncCommand Toggle);
    public sealed record ScheduleTime(string Label, RelayCommand Remove);

    private readonly string _directory;
    private readonly Func<ScheduleTarget> _target;
    private readonly DailyViewModel _owner;
    private readonly SortedSet<int> _times = [];
    private DailySchedule? _selected;
    private bool _idle = true, _editing, _confirmDelete, _useCurrent, _notifyResult, _useEmulator;
    private int _retryCount, _retryDelayMinutes = 3;
    private int? _offset = 480, _grace = 60;
    private TimeSpan? _time;
    private string _name = "", _lastResult = "", _status = "";

    public ObservableCollection<DailySchedule> Plans { get; } = [];
    private string _pathWarning = "";
    private int _checkId;
    public string PathWarning
    {
        get => _pathWarning;
        private set { if (SetProperty(ref _pathWarning, value)) OnPropertyChanged(nameof(HasPathWarning)); }
    }
    public bool HasPathWarning => PathWarning.Length > 0;

    public async Task CheckPathsAsync()
    {
        int request = ++_checkId;
        var enabled = Plans.Where(p => p.Enabled).ToArray();
        if (enabled.Length == 0) { PathWarning = ""; return; }
        try
        {
            var target = _target();
            var warning = await Task.Run(() => SchedulePathCheck.Inspect(enabled, target));
            if (request == _checkId) PathWarning = warning;
        }
        catch (Exception)
        {
            if (request == _checkId) PathWarning = "未能核对 Windows 计划运行路径，请检查任务计划程序和当前项目目录。";
        }
    }
    public IEnumerable<ScheduleRow> Rows => Plans.OrderBy(p => p.Times().Min()).Select(plan => new ScheduleRow(
        string.IsNullOrWhiteSpace(plan.Name) ? "日常计划" : plan.Name,
        $"{Repeat(plan.Weekdays)} · {string.Join("、", plan.Times().Order().Select(Clock))}",
        $"{Zone(plan.UtcOffsetMinutes)} · {Describe(plan)}", plan.Enabled,
        new RelayCommand(() => Selected = plan), new AsyncCommand(() => Apply(Action.Toggle, plan))));
    public int EnabledCount => Plans.Count(plan => plan.Enabled);
    public string CountText => $"已启用 {EnabledCount} / {Plans.Count}";
    public ScheduleDay[] Weekdays { get; } = Enumerable.Range(1, 7).Select(d => new ScheduleDay(d)).ToArray();
    public IEnumerable<ScheduleTime> Times => _times.Select(t => new ScheduleTime(Clock(t), new RelayCommand(() =>
    {
        _times.Remove(t);
        OnPropertyChanged(nameof(Times));
    })));
    public AsyncCommand Save { get; }
    public AsyncCommand Disable { get; }
    public AsyncCommand Delete { get; }
    public RelayCommand New { get; }
    public RelayCommand Cancel { get; }
    public RelayCommand AskDelete { get; }
    public RelayCommand Keep { get; }
    public RelayCommand Load { get; }
    public RelayCommand Refresh { get; }
    public RelayCommand Daily { get; }
    public RelayCommand Workdays { get; }
    public RelayCommand Weekend { get; }
    public RelayCommand AddTime { get; }
    public int[] RetryCounts { get; } = [0, 1, 2];
    public int[] RetryDelays { get; } = Enumerable.Range(1, 10).ToArray();
    public bool NotifyResult { get => _notifyResult; set => SetProperty(ref _notifyResult, value); }
    public int RetryCount { get => _retryCount; set => SetProperty(ref _retryCount, value); }
    public int RetryDelayMinutes { get => _retryDelayMinutes; set => SetProperty(ref _retryDelayMinutes, value); }
    public bool UseCurrent
    {
        get => _useCurrent;
        set
        {
            if (!SetProperty(ref _useCurrent, value)) return;
            UseEmulator = false;
            OnPropertyChanged(nameof(CanAddEmulator));
        }
    }
    public bool UseEmulator { get => _useEmulator; set => SetProperty(ref _useEmulator, value); }
    public bool CanAddEmulator => (!Existing || UseCurrent) && _owner.StartEmulator;
    public string EmulatorHint => (_owner.EmulatorIndex is { } index
        ? $"允许本计划在连接失败时启动 MuMu 实例 {index}"
        : "允许本计划在连接失败时自动检测并启动对应的 MuMu 实例")
        + (_owner.CloseEmulator ? "，成功后仅关闭本轮启动的实例" : "");
    public string LastResult { get => _lastResult; private set => SetProperty(ref _lastResult, value); }
    public string Name { get => _name; set => SetProperty(ref _name, value); }
    public TimeSpan? Time { get => _time; set => SetProperty(ref _time, value); }
    public int? Offset
    {
        get => _offset;
        set { if (SetProperty(ref _offset, value)) OnPropertyChanged(nameof(TimeZoneText)); }
    }
    public int? Grace { get => _grace; set => SetProperty(ref _grace, value); }
    public string TimeZoneText => Offset is int value ? Zone(value) : "请选择时差";
    public string Status { get => _status; private set => SetProperty(ref _status, value); }
    public bool Idle { get => _idle; private set => SetProperty(ref _idle, value); }
    public bool Editing { get => _editing; private set => SetProperty(ref _editing, value); }
    public bool ConfirmDelete
    {
        get => _confirmDelete;
        private set { if (SetProperty(ref _confirmDelete, value)) Delete.RaiseCanExecuteChanged(); }
    }
    public bool Existing => Selected is not null;
    public bool CanLoad => Selected?.Queue is not null;
    public string SaveText => Existing ? "保存更改" : "保存并启用";
    public string SnapshotText => Selected is { } plan
        ? $"{(plan.Enabled ? "" : "已停用 · ")}{Describe(plan)}"
        : "保存当前勾选顺序、选项和设备。";
    public DailySchedule? Selected
    {
        get => _selected;
        set
        {
            _selected = value;
            Name = value?.Name ?? $"计划 {Plans.Count + 1}";
            _times.Clear();
            if (value is not null) _times.UnionWith(value.Times());
            Time = value is null ? TimeSpan.FromHours(9) : null;
            foreach (var day in Weekdays) day.Active = value?.Weekdays.Contains(day.Number) ?? true;
            Offset = value?.UtcOffsetMinutes ?? 480;
            Grace = value?.CatchUpMinutes ?? 60;
            NotifyResult = value?.NotifyResult ?? false;
            RetryCount = value?.RetryCount ?? 0;
            RetryDelayMinutes = value?.RetryDelayMinutes ?? 3;
            UseCurrent = false;
            UseEmulator = false;
            Status = "";
            ConfirmDelete = false;
            Editing = true;
            ReadResult();
            OnPropertyChanged();
            OnPropertyChanged(nameof(Existing));
            OnPropertyChanged(nameof(CanLoad));
            OnPropertyChanged(nameof(SaveText));
            OnPropertyChanged(nameof(SnapshotText));
            OnPropertyChanged(nameof(CanAddEmulator));
            OnPropertyChanged(nameof(EmulatorHint));
            OnPropertyChanged(nameof(Times));
        }
    }

    public ScheduleViewModel(string folder, Func<ScheduleTarget> target, DailyViewModel owner)
    {
        _directory = Path.Combine(folder, "schedules");
        _target = target;
        _owner = owner;
        owner.PropertyChanged += (_, change) =>
        {
            if (change.PropertyName is nameof(DailyViewModel.StartEmulator) or nameof(DailyViewModel.EmulatorIndex)
                or nameof(DailyViewModel.EmulatorCli) or nameof(DailyViewModel.CloseEmulator))
            {
                UseEmulator = false;
                OnPropertyChanged(nameof(CanAddEmulator));
                OnPropertyChanged(nameof(EmulatorHint));
            }
        };
        Save = new AsyncCommand(() => Apply(Action.Save, Selected));
        Disable = new AsyncCommand(() => Apply(Action.Disable, Selected));
        Delete = new AsyncCommand(() => Apply(Action.Delete, Selected), () => ConfirmDelete);
        AskDelete = new RelayCommand(() => ConfirmDelete = Existing);
        Keep = new RelayCommand(() => ConfirmDelete = false);
        Refresh = new RelayCommand(ReadResult);
        New = new RelayCommand(() => Selected = null);
        Cancel = new RelayCommand(() => { Editing = false; Status = ""; });
        Daily = new RelayCommand(() =>
        {
            var all = Weekdays.All(day => day.Active);
            foreach (var day in Weekdays) day.Active = !all;
        });
        Workdays = new RelayCommand(() => { foreach (var day in Weekdays) day.Active = day.Number <= 5; });
        Weekend = new RelayCommand(() => { foreach (var day in Weekdays) day.Active = day.Number > 5; });
        AddTime = new RelayCommand(() =>
        {
            if (Time is not { } time) { Status = "请先选择执行时间。"; return; }
            if (_times.Count == DailySchedule.MaxTimes) { Status = "每条计划最多添加 12 个时刻。"; return; }
            if (!_times.Add((int)time.TotalMinutes)) { Status = "这个时刻已经添加。"; return; }
            Time = null;
            Status = "";
            OnPropertyChanged(nameof(Times));
        });
        Load = new RelayCommand(() =>
        {
            Status = Selected?.Queue is not { } queue ? "旧计划没有保存任务列表。"
                : _owner.LoadQueue(queue) ? "已将计划的勾选顺序和选项载入日常列表。" : "计划包含不支持的任务或选项。";
        });
        if (!Directory.Exists(_directory)) return;
        foreach (var file in Directory.EnumerateFiles(_directory, "schedule_*.json").Order())
        {
            try
            {
                var plan = JsonSerializer.Deserialize<DailySchedule>(File.ReadAllText(file), DailyEvent.Json);
                if (plan is not null && plan.Valid() && plan.Id == Path.GetFileNameWithoutExtension(file))
                    Plans.Add(plan);
                else Status = "部分计划内容无效，已跳过。";
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
            {
                Status = "部分计划读取失败。";
            }
        }
    }

    private static string Clock(int minute) => $"{minute / 60:00}:{minute % 60:00}";
    private static string Zone(int minutes) => $"UTC{(minutes >= 0 ? "+" : "-")}{Clock(Math.Abs(minutes))}";
    private static string TaskCount(DailyQueue? queue)
    {
        if (queue is null) return "旧计划";
        var count = queue.Tasks.Where(id => !DailyItem.IsRetired(id)).Select(DailyItem.GroupId).Distinct().Count();
        return count == 0 ? "任务已移除，请更新列表" : $"{count} 项";
    }

    private static string Describe(DailySchedule plan) =>
        $"{TaskCount(plan.Queue)} · {plan.Serial}"
        + (plan.Queue?.Emulator is { } vm ? (vm.AutoDetect ? " · 自动检测 MuMu" : $" · 启动 MuMu {vm.Index}")
            + (vm.Close ? " · 仅关新实例" : "") : "")
        + (plan.Queue?.Resolution is { } size ? $" · 分辨率不支持时改为 {size}" : "")
        + (plan.Queue?.CloseGame == true ? " · 关闭游戏" : "")
        + (plan.Queue?.RestoreResolution == true ? " · 恢复分辨率" : "");
    private static string Repeat(int[] days) => days.Order().ToArray() switch
    {
        { Length: 7 } => "每天",
        [1, 2, 3, 4, 5] => "工作日",
        [6, 7] => "周末",
        var sorted => "周" + string.Join("、", sorted.Select(d => "一二三四五六日"[d - 1]))
    };

    private sealed record Result(DateTimeOffset Finished, string Summary);

    private void ReadResult()
    {
        LastResult = "";
        if (Selected is not { } plan || !plan.Valid()) return;
        var file = Path.Combine(Path.GetDirectoryName(_directory)!, "schedule-results", plan.Id + ".json");
        try
        {
            var result = File.Exists(file)
                ? JsonSerializer.Deserialize<Result>(File.ReadAllText(file), DailyEvent.Json) : null;
            LastResult = result is { Summary.Length: > 0 } && result.Finished != default
                ? $"上次执行 {result.Finished.ToLocalTime():MM-dd HH:mm}（本机时间）\n{result.Summary}"
                : "该计划还没有执行摘要。";
        }
        catch (Exception error) when (error is IOException or JsonException or UnauthorizedAccessException)
        {
            LastResult = "未能读取上次执行摘要。";
        }
    }

    public DailySchedule BuildPlan(ScheduleTarget target)
    {
        var days = Weekdays.Where(day => day.Active).Select(day => day.Number).ToArray();
        if (days.Length == 0) throw new InvalidOperationException("请至少选择一天。");
        var times = new SortedSet<int>(_times);
        if (Time is { } time) times.Add((int)time.TotalMinutes);
        if (times.Count is 0 or > DailySchedule.MaxTimes)
            throw new InvalidOperationException("请设置 1 到 12 个执行时刻。");
        if (Offset is not int offset || Grace is not int grace)
            throw new InvalidOperationException("请检查高级选项中的时差和补跑窗口。");
        if (RetryCount > 0 && grace < RetryDelayMinutes)
            throw new InvalidOperationException("补跑窗口需至少覆盖一次重试间隔。");
        var prior = Selected;
        var replace = prior is null || UseCurrent;
        var queue = replace ? _owner.Snapshot() : prior!.Queue;
        if (replace && queue?.Emulator is { } emulator)
        {
            if (!UseEmulator) queue = queue with { Emulator = null };
            else if (!emulator.Valid() || !AndroidEmulator.ValidSerial(target.Serial))
                throw new InvalidOperationException("请核对 MuMu 路径、实例编号和设备序列号（127.0.0.1:端口）。");
        }
        if (replace && (queue is null || !queue.Valid() || queue.Tasks.Length == 0))
            throw new InvalidOperationException("请先勾选日常任务。");
        if (replace && string.IsNullOrWhiteSpace(target.Serial))
            throw new InvalidOperationException("请先选择模拟器设备。");
        var adb = replace ? target.Adb : prior!.Adb;
        // A manually selected MuMu installation supplies its own adb.exe.
        if (replace && adb == "adb" && queue?.Emulator is { AutoDetect: false }) adb = "";
        var plan = new DailySchedule(prior?.Id ?? $"schedule_{Guid.NewGuid():N}", replace ? "queue" : prior!.Preset,
            replace ? target.Serial : prior!.Serial, adb, times.Min / 60, times.Min % 60,
            days, offset, grace, Enabled: prior?.Enabled ?? true, Queue: queue, NotifyResult: NotifyResult,
            RetryCount: RetryCount, RetryDelayMinutes: RetryDelayMinutes, Name: Name?.Trim() ?? "",
            ExtraTimes: times.Count > 1 ? times.Skip(1).ToArray() : null);
        return plan.Valid() ? plan : throw new InvalidOperationException("请检查计划名称、时间和高级选项。");
    }

    private enum Action { Save, Toggle, Disable, Delete }

    private async Task Apply(Action action, DailySchedule? old)
    {
        if (!Idle || (old is null && action != Action.Save)) return;
        Idle = false;
        try
        {
            if (action == Action.Delete)
            {
                var result = await DailyScheduler.DeleteAsync(_directory, old!.Id);
                if (result.Deleted) Plans.Remove(old);
                else if (result.Plan is { } disabled && disabled.Valid()) Plans[Plans.IndexOf(old)] = disabled;
                Status = result.Message;
            }
            else if (action == Action.Disable || (action == Action.Toggle && old!.Enabled))
            {
                var result = await DailyScheduler.DisableAsync(_directory, old!.Id);
                if (result.LocalDisabled)
                    Plans[Plans.IndexOf(old)] = result.Plan is { } disabled && disabled.Valid()
                        ? disabled : old with { Enabled = false };
                Status = result.Message;
            }
            else
            {
                var target = _target();
                var plan = action == Action.Toggle ? old! with { Enabled = true } : BuildPlan(target);
                await DailyScheduler.SaveAsync(_directory, plan, target);
                if (old is null) Plans.Add(plan);
                else Plans[Plans.IndexOf(old)] = plan;
                Status = plan.Enabled ? "已保存并启用计划。" : "已保存更改，计划仍处于停用状态。";
            }
            ConfirmDelete = false;
            Editing = false;
        }
        catch (Exception error) { Status = error.Message; }
        finally
        {
            Idle = true;
            OnPropertyChanged(nameof(Rows));
            OnPropertyChanged(nameof(EnabledCount));
            OnPropertyChanged(nameof(CountText));
            _ = CheckPathsAsync();
        }
    }
}
