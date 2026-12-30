using System.Text.Json;
using System.Text.RegularExpressions;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed class DeckHubViewModel : ViewModelBase
{
    private readonly TrackerStore _store;
    private readonly DeckFeed _feed;
    private readonly IReadOnlyList<DungeonProfile> _profiles;
    private readonly CancellationToken _lifetime;
    private Dictionary<string, int> _favorites = [];
    private DeckCatalog? _catalog;
    private DeckItem[] _published = [], _local = [];
    private DeckItem? _selected, _pinned;
    private DeckCollection? _collection;
    private string _query = "", _status = "", _feedStatus = "", _copyName = "";
    private int _section, _leader, _format, _purpose, _region, _source, _style, _sort;
    private bool _opened, _initialized;

    public DeckHubViewModel(TrackerViewModel tracker, TrackerStore store, DeckFeed feed,
        IReadOnlyList<DungeonProfile> profiles, CancellationToken lifetime = default)
    {
        Tracker = tracker;
        _store = store;
        _feed = feed;
        _profiles = profiles;
        _lifetime = lifetime;
        Refresh = new(() => UpdateAsync(null), () => !Updating);
        tracker.PropertyChanged += (_, e) =>
        {
            if (!_initialized) return;
            if (e.PropertyName == nameof(Tracker.SavedDecks)) RebuildLocal();
            if (e.PropertyName == nameof(Tracker.CardSnapshot)) LoadCatalog();
            if (e.PropertyName == nameof(Tracker.ArtDirectory)) Rebuild();
        };
    }

    public TrackerViewModel Tracker { get; }
    public AsyncCommand Refresh { get; }
    public bool Updating { get; private set; }
    public string FeedStatus { get => _feedStatus; private set => SetProperty(ref _feedStatus, value); }
    public string Status
    {
        get => _status;
        set { if (SetProperty(ref _status, value)) OnPropertyChanged(nameof(HasStatus)); }
    }
    public bool HasStatus => Status.Length > 0;
    public DeckItem? CopySource { get; private set; }
    public string CopyName { get => _copyName; set => SetProperty(ref _copyName, value ?? ""); }
    public string[] Sections { get; } = ["全部牌组", "精选合集", "我的收藏", "本地牌组"];
    public string[] Leaders { get; } = ["全部职业", .. DeckCatalog.Classes];
    public string[] Formats { get; } = ["全部赛制", .. DeckCatalog.Formats];
    public string[] Purposes { get; } = ["全部用途", .. DeckCatalog.Purposes];
    public string[] Regions { get; } = ["全部区服", .. DeckCatalog.Regions];
    public string[] Sources { get; } = ["全部来源", "维护者", "社区投稿"];
    public string[] Styles { get; } = ["全部风格", .. DeckCatalog.Styles];
    public string[] Sorts { get; } = ["精选优先", "最近更新", "最新发布"];
    public DeckCollection[] Collections => _catalog?.Collections ?? [];
    public DeckCollection? Collection
    {
        get => _collection;
        set
        {
            if (value == null || !SetProperty(ref _collection, value)) return;
            if (IsCollectionLookup) Query = "";
            else Filter();
        }
    }
    private bool IsCollectionLookup => Query.TrimStart().StartsWith("SC-", StringComparison.OrdinalIgnoreCase);
    public DeckCollection? ResultCollection { get; private set; }
    public int Section
    {
        get => _section;
        set
        {
            if (value is < 0 or > 3 || !SetProperty(ref _section, value)) return;
            OnPropertyChanged(nameof(ShowCollections));
            OnPropertyChanged(nameof(ShowPublicFilters));
            ResetFilters();
        }
    }
    public bool ShowCollections => Section == 1;
    public bool ShowPublicFilters => Section != 3;
    public string Query { get => _query; set { if (SetProperty(ref _query, value ?? "")) Filter(queryChanged: true); } }
    public int Leader { get => _leader; set { if (value >= 0 && SetProperty(ref _leader, value)) Filter(); } }
    public int Format { get => _format; set { if (value >= 0 && SetProperty(ref _format, value)) Filter(); } }
    public int Purpose { get => _purpose; set { if (value >= 0 && SetProperty(ref _purpose, value)) Filter(); } }
    public int Region { get => _region; set { if (value >= 0 && SetProperty(ref _region, value)) Filter(); } }
    public int Source { get => _source; set { if (value >= 0 && SetProperty(ref _source, value)) Filter(); } }
    public int Style { get => _style; set { if (value >= 0 && SetProperty(ref _style, value)) Filter(); } }
    public int Sort { get => _sort; set { if (value >= 0 && SetProperty(ref _sort, value)) Filter(); } }
    public DeckItem[] Results { get; private set; } = [];
    public DeckItem? Selected
    {
        get => _selected;
        set { if (value != null && Results.Contains(value)) Select(value); }
    }
    public DeckItem? Current { get; private set; }
    public PublishedDeck[] Revisions { get; private set; } = [];
    public bool HasDeck => Current != null;
    public string OpeningText => Current?.Entry?.Opening is { Length: > 0 } text ? text : "未提供留牌建议。";
    public string GuideText => Current?.Entry?.Guide is { Length: > 0 } text ? text : "未提供详细攻略。";
    public string CreditText => Current?.Entry?.Credit is { Length: > 0 } text ? text : "未填写";
    public string EmptyText { get; private set; } = "";
    public string ResultInfo
    {
        get
        {
            var n = _published.Count(d => d.Updated);
            return $"{Results.Length} 套" + (n > 0 ? $" · {n} 套收藏有更新" : "");
        }
    }
    public string PinText => _pinned == null ? "设为对比基准" : "取消对比";
    public string Comparison => _pinned != null && Current != null ? Current.DifferenceFrom(_pinned)
        : "将当前牌组设为基准，再点选另一副牌组或历史版本，对比需要替换的牌。";
    public long Version => _catalog?.Version ?? 0;

    public void Open(bool checkOnline = true)
    {
        if (_opened) return;
        _opened = true;
        EnsureData();
        if (checkOnline && _catalog != null) Refresh.Execute(null);
    }

    private void EnsureData()
    {
        if (_initialized) return;
        _initialized = true;
        try { _favorites = _store.Read<Dictionary<string, int>>("deck-favorites") ?? []; }
        catch (Exception ex) when (ex is IOException or JsonException or UnauthorizedAccessException)
        { Status = "收藏读取失败，请检查本机记牌器配置。"; }
        LoadCatalog();
    }

    private void LoadCatalog()
    {
        try
        {
            _catalog = _feed.Load(Tracker.Library, out var status);
            FeedStatus = $"{status} · {Version}";
        }
        catch (Exception ex) when (ex is InvalidDataException or IOException or JsonException or UnauthorizedAccessException)
        { FeedStatus = $"无法加载牌组库，{ex.Message}"; }
        Rebuild();
    }

    public async Task UpdateAsync(string? localPath)
    {
        if (Updating) return;
        if (_catalog == null) LoadCatalog();
        if (_catalog == null || _lifetime.IsCancellationRequested) return;
        Updating = true;
        OnPropertyChanged(nameof(Updating));
        Refresh.RaiseCanExecuteChanged();
        FeedStatus = localPath == null ? "正在检查更新…" : "正在校验牌组库…";
        try
        {
            var next = localPath == null ? await _feed.RefreshAsync(Tracker.Library, _catalog, _lifetime)
                : await _feed.ImportAsync(Tracker.Library, _catalog, localPath, _lifetime);
            if (next != null && next.Version > Version)
            {
                _catalog = next;
                Rebuild();
            }
            FeedStatus = next == null ? $"未发现更高版本 · {Version}" : $"已载入牌组库 · {Version}";
        }
        catch (OperationCanceledException) { FeedStatus = $"请求超时或已取消 · {Version}"; }
        catch (Exception ex) when (ex is HttpRequestException or IOException or InvalidDataException or JsonException
            or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        { FeedStatus = $"保留 {Version} · {(ex is InvalidDataException ? ex.Message : "未能更新牌组库")}"; }
        finally
        {
            Updating = false;
            OnPropertyChanged(nameof(Updating));
            Refresh.RaiseCanExecuteChanged();
        }
    }

    private DeckItem FromEntry(PublishedDeck entry) => new(Tracker, DeckCatalog.Parse(Tracker.Library, entry.Code),
        entry.Name, entry, _profiles, _favorites.GetValueOrDefault(entry.Id));

    private void Rebuild()
    {
        _published = _catalog?.Latest.Select(FromEntry).ToArray() ?? [];
        _collection = Collections.FirstOrDefault(c => c.Id == _collection?.Id) ?? Collections.FirstOrDefault();
        OnPropertyChanged(nameof(Collections));
        OnPropertyChanged(nameof(Collection));
        RebuildLocal();
    }

    private void RebuildLocal()
    {
        _local = Tracker.SavedDecks.Select(deck => (deck.Name, Preview: DeckCatalog.Parse(Tracker.Library, deck.Code)))
            .Where(d => d.Preview.Valid).Select(d => new DeckItem(Tracker, d.Preview, d.Name, null, _profiles)).ToArray();
        Filter();
    }

    public void ResetFilters()
    {
        _query = "";
        _leader = _format = _purpose = _region = _source = _style = _sort = 0;
        foreach (var p in new[] { nameof(Query), nameof(Leader), nameof(Format), nameof(Purpose), nameof(Region),
                     nameof(Source), nameof(Style), nameof(Sort) }) OnPropertyChanged(p);
        Filter();
    }

    private void Filter(bool queryChanged = false)
    {
        var query = Query.Trim();
        ResultCollection = null;
        IEnumerable<DeckItem> items = Section switch
        {
            1 => _published.Where(d => Collection?.Decks.Contains(d.Id) == true),
            2 => _published.Where(d => d.Favorite),
            3 => _local,
            _ => _published,
        };
        EmptyText = Section switch
        {
            2 when !_published.Any(d => d.Favorite) => "暂无收藏。在公开牌组详情中点「☆ 收藏」。",
            3 when _local.Length == 0 => "暂无可预览的本地牌组。粘贴长码后可保存，也可从记牌器添加。",
            _ => "没有匹配的牌组，请修改搜索条件或重置筛选。",
        };
        if (Regex.IsMatch(query, @"(?:^|\s)\d+\.\d+\.") || query.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
        {
            var parsed = DeckCatalog.Parse(Tracker.Library, query);
            EmptyText = parsed.Message;
            items = parsed.Valid ? [new DeckItem(Tracker, parsed, "临时牌组", null, _profiles)] : [];
        }
        else if (Regex.IsMatch(query, @"^SV-[0-9]{4,8}(?:@[0-9]{1,5})?$", RegexOptions.IgnoreCase))
        {
            var parts = query.ToUpperInvariant().Split('@');
            var entry = _catalog?.Decks.Where(d => d.Id == parts[0] && (parts.Length == 1 || d.Revision.ToString() == parts[1]))
                .MaxBy(d => d.Revision);
            items = entry == null ? [] : [FromEntry(entry)];
        }
        else if (IsCollectionLookup)
        {
            var group = Collections.FirstOrDefault(c => c.Id.Equals(query, StringComparison.OrdinalIgnoreCase));
            if (group != null) SetProperty(ref _collection, group, nameof(Collection));
            ResultCollection = group;
            items = _published.Where(d => group?.Decks.Contains(d.Id) == true);
        }
        else
        {
            if (ShowCollections) ResultCollection = Collection;
            items = items.Where(d =>
                (Leader == 0 || d.Leader == Leaders[Leader]) && (Format == 0 || d.Format == Formats[Format]) &&
                (Purpose == 0 || d.Entry?.Purpose == Purposes[Purpose]) && (Source == 0 || d.Source == Sources[Source]) &&
                (Region == 0 || d.Entry?.Region == Regions[Region] || (Region is 1 or 2 && d.Entry?.Region == "双服")) &&
                (Style == 0 || d.Entry?.Style == Styles[Style]) && (query.Length == 0 || d.Matches(query)));
        }
        items = Sort switch
        {
            1 => items.OrderByDescending(d => d.Entry?.Updated),
            2 => items.OrderByDescending(d => d.Id, StringComparer.Ordinal),
            _ when ResultCollection is { } group => items.OrderBy(d => Array.IndexOf(group.Decks, d.Id)),
            _ => items.OrderByDescending(d => d.Entry?.Featured == true).ThenByDescending(d => d.Entry?.Updated),
        };
        var key = Selected?.Key;
        // A new lookup chooses its requested revision. Rebuilding the same lookup keeps the user's choice.
        var historical = !queryChanged && Current != Selected ? Current?.Entry : null;
        Results = items.ToArray();
        OnPropertyChanged(nameof(Results));
        OnPropertyChanged(nameof(ResultCollection));
        OnPropertyChanged(nameof(ResultInfo));
        OnPropertyChanged(nameof(EmptyText));
        Select(Results.FirstOrDefault(d => d.Key == key) ?? Results.FirstOrDefault());
        if (historical != null && Selected?.Key == key &&
            Revisions.FirstOrDefault(d => d.Revision == historical.Revision) is { } revision)
            ShowRevision(revision);
    }

    private void Select(DeckItem? item)
    {
        if (!SetProperty(ref _selected, item, nameof(Selected))) return;
        Revisions = item is { IsPublic: true } && _catalog != null
            ? _catalog.Decks.Where(d => d.Id == item.Id).OrderByDescending(d => d.Revision).ToArray() : [];
        OnPropertyChanged(nameof(Revisions));
        Show(item);
    }

    private void Show(DeckItem? item)
    {
        Current = item;
        if (CopySource == null) CopyName = item?.Name ?? "";
        OnPropertyChanged(nameof(Current));
        OnPropertyChanged(nameof(OpeningText));
        OnPropertyChanged(nameof(GuideText));
        OnPropertyChanged(nameof(CreditText));
        OnPropertyChanged(nameof(HasDeck));
        OnPropertyChanged(nameof(Comparison));
    }

    public void ShowRevision(PublishedDeck entry)
    {
        if (Revisions.Contains(entry)) Show(FromEntry(entry));
    }

    public void ToggleComparison()
    {
        _pinned = _pinned == null ? Current : null;
        OnPropertyChanged(nameof(PinText));
        OnPropertyChanged(nameof(Comparison));
    }

    public void ToggleFavorite(bool acknowledge = false)
    {
        if (Current is not { Entry: { } deck } item) return;
        var favorites = new Dictionary<string, int>(_favorites);
        if (item.Favorite && !acknowledge) favorites.Remove(deck.Id);
        else favorites[deck.Id] = Revisions.Max(d => d.Revision);
        try { _store.Save("deck-favorites", favorites); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        { Status = "无法保存收藏，请检查配置目录权限。"; return; }
        _favorites = favorites;
        Status = acknowledge ? "已查看新版，本地副本保持原样。" : item.Favorite ? "已取消收藏。" : "已收藏，更新时会提示。";
        Rebuild();
    }

    public void BeginCopy()
    {
        CopySource = Current;
        CopyName = CopySource?.Name ?? "";
        OnPropertyChanged(nameof(CopySource));
    }

    public void EndCopy()
    {
        CopySource = null;
        CopyName = Current?.Name ?? "";
        OnPropertyChanged(nameof(CopySource));
    }

    public void SaveCopy()
    {
        if ((CopySource ?? Current) is not { } source) return;
        Status = string.IsNullOrWhiteSpace(CopyName) ? "请填写本地牌组名称。" : Tracker.SaveFromHub(CopyName.Trim(), source.Code);
    }

    public bool LoadTracker() => Current != null && Tracker.PreviewFromHub(Current.Name, Current.Code);
    public DeckSubmissionViewModel Draft(DeckItem? seed = null)
    {
        EnsureData();
        return new(Tracker.Library, _catalog, seed);
    }
}
