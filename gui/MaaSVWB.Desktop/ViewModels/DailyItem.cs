using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class DailyOption(DailyItem parent, DailyDefinition task, bool selected) : ViewModelBase
{
    private bool _selected = selected && task.Available;
    public DailyDefinition Task => task;
    public bool Selected
    {
        get => _selected;
        set
        {
            if (SetProperty(ref _selected, value && Task.Available)) parent.OptionChanged();
        }
    }
}

// The UI moves whole groups. Only their checked, available leaf IDs ever reach a Runner.
public sealed class DailyItem : ViewModelBase
{
    public DailyViewModel Owner { get; }
    private bool _enabled;
    public string Id { get; }
    public string Label { get; }
    public DailyOption[] Options { get; }
    public bool IsGroup => Id is "rewards" or "park_weekly";
    public bool IsMissions => Id == "advance_solo_missions";
    public bool Expanded => Owner.Editing == this;
    public bool IsDungeon => Id == "dungeon_once";
    public bool UsesDungeon => IsDungeon || IsMissions;
    public bool Weekly => Id == "park_weekly";
    public bool Available => Options.Any(o => o.Task.Available);
    public bool HasOptions => Options.Any(o => o.Selected);
    public string Summary => IsMissions ? Owner.MissionOptions
        : IsDungeon ? Tr("dailyItem.dungeonGoal", Owner.DeckSummary)
        : !IsGroup ? Options[0].Task.Description
        : !HasOptions ? Tr("dailyItem.expandSelectTasks")
        : Weekly ? string.Join(" · ", Options.Where(o => o.Selected).Select(o => o.Task.Label))
        : Tr("dailyItem.selected", Options.Count(o => o.Selected));
    public RelayCommand MoveUp { get; }
    public RelayCommand MoveDown { get; }
    public RelayCommand Configure { get; }
    public bool Enabled
    {
        get => _enabled;
        set
        {
            if (SetProperty(ref _enabled, value && Available))
            {
                if (_enabled && !HasOptions) Owner.Configure(this);
                Owner.SelectionChanged();
            }
        }
    }

    internal static bool IsRetired(string id) => id is "park_scan" or "bingo_reminder" or "event_reminder";

    internal static string GroupId(string id) => id switch
    {
        "login_rewards" or "daily_free_pack" or "park_key" or "gift_box" or "free_pass" => "rewards",
        "park_guild_emote" or "park_spectate" or "park_oz" => "park_weekly",
        _ => id
    };

    public DailyItem(DailyViewModel owner, string id, DailyDefinition[] tasks)
    {
        Owner = owner;
        Id = id;
        Label = id switch { "rewards" => Tr("dailyItem.claimRewards"), "park_weekly" => Tr("dailyItem.weeklyParkTasks"), _ => tasks[0].Label };
        bool IsDefault(DailyDefinition task) => !owner.International && task.Available &&
            (task.Id is "park_guild_emote" or "park_spectate" ||
             (owner.Android ? task.Enabled : task.Id is "login_rewards" or "free_pass"));
        Options = tasks.Select(t => new DailyOption(this, t, !IsGroup || IsDefault(t))).ToArray();
        _enabled = tasks.Any(IsDefault);
        MoveUp = new RelayCommand(() => owner.Move(this, -1), () => owner.Items.IndexOf(this) > 0);
        MoveDown = new RelayCommand(() => owner.Move(this, 1), () => owner.Items.IndexOf(this) < owner.Items.Count - 1);
        Configure = new RelayCommand(() => owner.Configure(Expanded ? null : this));
    }

    internal void ExpansionChanged() => OnPropertyChanged(nameof(Expanded));

    internal void Refresh()
    {
        OnPropertyChanged(nameof(Summary));
        MoveUp.RaiseCanExecuteChanged();
        MoveDown.RaiseCanExecuteChanged();
    }

    internal void OptionChanged()
    {
        OnPropertyChanged(nameof(HasOptions));
        Owner.SelectionChanged();
    }
}
