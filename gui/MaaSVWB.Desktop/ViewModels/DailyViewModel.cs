using System.Collections.ObjectModel;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class DailyItem : ViewModelBase
{
    private bool _enabled;
    private readonly DailyViewModel _owner;
    public DailyDefinition Task { get; }
    public AsyncCommand Run { get; }
    public RelayCommand MoveUp { get; }
    public RelayCommand MoveDown { get; }
    public bool Enabled
    {
        get => _enabled;
        set
        {
            if (SetProperty(ref _enabled, value)) _owner.SelectionChanged(this);
        }
    }

    public DailyItem(DailyViewModel owner, DailyDefinition task)
    {
        _owner = owner;
        Task = task;
        Run = new AsyncCommand(() => owner.RunSingle(task));
        MoveUp = new RelayCommand(() => owner.Move(this, -1));
        MoveDown = new RelayCommand(() => owner.Move(this, 1));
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
    private readonly Func<string, string?, Task> _start;
    private readonly string _folder;
    private bool _changing;
    private bool _idle = true;
    private string _name = "";
    private string _hint = "";
    private string _heading = "等待运行";
    private string _summary = "尚未扫描";
    private DailyPreset? _selected;
    private DailyProgress _progress = new();
    public ObservableCollection<DailyItem> Items { get; } = [];
    public ObservableCollection<DailyPreset> Presets { get; } = [];
    public ObservableCollection<DailyRow> Results { get; } = [];
    public ObservableCollection<DailyGoal> Goals { get; } = [];
    public AsyncCommand Start { get; }
    public RelayCommand Save { get; }
    public RelayCommand Stop { get; }

    public string Name { get => _name; set => SetProperty(ref _name, value); }
    public string Hint { get => _hint; private set => SetProperty(ref _hint, value); }
    public string Heading { get => _heading; private set => SetProperty(ref _heading, value); }
    public string Summary { get => _summary; private set => SetProperty(ref _summary, value); }
    public bool Idle { get => _idle; set => SetProperty(ref _idle, value); }
    public bool Succeeded => _progress.MatchesExit(0);
    public DailyPreset? Selected
    {
        get => _selected;
        set
        {
            if (!SetProperty(ref _selected, value) || value is null) return;
            _changing = true;
            foreach (var item in Items) item.Enabled = value.Tasks.Contains(item.Task.Id);
            for (var index = 0; index < value.Tasks.Length; index++)
            {
                var item = Items.First(i => i.Task.Id == value.Tasks[index]);
                Items.Move(Items.IndexOf(item), index);
            }
            _changing = false;
            Hint = value.Tasks.Contains("claim_missions") ? "任务领奖会先扫描常规任务。" : "";
        }
    }

    public DailyViewModel(string root, Func<string, string?, Task> start, RelayCommand stop, string? folder = null)
    {
        _start = start;
        _folder = folder ?? Path.GetDirectoryName(SettingsStore.SettingsPath)!;
        Stop = stop;
        Start = new AsyncCommand(StartSelection);
        Save = new RelayCommand(SavePreset);
        try
        {
            var catalog = Path.Combine(root, "assets", "catalog");
            if (!Directory.Exists(catalog)) catalog = Path.Combine(root, "catalog");
            foreach (var task in Load<DailyDefinition>(catalog, "automation_tasks.json", "tasks"))
                Items.Add(new DailyItem(this, task));
            foreach (var preset in Load<DailyPreset>(catalog, "routine_presets.json", "presets"))
                if (Valid(preset.Tasks)) Presets.Add(preset);
            if (Directory.Exists(PresetDirectory))
                foreach (var file in Directory.EnumerateFiles(PresetDirectory, "user_*.json").Order())
                {
                    try
                    {
                        var preset = JsonSerializer.Deserialize<DailyPreset>(File.ReadAllText(file), DailyEvent.Json);
                        if (preset is { SchemaVersion: 1, Tasks.Length: > 0 } && Valid(preset.Tasks) &&
                            preset.Id == Path.GetFileNameWithoutExtension(file)) Presets.Add(preset);
                    }
                    catch (Exception error) when (error is IOException or JsonException or UnauthorizedAccessException)
                    {
                        Hint = "有自定义预设无法读取。";
                    }
                }
            Selected = Presets.FirstOrDefault(p => p.Id == "quick") ?? Presets.FirstOrDefault();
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

    private string PresetDirectory => Path.Combine(_folder, "routines");
    private string LastResult => Path.Combine(_folder, "daily-last.json");
    private string[] Selection => Items.Where(i => i.Enabled).Select(i => i.Task.Id).ToArray();

    private static T[] Load<T>(string directory, string file, string key)
    {
        using var document = JsonDocument.Parse(File.ReadAllText(Path.Combine(directory, file)));
        if (document.RootElement.GetProperty("schema_version").GetInt32() != 1) throw new JsonException();
        return document.RootElement.GetProperty(key).Deserialize<T[]>(DailyEvent.Json) ?? [];
    }

    private bool Valid(string[] ids)
    {
        var seen = new HashSet<string>();
        foreach (var id in ids)
        {
            var task = Items.FirstOrDefault(i => i.Task.Id == id);
            if (task is null || (id == "login_rewards" && seen.Count > 0)
                || !task.Task.Requires.All(seen.Contains) || !seen.Add(id)) return false;
        }
        return ids.Length > 0;
    }

    internal void SelectionChanged(DailyItem changed)
    {
        if (_changing) return;
        _changing = true;
        Hint = "";
        if (changed.Enabled && changed.Task.Id == "login_rewards")
            Items.Move(Items.IndexOf(changed), 0);
        foreach (var item in Items.Where(i => i.Enabled).ToList())
        {
            foreach (var id in item.Task.Requires)
            {
                var required = Items.First(i => i.Task.Id == id);
                required.Enabled = true;
                if (Items.IndexOf(required) > Items.IndexOf(item))
                    Items.Move(Items.IndexOf(required), Items.IndexOf(item));
                Hint = "任务领奖会先扫描常规任务。";
            }
        }
        Selected = null;
        _changing = false;
    }

    internal void Move(DailyItem item, int offset)
    {
        var from = Items.IndexOf(item);
        var to = from + offset;
        if (to < 0 || to >= Items.Count) return;
        Items.Move(from, to);
        if (!Valid(Selection))
        {
            Items.Move(to, from);
            Hint = "登录奖励须排在最前，扫描须排在任务领奖前。";
            return;
        }
        Selected = null;
        Hint = "";
    }

    internal Task RunSingle(DailyDefinition task) =>
        Begin(task.Requires.Append(task.Id).ToArray(), null);

    private Task StartSelection() => Begin(Selection, Selected?.Id);

    private Task Begin(string[] tasks, string? preset)
    {
        if (!Idle) return Task.CompletedTask;
        if (!Valid(tasks))
        {
            Hint = "请至少选择一个任务并检查顺序。";
            return Task.CompletedTask;
        }
        _progress = new();
        Results.Clear();
        Goals.Clear();
        Heading = "正在连接设备…";
        Summary = "尚未扫描";
        foreach (var id in tasks) Results.Add(new DailyRow(Label(id), "等待", ""));
        return _start(preset ?? "selection", preset is null ? string.Join(",", tasks) : null);
    }

    private void SavePreset()
    {
        if (!Valid(Selection) || string.IsNullOrWhiteSpace(Name))
        {
            Hint = "请选择任务并输入新预设名称。";
            return;
        }
        var preset = new DailyPreset($"user_{Guid.NewGuid():N}", Name.Trim(), Selection);
        try
        {
            Directory.CreateDirectory(PresetDirectory);
            File.WriteAllText(Path.Combine(PresetDirectory, $"{preset.Id}.json"),
                JsonSerializer.Serialize(preset, DailyEvent.Json));
            Presets.Add(preset);
            Selected = preset;
            Name = "";
            Hint = "已保存，可在日常预设中选择。";
        }
        catch (Exception error) when (error is IOException or UnauthorizedAccessException)
        {
            Hint = "无法写入用户预设目录。";
        }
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
        if (update.ItemId is { } itemId)
        {
            var label = Label(itemId);
            var row = Results.FirstOrDefault(i => i.Label == label);
            if (row is not null)
                Results[Results.IndexOf(row)] = Row(label, update.State, update.State == "running" ? "" : update.Message);
        }
        if (update.MissionSummary is { Total: > 0, Goals: not null } missions)
        {
            Summary = $"完成 {missions.Complete}/{missions.Total}    手动 {missions.Manual}    未知 {missions.Unknown}";
            Goals.Clear();
            foreach (var goal in missions.Goals)
                Goals.Add(goal with { Label = $"任务 {Goals.Count + 1}   {goal.Label}" });
        }
        if (update is { Event: "run_finished", Items: not null })
        {
            Heading = $"{update.Timestamp.ToLocalTime():MM-dd HH:mm}   {update.Message}";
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
