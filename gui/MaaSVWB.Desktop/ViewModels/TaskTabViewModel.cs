using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Windows.Input;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class SolutionChoice(SolutionItem solution, Action changed) : ViewModelBase
{
    private bool _isChecked;
    public SolutionItem Solution => solution;
    public bool IsChecked
    {
        get => _isChecked;
        set
        {
            if (SetProperty(ref _isChecked, value && Solution.HasScript)) changed();
        }
    }
}

public sealed class TaskTabViewModel : ViewModelBase
{
    private readonly MainWindowViewModel _owner;
    private readonly SolutionChoice[] _choices;
    private SolutionItem? _selectedSolution;
    private TaskRunMode? _selectedRunMode;
    private string? _selectedSolutionGroup;
    private int _puzzleRetries;
    private bool _skipFailedPuzzles;

    public TaskTabViewModel(
        MainWindowViewModel owner,
        TaskDefinition definition,
        IEnumerable<SolutionItem> solutions)
    {
        _owner = owner;
        Definition = definition;
        Solutions = solutions.ToList();
        _choices = Solutions.Select(item => new SolutionChoice(item, SelectionChanged)).ToArray();
        ShowRunModeSelector = definition.RunModes.Count > 0;
        SolutionGroups = new ObservableCollection<string>(Solutions
            .Where(solution => !string.IsNullOrWhiteSpace(solution.GroupName))
            .Select(solution => solution.GroupName)
            .Distinct(StringComparer.OrdinalIgnoreCase));
        _selectedSolutionGroup = SolutionGroups.FirstOrDefault();
        RunModes = new ObservableCollection<TaskRunMode>(definition.RunModes);
        _selectedRunMode = RunModes.LastOrDefault();
        RunCommand = new AsyncCommand(RunAsync, CanRun);
        SelectGroupCommand = new RelayCommand(() =>
        {
            foreach (var choice in VisibleChoices) choice.IsChecked = true;
        }, () => !IsBusy && VisibleChoices.Any(c => c.Solution.HasScript && !c.IsChecked));
        ClearSelectionCommand = new RelayCommand(() =>
        {
            foreach (var choice in _choices) choice.IsChecked = false;
        }, () => !IsBusy && CheckedChoices.Length > 0);
        RefreshVisibleSolutions();
        _owner.PropertyChanged += OwnerOnPropertyChanged;
    }

    public TaskDefinition Definition { get; }

    public string Title => Definition.Title;

    public string Description => Definition.Description;

    public string ExecutionHint => Definition.ExecutionHint
        + (_owner.WindowsHd
            ? "\n请在游戏的「设置 → 操作 → 键盘按键设置 → 对战」中将「显示卡牌信息窗口」设为「鼠标悬停」，以便助手识别进化和超进化按钮。"
              + "若卡牌信息持续挡住「结束回合」，助手会在点击前停止。"
              + "\n请在同一页将「选择」设为「拖动」，以便助手出牌和攻击。"
            : "")
        + "\n请在游戏的「设置 → 对战」中取消勾选「启动前确认」。启动护符时若弹出「是否启动？」，助手会停止执行。";

    public string Category => Definition.Category;

    public string GroupSelectorLabel => Definition.GroupSelectorLabel;

    public string SpecificSelectorLabel => Definition.ItemSelectorLabel;

    public IReadOnlyList<SolutionItem> Solutions { get; }

    public IReadOnlyList<SolutionItem> VisibleSolutions { get; private set; } = [];

    public IReadOnlyList<SolutionChoice> VisibleChoices { get; private set; } = [];

    // Keep the selection in catalog order, independent of the visible group and click order.
    public SolutionChoice[] CheckedChoices { get; private set; } = [];

    public RelayCommand SelectGroupCommand { get; }
    public RelayCommand ClearSelectionCommand { get; }

    public ObservableCollection<string> SolutionGroups { get; }

    public ObservableCollection<TaskRunMode> RunModes { get; }

    public bool ShowRunModeSelector { get; }

    public string? SelectedSolutionGroup
    {
        get => _selectedSolutionGroup;
        set
        {
            // The shared ComboBox briefly clears its selection when switching catalogs.
            if (value is not null && SetProperty(ref _selectedSolutionGroup, value))
            {
                RefreshVisibleSolutions();
            }
        }
    }

    public TaskRunMode? SelectedRunMode
    {
        get => _selectedRunMode;
        set
        {
            if (value is not null && SetProperty(ref _selectedRunMode, value))
            {
                OnPropertyChanged(nameof(IsCatalogSolutionSelectorVisible));
                OnPropertyChanged(nameof(IsMultipleModeSelected));
                OnPropertyChanged(nameof(IsBatchModeSelected));
                OnPropertyChanged(nameof(ShowSkipFailedPuzzles));
                OnPropertyChanged(nameof(ShowBatchCaption));
                OnPropertyChanged(nameof(ShowTaskDetails));
                OnPropertyChanged(nameof(BatchAvailabilityHint));
                RunCommand.RaiseCanExecuteChanged();
            }
        }
    }

