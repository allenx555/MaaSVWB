using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class LiquefyViewModel : ViewModelBase
{
    private bool _automatic, _acknowledged;
    private bool _keepThreeNormal = true;
    private decimal? _kinds = 40, _copies = 40, _batches = 1;
    private string _detail = "等待开始";
    private int _page, _pages, _unknown, _selected, _gain, _completed, _totalCopies, _totalGain;
    private bool _pending;

    public LiquefyViewModel(Func<LiquefyOptions, Task> run, Func<bool> available)
    {
        Start = new AsyncCommand(async () =>
        {
            var options = Options;
            Acknowledged = false;
            Reset();
            await run(options);
        }, () => available() && Valid && (!Automatic || Acknowledged));
    }

    public AsyncCommand Start { get; }
    public bool KeepThreeNormal
    {
        get => _keepThreeNormal;
        set
        {
            if (!SetProperty(ref _keepThreeNormal, value)) return;
            OnPropertyChanged(nameof(KeepThreeTotal));
            Changed();
        }
    }
    public bool KeepThreeTotal { get => !KeepThreeNormal; set => KeepThreeNormal = !value; }
    public bool Automatic
    {
        get => _automatic;
        set
        {
            if (!SetProperty(ref _automatic, value)) return;
            OnPropertyChanged(nameof(Preview));
            OnPropertyChanged(nameof(ActionText));
            Changed();
        }
    }
    public bool Preview { get => !Automatic; set => Automatic = !value; }
    public decimal? MaxKinds { get => _kinds; set { if (SetProperty(ref _kinds, value)) Changed(); } }
    public decimal? MaxCopies { get => _copies; set { if (SetProperty(ref _copies, value)) Changed(); } }
    public decimal? MaxBatches { get => _batches; set { if (SetProperty(ref _batches, value)) Changed(); } }
    public bool Acknowledged
    {
        get => _acknowledged;
        set { if (SetProperty(ref _acknowledged, value)) Start.RaiseCanExecuteChanged(); }
    }

    private static bool Within(decimal? value, int max) => value is >= 1 && value <= max && value % 1 == 0;
    public bool Valid => Within(MaxKinds, 40) && Within(MaxCopies, 999) && (!Automatic || Within(MaxBatches, 99));
    private LiquefyOptions Options => new(KeepThreeNormal, Automatic, (int)MaxKinds!.Value,
        (int)MaxCopies!.Value, Automatic ? (int)MaxBatches!.Value : 1);
    public string ActionText => Automatic ? "开始自动分解" : "选卡并预览";
    public string Warning => !Valid ? "请检查数量和批次上限" :
        $"我确认{(KeepThreeNormal ? "保留 3 张普卡" : "普闪合计保留 3 张，可能不剩普卡")}，本次最多分解 {Options.MaxCopies * Options.MaxBatches} 张，无法撤销";

    private void Changed()
    {
        OnPropertyChanged(nameof(Warning));
        OnPropertyChanged(nameof(Valid));
        Disarm();
    }

    internal void Disarm()
    {
        Acknowledged = false;
        Start.RaiseCanExecuteChanged();
    }

    public string Detail => _detail;
    public string Pages => _pages > 0 ? $"第 {_page} / {_pages} 页 · 本批跳过 {_unknown} 格" : "尚未扫描";
    public string Selected => $"本批已选 {_selected} 张 · 预计 {_gain} 乙太";
    public string Credited => $"已到账 {_completed} 批 · {_totalCopies} 张 · {_totalGain} 乙太";

    internal void Reset()
    {
        Disarm();
        _page = _pages = _unknown = _selected = _gain = _completed = _totalCopies = _totalGain = 0;
        _pending = false;
        Show("等待扫描");
    }

    internal void Update(LiquefyEvent progress)
    {
        switch (progress.State)
        {
            case "scan":
                (_page, _pages, _unknown) = (progress.Page, progress.Pages, progress.Unknown);
                break;
            case "selected" or "preview":
                (_selected, _gain) = (progress.Copies, progress.Gain);
                break;
            case "submitting" or "uncertain":
                _pending = true;
                break;
            case "credited":
                _pending = false;
                _selected = _gain = 0;
                (_completed, _totalCopies, _totalGain) = (progress.Batches, progress.TotalCopies, progress.TotalGain);
                break;
        }
        Show(progress.Message);
    }

    internal void End(string status)
    {
        if (_pending) Show("本批提交结果待核实，请先在游戏中核对，勿重复分解。");
        else if (_detail == "等待扫描" || status == "任务已停止") Show(status);
    }

    private void Show(string detail)
    {
        _detail = detail;
        OnPropertyChanged(nameof(Detail));
        OnPropertyChanged(nameof(Pages));
        OnPropertyChanged(nameof(Selected));
        OnPropertyChanged(nameof(Credited));
    }
}
