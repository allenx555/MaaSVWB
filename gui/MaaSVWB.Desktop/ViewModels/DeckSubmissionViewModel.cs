using System.Text.Encodings.Web;
using System.Text.Json;
using System.Text.Unicode;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class DeckSubmissionViewModel : ViewModelBase
{
    private const string Form = "https://github.com/allenx555/MaaSVWB/issues/new?template=cn-deck.yaml";
    private readonly TrackerLibrary _library;
    private readonly Dictionary<string, string> _published = [];
    private DeckPreview _preview = new("", [], "请粘贴完整长码或游戏分享文本。", false);
    private string _name = "", _author = "", _input = "", _summary = "", _guide = "", _opening = "", _credit = "";
    private string _message = "", _warning = "", _game = "";
    private bool _consent;
    private int _region = 3, _purpose, _style = 4;

    public DeckSubmissionViewModel(TrackerLibrary library, DeckCatalog? catalog, DeckItem? seed)
    {
        _library = library;
        if (catalog != null)
            foreach (var entry in catalog.Decks)
                _published[DeckCatalog.Fingerprint(library.Parse(entry.Code))] = entry.Id;
        if (seed == null) return;
        Name = seed.Name;
        Input = seed.Code;
    }

    public string[] Regions => DeckCatalog.Regions;
    public string[] Purposes => DeckCatalog.Purposes;
    public string[] Styles => DeckCatalog.Styles;
    public string Message { get => _message; set => SetProperty(ref _message, value); }
    public string Warning { get => _warning; private set => SetProperty(ref _warning, value); }
    public string Input
    {
        get => _input;
        set
        {
            if (!SetProperty(ref _input, value ?? "")) return;
            _preview = DeckCatalog.Parse(_library, Input);
            Warning = _preview.Valid && _published.TryGetValue(DeckCatalog.Fingerprint(_preview), out var id)
                ? $"牌表与 {id} 相同。若要补充攻略，请在出处里注明原编号。" : "";
            OnPropertyChanged(nameof(Details));
            OnPropertyChanged(nameof(CardList));
            Changed();
        }
    }
    public string Details => !_preview.Valid ? _preview.Message :
        $"{DeckCatalog.Leader(_preview.Code)} · {DeckCatalog.Format(_preview.Code)} · 40 张 · {_preview.Counts.Count} 种";
    public string CardList => !_preview.Valid ? "" : string.Join("、", _preview.Counts
        .OrderBy(p => _library.Find(p.Key)!.BaseCost).Select(p => $"{_library.Find(p.Key)!.Title} ×{p.Value}"));

    public string Name { get => _name; set { if (SetProperty(ref _name, value ?? "")) Changed(); } }
    public string Author { get => _author; set { if (SetProperty(ref _author, value ?? "")) Changed(); } }
    public string Summary { get => _summary; set { if (SetProperty(ref _summary, value ?? "")) Changed(); } }
    public string Guide { get => _guide; set { if (SetProperty(ref _guide, value ?? "")) Changed(); } }
    public string Opening { get => _opening; set { if (SetProperty(ref _opening, value ?? "")) Changed(); } }
    public string Game { get => _game; set { if (SetProperty(ref _game, value ?? "")) Changed(); } }
    public string Credit { get => _credit; set { if (SetProperty(ref _credit, value ?? "")) Changed(); } }
    public int Region { get => _region; set { if (value >= 0 && SetProperty(ref _region, value)) Changed(); } }
    public int Purpose { get => _purpose; set { if (value >= 0 && SetProperty(ref _purpose, value)) Changed(); } }
    public int Style { get => _style; set { if (value >= 0 && SetProperty(ref _style, value)) Changed(); } }
    public bool Consent { get => _consent; set { if (SetProperty(ref _consent, value)) OnPropertyChanged(nameof(CanSubmit)); } }
    public bool CanSubmit => Consent && _preview.Valid && !string.IsNullOrWhiteSpace(Name) && !string.IsNullOrWhiteSpace(Summary);

    private void Changed()
    {
        Consent = false;
        Message = "";
        OnPropertyChanged(nameof(Body));
        OnPropertyChanged(nameof(CanSubmit));
    }

    private static readonly JsonSerializerOptions Options = new()
    {
        WriteIndented = true,
        Encoder = JavaScriptEncoder.Create(UnicodeRanges.All),
    };

    // Titles, account names and other lines outside the deck code are not part of the submission.
    public string Body => !_preview.Valid ? "" : JsonSerializer.Serialize(new
    {
        name = Name.Trim(), code = _preview.Code, author = string.IsNullOrWhiteSpace(Author) ? "匿名" : Author.Trim(),
        region = Regions[Region], purpose = Purposes[Purpose], style = Styles[Style], game = Game.Trim(),
        summary = Summary.Trim(), opening = Opening.Trim(), guide = Guide.Trim(), credit = Credit.Trim(), community = true,
    }, Options);

    public Uri FormUri(out bool needsPaste)
    {
        if (!CanSubmit) throw new InvalidOperationException("请先核对投稿内容。");
        var url = Form + "&title=" + Uri.EscapeDataString($"[牌组投稿] {Name.Trim()}");
        var filled = url + "&deck=" + Uri.EscapeDataString(Body);
        needsPaste = filled.Length > 1900;
        return new Uri(needsPaste ? url : filled);
    }
}
