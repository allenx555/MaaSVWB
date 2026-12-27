using System.Collections.ObjectModel;
using System.Globalization;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class ScheduleViewModel : ViewModelBase
{
    private readonly string _directory;
    private readonly Func<ScheduleTarget> _target;
    private readonly DailyViewModel _owner;
    private DailySchedule? _selected;
    private bool _idle = true;
    private bool _notifyResult;
    private int _retryCount, _retryDelayMinutes = 3;
    private string _lastResult = "";
    private string _time = "09:00", _days = "1234567", _offset = "480", _grace = "60", _status = "";
    public ObservableCollection<DailySchedule> Plans { get; } = [];
    public AsyncCommand Save { get; }
    public AsyncCommand Disable { get; }
    public RelayCommand New { get; }
    public RelayCommand Load { get; }
    public RelayCommand Refresh { get; }
    public int[] RetryCounts { get; } = [0, 1, 2];
    public int[] RetryDelays { get; } = Enumerable.Range(1, 10).ToArray();
    public bool NotifyResult { get => _notifyResult; set => SetProperty(ref _notifyResult, value); }
    public int RetryCount { get => _retryCount; set => SetProperty(ref _retryCount, value); }
    public int RetryDelayMinutes { get => _retryDelayMinutes; set => SetProperty(ref _retryDelayMinutes, value); }
    public string LastResult { get => _lastResult; private set => SetProperty(ref _lastResult, value); }
    public string Time { get => _time; set => SetProperty(ref _time, value); }
    public string Days { get => _days; set => SetProperty(ref _days, value); }
    public string Offset { get => _offset; set => SetProperty(ref _offset, value); }
    public string Grace { get => _grace; set => SetProperty(ref _grace, value); }
    public string Status { get => _status; private set => SetProperty(ref _status, value); }
    public bool Idle { get => _idle; private set => SetProperty(ref _idle, value); }
    public DailySchedule? Selected
    {
        get => _selected;
        set
        {
            if (!SetProperty(ref _selected, value)) return;
            ReadResult();
            if (value is null) return;
            Time = $"{value.Hour:00}:{value.Minute:00}";
            Days = string.Concat(value.Weekdays);
            Offset = value.UtcOffsetMinutes.ToString();
            Grace = value.CatchUpMinutes.ToString();
            NotifyResult = value.NotifyResult;
            RetryCount = value.RetryCount;
            RetryDelayMinutes = value.RetryDelayMinutes;
            Status = value.Queue is null
                ? "旧计划仍按原配置执行。保存后改用当前日常列表和设备。"
                : $"计划包含 {value.Queue.Tasks.Length} 项，原设备为 {value.Serial}。保存时使用上方列表和当前设备。";
        }
    }

    public ScheduleViewModel(string folder, Func<ScheduleTarget> target, DailyViewModel owner)
    {
        _directory = Path.Combine(folder, "schedules");
        _target = target;
        _owner = owner;
        Save = new AsyncCommand(() => Apply(true));
        Disable = new AsyncCommand(() => Apply(false));
        Refresh = new RelayCommand(ReadResult);
        New = new RelayCommand(() =>
        {
            Selected = null;
            NotifyResult = false;
            RetryCount = 0;
            RetryDelayMinutes = 3;
            Status = "保存将新建一条计划。";
        });
        Load = new RelayCommand(() =>
        {
            Status = Selected?.Queue is not { } queue ? "请选择已保存日常列表的计划。"
                : _owner.LoadQueue(queue) ? "已将计划的勾选顺序和高级选项载入上方列表。" : "计划包含不支持的任务或选项。";
        });
        if (!Directory.Exists(_directory)) return;
        foreach (var file in Directory.EnumerateFiles(_directory, "schedule_*.json").Order())
        {
            try
            {
                var plan = JsonSerializer.Deserialize<DailySchedule>(File.ReadAllText(file), DailyEvent.Json);
                if (plan is not null && plan.Valid() && plan.Id == Path.GetFileNameWithoutExtension(file))
                    Plans.Add(plan);
            }
            catch (Exception error) when (error is IOException or UnauthorizedAccessException or JsonException)
            {
                Status = "部分计划读取失败。";
            }
        }
    }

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

    private async Task Apply(bool enable)
    {
        if (!Idle) return;
        Idle = false;
        try
        {
            var old = Selected;
            if (!enable)
            {
                if (old is null) { Status = "请先选择要停用的计划。"; return; }
                var result = await DailyScheduler.DisableAsync(_directory, old.Id);
                if (result.LocalDisabled)
                {
                    var disabled = result.Plan ?? old with { Enabled = false };
                    Plans[Plans.IndexOf(old)] = disabled;
                    Selected = disabled;
                }
                Status = result.Message;
                return;
            }
            var target = _target();
            var queue = _owner.Snapshot();
            if (!queue.Valid() || queue.Tasks.Length == 0) { Status = "请先勾选日常任务。"; return; }
            if (string.IsNullOrWhiteSpace(target.Serial)) { Status = "请先选择模拟器设备。"; return; }
            if (!TimeOnly.TryParseExact(Time, "HH:mm", CultureInfo.InvariantCulture, DateTimeStyles.None, out var time)
                || !int.TryParse(Offset, out var offset) || !int.TryParse(Grace, out var grace))
            {
                Status = "时间格式为 HH:mm，时差及补跑窗口使用整数分钟。";
                return;
            }
            if (RetryCount > 0 && grace < RetryDelayMinutes)
            {
                Status = "补跑窗口需至少覆盖一次重试间隔。";
                return;
            }
            var plan = new DailySchedule(old?.Id ?? $"schedule_{Guid.NewGuid():N}", "queue", target.Serial,
                target.Adb, time.Hour, time.Minute, Days.Select(d => d - '0').ToArray(), offset, grace, Queue: queue,
                NotifyResult: NotifyResult, RetryCount: RetryCount, RetryDelayMinutes: RetryDelayMinutes);
            await DailyScheduler.SaveAsync(_directory, plan, target);
            if (old is null) Plans.Add(plan);
            else Plans[Plans.IndexOf(old)] = plan;
            Selected = plan;
            Status = $"已注册 {Time} 的 {plan.Queue!.Tasks.Length} 项日常，设备 {plan.Serial}。";
        }
        catch (Exception error) { Status = error.Message; }
        finally { Idle = true; }
    }
}
