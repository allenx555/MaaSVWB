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
    private DeckItem? _selected;
    private string _query = "", _status = "", _feedStatus = "", _copyName = "";
    private int _section, _leader, _format;
    private bool _opened, _initialized, _oldestFirst;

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
    public string[] Sections { get; } = [Tr("hub.all"), Tr("hub.favorites"), Tr("hub.localDecks")];
    public string[] Leaders { get; } = [Tr("hub.allClasses"), .. DeckCatalog.Classes.Select(DeckLabels.Display)];
    public string[] Formats { get; } = [Tr("hub.allFormats"), .. DeckCatalog.Formats.Select(DeckLabels.Display)];
    public string DateOrder => _oldestFirst ? Tr("hub.oldest") : Tr("hub.newest");
    public int Section
    {
        get => _section;
        set
        {
            if (value < 0 || value >= Sections.Length || !SetProperty(ref _section, value)) return;
            OnPropertyChanged(nameof(ShowSort));
            ResetFilters();
        }
    }
    public bool ShowSort => Section != 2;
    public string Query { get => _query; set { if (SetProperty(ref _query, value ?? "")) Filter(queryChanged: true); } }
    public int Leader { get => _leader; set { if (value >= 0 && value < Leaders.Length && SetProperty(ref _leader, value)) Filter(); } }
    public int Format { get => _format; set { if (value >= 0 && value < Formats.Length && SetProperty(ref _format, value)) Filter(); } }
    public DeckItem[] Results { get; private set; } = [];
    public DeckItem? Selected
    {
        get => _selected;
        set { if (value != null && Results.Contains(value)) Select(value); }
    }
    public DeckItem? Current { get; private set; }
    // Quick actions on the selected row follow the revision shown in the details pane.
    internal DeckItem? DeckForAction(DeckItem? row) => row != null && row != Selected ? row : Current;
    public PublishedDeck[] Revisions { get; private set; } = [];
    public bool HasDeck => Current != null;
    public string OpeningText => Current?.Entry?.Opening is { Length: > 0 } text ? text : Tr("hub.noOpening");
    public string GuideText => Current?.Entry?.Guide is { Length: > 0 } text ? text : Tr("hub.noGuide");
    public string CreditText => Current?.Entry?.Credit is { Length: > 0 } text ? text : Tr("hub.empty");
    public string EmptyText { get; private set; } = "";
    public string ResultInfo
    {
        get
        {
            var n = _published.Count(d => d.Updated);
            return Tr("hub.count", Results.Length) + (n > 0 ? Tr("hub.updates", n) : "");
        }
    }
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
        { Status = Tr("hub.readFailed"); }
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
        { FeedStatus = Tr("hub.loadFailed", ex.Message); }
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
        FeedStatus = localPath == null ? Tr("hub.checking") : Tr("hub.validating");
        try
        {
            var next = localPath == null ? await _feed.RefreshAsync(Tracker.Library, _catalog, _lifetime)
                : await _feed.ImportAsync(Tracker.Library, _catalog, localPath, _lifetime);
            if (next != null && next.Version > Version)
            {
                _catalog = next;
                Rebuild();
            }
            FeedStatus = next == null ? Tr("hub.current", Version) : Tr("hub.loaded", Version);
        }
        catch (OperationCanceledException) { FeedStatus = Tr("hub.timeout", Version); }
        catch (Exception ex) when (ex is HttpRequestException or IOException or InvalidDataException or JsonException
            or UnauthorizedAccessException or ArgumentException or NotSupportedException)
        { FeedStatus = Tr("hub.kept", Version, (ex is InvalidDataException ? ex.Message : Tr("hub.updateFailed"))); }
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
        _leader = _format = 0;
        _oldestFirst = false;
        foreach (var p in new[] { nameof(Query), nameof(Leader), nameof(Format), nameof(DateOrder) }) OnPropertyChanged(p);
        Filter();
    }

    public void ToggleDateOrder()
    {
        if (!ShowSort) return;
        _oldestFirst = !_oldestFirst;
        OnPropertyChanged(nameof(DateOrder));
        Filter();
    }

    private void Filter(bool queryChanged = false)
    {
        var query = Query.Trim();
        IEnumerable<DeckItem> items = Section switch
        {
            1 => _published.Where(d => d.Favorite),
            2 => _local,
            _ => _published,
        };
        EmptyText = Section switch
        {
            1 when !_published.Any(d => d.Favorite) => Tr("hub.noFavorites"),
            2 when _local.Length == 0 => Tr("hub.noLocal"),
            _ => Tr("hub.noMatch"),
        };
        if (Regex.IsMatch(query, @"(?:^|\s)\d+\.\d+\.") || query.StartsWith("https://", StringComparison.OrdinalIgnoreCase))
        {
            var parsed = DeckCatalog.Parse(Tracker.Library, query);
            EmptyText = parsed.Message;
            items = parsed.Valid ? [new DeckItem(Tracker, parsed, Tr("hub.temporary"), null, _profiles)] : [];
        }
        else if (Regex.IsMatch(query, @"^SV-[0-9]{4,8}(?:@[0-9]{1,5})?$", RegexOptions.IgnoreCase))
        {
            var parts = query.ToUpperInvariant().Split('@');
            var entry = _catalog?.Decks.Where(d => d.Id == parts[0] && (parts.Length == 1 || d.Revision.ToString() == parts[1]))
                .MaxBy(d => d.Revision);
            items = entry == null ? [] : [FromEntry(entry)];
        }
        else
        {
            items = items.Where(d => (Format == 0 || d.Format == DeckCatalog.Formats[Format - 1]) &&
                (Leader == 0 || d.Leader == DeckCatalog.Classes[Leader - 1]) && (query.Length == 0 || d.Matches(query)));
            if (ShowSort)
            {
                // IDs are allocated sequentially and can grow past four digits on the same date.
                var chronological = items.OrderBy(d => d.Entry!.Updated).ThenBy(d => int.Parse(d.Id.AsSpan(3)));
                items = _oldestFirst ? chronological : chronological.Reverse();
            }
        }
        var key = Selected?.Key;
        // A new lookup chooses its requested revision. Rebuilding the same lookup keeps the user's choice.
        var historical = !queryChanged && Current != Selected ? Current?.Entry : null;
        Results = items.ToArray();
        OnPropertyChanged(nameof(Results));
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
    }

    public void ShowRevision(PublishedDeck entry)
    {
        if (Revisions.Contains(entry)) Show(FromEntry(entry));
    }

    public void ToggleFavorite(bool acknowledge = false)
    {
        if (Current is not { Entry: { } deck } item) return;
        var favorites = new Dictionary<string, int>(_favorites);
        if (item.Favorite && !acknowledge) favorites.Remove(deck.Id);
        else favorites[deck.Id] = Revisions.Max(d => d.Revision);
        try { _store.Save("deck-favorites", favorites); }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException)
        { Status = Tr("hub.saveFailed"); return; }
        _favorites = favorites;
        Status = acknowledge ? Tr("hub.acknowledged") : item.Favorite ? Tr("hub.removed") : Tr("hub.added");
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
        Status = string.IsNullOrWhiteSpace(CopyName) ? Tr("hub.enterName") : Tracker.SaveFromHub(CopyName.Trim(), source.Code);
    }

    public bool LoadTracker() => Current != null && Tracker.PreviewFromHub(Current.Name, Current.Code);
    public DeckSubmissionViewModel Draft(DeckItem? seed = null)
    {
        EnsureData();
        return new(Tracker.Library, _catalog, seed);
    }
}
