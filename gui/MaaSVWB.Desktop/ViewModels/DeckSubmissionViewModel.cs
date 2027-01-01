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
    private DeckPreview _preview = new("", [], Tr("hub.pasteCode"), false);
    private string _name = "", _author = "", _input = "", _summary = "", _guide = "", _opening = "", _credit = "";
    private string _message = "", _warning = "", _game = "";
    private bool _consent;
    private int _region = 3, _style;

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

    public string[] Regions { get; } = [.. DeckCatalog.Regions.Select(DeckLabels.Display)];
    public string[] Styles { get; } = [Tr("hub.noStyle"), .. DeckCatalog.Styles.Select(DeckLabels.Display)];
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
                ? Tr("hub.duplicateDraft", id) : "";
            OnPropertyChanged(nameof(Details));
            OnPropertyChanged(nameof(CardList));
            Changed();
        }
    }
    public string Details => !_preview.Valid ? _preview.Message :
        Tr("hub.details", DeckLabels.Display(DeckCatalog.Format(_preview.Code)),
            DeckLabels.Display(DeckCatalog.Leader(_preview.Code)), _preview.Counts.Count);
    public string CardList => !_preview.Valid ? "" : string.Join(Tr("runner.windowDivider"), _preview.Counts
        .OrderBy(p => _library.Find(p.Key)!.BaseCost).Select(p => $"{_library.Find(p.Key)!.Title} ×{p.Value}"));

    public string Name { get => _name; set { if (SetProperty(ref _name, value ?? "")) Changed(); } }
    public string Author { get => _author; set { if (SetProperty(ref _author, value ?? "")) Changed(); } }
    public string Summary { get => _summary; set { if (SetProperty(ref _summary, value ?? "")) Changed(); } }
    public string Guide { get => _guide; set { if (SetProperty(ref _guide, value ?? "")) Changed(); } }
    public string Opening { get => _opening; set { if (SetProperty(ref _opening, value ?? "")) Changed(); } }
    public string Game { get => _game; set { if (SetProperty(ref _game, value ?? "")) Changed(); } }
    public string Credit { get => _credit; set { if (SetProperty(ref _credit, value ?? "")) Changed(); } }
    public int Region { get => _region; set { if (value >= 0 && value < Regions.Length && SetProperty(ref _region, value)) Changed(); } }
    public int Style { get => _style; set { if (value >= 0 && value < Styles.Length && SetProperty(ref _style, value)) Changed(); } }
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
        DefaultIgnoreCondition = System.Text.Json.Serialization.JsonIgnoreCondition.WhenWritingNull,
        Encoder = JavaScriptEncoder.Create(UnicodeRanges.All),
    };

    // Titles, account names and other lines outside the deck code are not part of the submission.
    public string Body => !_preview.Valid ? "" : JsonSerializer.Serialize(new
    {
        name = Name.Trim(), code = _preview.Code, author = string.IsNullOrWhiteSpace(Author) ? "匿名" : Author.Trim(),
        region = DeckCatalog.Regions[Region], style = Style == 0 ? null : DeckCatalog.Styles[Style - 1], game = Game.Trim(),
        summary = Summary.Trim(), opening = Opening.Trim(), guide = Guide.Trim(), credit = Credit.Trim(), community = true,
    }, Options);

    public Uri FormUri(out bool needsPaste)
    {
        if (!CanSubmit) throw new InvalidOperationException(Tr("hub.reviewFirst"));
        var url = Form + "&title=" + Uri.EscapeDataString($"[牌组投稿] {Name.Trim()}");
        var filled = url + "&deck=" + Uri.EscapeDataString(Body);
        needsPaste = filled.Length > 1900;
        return new Uri(needsPaste ? url : filled);
    }
}