    public bool IsBatchModeSelected =>
        ShowRunModeSelector && SelectedRunMode?.Id == "all_incomplete";

    public bool IsMultipleModeSelected => SelectedRunMode?.Id == "multiple";

    public bool IsPuzzle => Category == "puzzle";
    public bool ShowSkipFailedPuzzles => IsPuzzle && (IsBatchModeSelected || IsMultipleModeSelected);

    public int PuzzleRetries
    {
        get => _puzzleRetries;
        set
        {
            if (value is >= 0 and <= 3) SetProperty(ref _puzzleRetries, value);
        }
    }

    public bool SkipFailedPuzzles
    {
        get => _skipFailedPuzzles;
        set => SetProperty(ref _skipFailedPuzzles, value);
    }

    public string MultipleHint => Category == "puzzle"
        ? "可跨分类勾选，按目录顺序执行。跳过已完成且已领奖的关卡，「解谜」页只看完成标记。"
        : "可跨分类勾选，按目录顺序执行。已完成的教程也会重玩。";

    public bool ShowBatchCaption => IsBatchModeSelected && Category != "puzzle";

    public bool ShowTaskDetails =>
        IsCatalogSolutionSelectorVisible || ShowBatchCaption || (IsBatchModeSelected && !BatchSolutions().Any());

    public string BatchAvailabilityHint
    {
        get
        {
            if (Category == "puzzle")
                return BatchSolutions().Any() ? string.Empty : "暂无可执行的盘面解密关卡。";

            var configured = BatchSolutions().ToArray();
            if (configured.Length == 0)
            {
                return $"当前暂时没有已录入脚本的{Definition.BatchNoun}关卡。";
            }

            var names = configured.Select(solution =>
                string.IsNullOrWhiteSpace(solution.GroupName)
                    ? solution.Name
                    : $"{solution.GroupName} · {solution.Name}");
            return $"目前暂时仅有以下关卡可由自动完成模式执行：\n• "
                + string.Join("\n• ", names);
        }
    }

    public bool IsCatalogSolutionSelectorVisible =>
        ShowRunModeSelector && SelectedRunMode?.Id == "specific";

    public SolutionItem? SelectedSolution
    {
        get => _selectedSolution;
        set
        {
            if (SetProperty(ref _selectedSolution, value))
            {
                RunCommand.RaiseCanExecuteChanged();
            }
        }
    }

    public bool IsBusy => _owner.IsBusy;

    public AsyncCommand RunCommand { get; }

    public ICommand StopCommand => _owner.StopCommand;

    private bool CanRun() => !IsBusy && (SelectedRunMode?.Id switch
    {
        "all_incomplete" => BatchSolutions().Any(),
        "multiple" => CheckedChoices.Length > 0,
        "specific" => SelectedSolution?.HasScript == true,
        _ => false
    });

    private async Task RunAsync()
    {
        if (IsBatchModeSelected || IsMultipleModeSelected)
        {
            var batch = IsMultipleModeSelected ? CheckedChoices.Select(c => c.Solution) : BatchSolutions();
            await _owner.RunBatchAsync(batch, Definition.BatchNoun,
                puzzleListOrder: IsBatchModeSelected && Category == "puzzle");
            return;
        }
        if (SelectedSolution is not null)
        {
            await _owner.RunTaskAsync(Category, SelectedSolution.Id, SelectedSolution.Name);
        }
    }

    private void RefreshVisibleSolutions()
    {
        VisibleChoices = _choices
            .Where(c => string.Equals(c.Solution.GroupName, SelectedSolutionGroup, StringComparison.OrdinalIgnoreCase))
            .OrderBy(c => c.Solution.Sequence == 0 ? int.MaxValue : c.Solution.Sequence)
            .ToArray();
        VisibleSolutions = VisibleChoices.Select(c => c.Solution).ToArray();
        OnPropertyChanged(nameof(VisibleChoices));
        OnPropertyChanged(nameof(VisibleSolutions));
        SelectedSolution = VisibleSolutions.FirstOrDefault(solution => solution.HasScript);
        SelectGroupCommand.RaiseCanExecuteChanged();
    }

    private IEnumerable<SolutionItem> BatchSolutions() =>
        Solutions.Where(solution => solution.HasScript);

    private void SelectionChanged()
    {
        CheckedChoices = _choices.Where(choice => choice.IsChecked).ToArray();
        OnPropertyChanged(nameof(CheckedChoices));
        RefreshCommands();
    }

    private void RefreshCommands()
    {
        RunCommand.RaiseCanExecuteChanged();
        SelectGroupCommand.RaiseCanExecuteChanged();
        ClearSelectionCommand.RaiseCanExecuteChanged();
    }

    private void OwnerOnPropertyChanged(object? sender, PropertyChangedEventArgs args)
    {
        if (args.PropertyName == nameof(MainWindowViewModel.WindowsHd))
        {
            OnPropertyChanged(nameof(ExecutionHint));
        }
        if (args.PropertyName == nameof(MainWindowViewModel.IsBusy))
        {
            OnPropertyChanged(nameof(IsBusy));
            RefreshCommands();
        }
    }
}
