using System.Collections.ObjectModel;
using System.ComponentModel;
using System.Windows.Input;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class TaskTabViewModel : ViewModelBase
{
    private readonly MainWindowViewModel _owner;
    private SolutionItem? _selectedSolution;
    private TaskRunMode? _selectedRunMode;
    private string? _selectedSolutionGroup;

    public TaskTabViewModel(
        MainWindowViewModel owner,
        TaskDefinition definition,
        IEnumerable<SolutionItem> solutions)
    {
        _owner = owner;
        Definition = definition;
        Solutions = new ObservableCollection<SolutionItem>(solutions);
        ShowRunModeSelector = definition.RunModes.Count > 0;
        SolutionGroups = new ObservableCollection<string>(Solutions
            .Where(solution => !string.IsNullOrWhiteSpace(solution.GroupName))
            .Select(solution => solution.GroupName)
            .Distinct(StringComparer.OrdinalIgnoreCase));
        _selectedSolutionGroup = SolutionGroups.FirstOrDefault();
        VisibleSolutions = new ObservableCollection<SolutionItem>(
            SolutionsForGroup(_selectedSolutionGroup));
        _selectedSolution = VisibleSolutions.FirstOrDefault(solution => solution.HasScript);
        RunModes = new ObservableCollection<TaskRunMode>(definition.RunModes);
        _selectedRunMode = RunModes.LastOrDefault();
        RunCommand = new AsyncCommand(RunAsync, CanRun);
        _owner.PropertyChanged += OwnerOnPropertyChanged;
    }

    public TaskDefinition Definition { get; }

    public string Title => Definition.Title;

    public string Description => Definition.Description;

    public string ExecutionHint => _owner.WindowsHd
        ? Definition.ExecutionHint + "\n请在游戏的「设置 → 操作 → 键盘按键设置 → 对战」中将「显示卡牌信息窗口」设为「鼠标悬停」，以便助手识别进化和超进化按钮。"
        : Definition.ExecutionHint;

    public string Category => Definition.Category;

    public string GroupSelectorLabel => Definition.GroupSelectorLabel;

    public string SpecificSelectorLabel => Definition.ItemSelectorLabel;

    public ObservableCollection<SolutionItem> Solutions { get; }

    public ObservableCollection<SolutionItem> VisibleSolutions { get; }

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
            if (SetProperty(ref _selectedRunMode, value))
            {
                OnPropertyChanged(nameof(IsCatalogSolutionSelectorVisible));
                OnPropertyChanged(nameof(IsBatchModeSelected));
                OnPropertyChanged(nameof(ShowBatchCaption));
                OnPropertyChanged(nameof(ShowTaskDetails));
                OnPropertyChanged(nameof(BatchAvailabilityHint));
                RunCommand.RaiseCanExecuteChanged();
            }
        }
    }

    public bool IsBatchModeSelected =>
        ShowRunModeSelector && SelectedRunMode?.Id == "all_incomplete";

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

    public string LogText => _owner.LogText;

    public bool IsBusy => _owner.IsBusy;

    public string StatusText => _owner.StatusText;

    public AsyncCommand RunCommand { get; }

    public ICommand StopCommand => _owner.StopCommand;

    public ICommand ClearLogCommand => _owner.ClearLogCommand;

    private bool CanRun() => !IsBusy
        && (SelectedRunMode?.Id == "all_incomplete"
            ? BatchSolutions().Any()
            : SelectedSolution?.HasScript == true);

    private async Task RunAsync()
    {
        if (SelectedRunMode?.Id == "all_incomplete")
        {
            await _owner.RunBatchAsync(BatchSolutions(), Definition.BatchNoun);
            return;
        }
        if (SelectedSolution is not null)
        {
            await _owner.RunTaskAsync(Category, SelectedSolution.Id, SelectedSolution.Name);
        }
    }

    private void RefreshVisibleSolutions()
    {
        VisibleSolutions.Clear();
        foreach (var solution in SolutionsForGroup(SelectedSolutionGroup))
        {
            VisibleSolutions.Add(solution);
        }
        SelectedSolution = VisibleSolutions.FirstOrDefault(solution => solution.HasScript);
    }

    private IEnumerable<SolutionItem> BatchSolutions() =>
        Solutions.Where(solution => solution.HasScript);

    private IEnumerable<SolutionItem> SolutionsForGroup(string? groupName) =>
        Solutions
            .Where(solution => string.Equals(
                solution.GroupName,
                groupName,
                StringComparison.OrdinalIgnoreCase))
            .OrderBy(solution => solution.Sequence == 0 ? int.MaxValue : solution.Sequence);

    private void OwnerOnPropertyChanged(object? sender, PropertyChangedEventArgs args)
    {
        if (args.PropertyName == nameof(MainWindowViewModel.WindowsHd))
        {
            OnPropertyChanged(nameof(ExecutionHint));
        }
        if (args.PropertyName is nameof(MainWindowViewModel.LogText)
            or nameof(MainWindowViewModel.IsBusy)
            or nameof(MainWindowViewModel.StatusText))
        {
            OnPropertyChanged(args.PropertyName);
        }
        if (args.PropertyName == nameof(MainWindowViewModel.IsBusy))
        {
            RunCommand.RaiseCanExecuteChanged();
        }
    }
}
