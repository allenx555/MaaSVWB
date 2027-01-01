using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using System.Text.Json;

namespace MaaSVWB.Desktop.ViewModels;

/// <summary>One state shared by the tracker tab and overlay. Only the runner mutates a live ledger.</summary>
public sealed partial class TrackerViewModel
    : ViewModelBase
{
    private TrackerLibrary _library;
    private readonly TrackerStore _store;
    private readonly string _legacyArtDirectory;
    private readonly Func<TrackerEdit, bool> _send;
    private readonly List<RelayCommand> _actions = [];
    private readonly HashSet<string> _retired = [];
    private bool _active, _standalone, _isBusy;
    private TrackerSnapshot? _snapshot;
    private string _status = Tr("tracker.deckPreviewTrackingHasNotStarted");
    private string _deckCode, _deckName = "", _artDirectory, _cardQuery = "";
    private int _sortIndex;
    private double _opacity;
    private bool _clickThrough, _showArt;
    private CardOption? _selectedCard;
    private TrackerRow[] _rows = [];
    private readonly List<RelayCommand> _rowButtons = [];
    private DeckPreview _preview;
    private bool _settingsChanged;

    public TrackerViewModel(string root, string deckCode, TrackerStore store, Func<string, Task> start,
        Action stop, Func<TrackerEdit, bool> send, string? resourceCache = null, CardResourceFeed? feed = null)
    {
        _library = new(root);
        _store = store;
        _send = send;
        _deckCode = deckCode;
        _preview = _library.Parse(deckCode);
        var defaults = Path.GetFullPath(Path.Combine(root, "..", "SVWBData-dev", "Base", "cards", "png", "wizard2"));
        var preferences = Read<TrackerPreferences>("preferences");
        _root = root;
        _cache = resourceCache ?? Path.Combine(Environment.GetFolderPath(
            Environment.SpecialFolder.LocalApplicationData), "MaaSVWB", "card-resources");
        _feed = feed ?? new CardResourceFeed();
        _checkCardUpdates = preferences?.CheckCardUpdates ?? false;
        _autoDownloadCards = preferences?.AutoDownloadCards ?? false;
        CheckResources = new(() => CheckResourcesAsync(false));
        DownloadResources = new(DownloadResourcesAsync);
        _artDirectory = preferences?.ArtDirectory ?? "";
        _legacyArtDirectory = preferences is null && Directory.Exists(defaults) ? defaults : "";
        _sortIndex = Math.Clamp(preferences?.SortIndex ?? 0, 0, 2);
        _opacity = Math.Clamp(preferences?.Opacity ?? .92, .25, 1);
        _showArt = preferences?.ShowArt ?? true;
        SavedDecks = (Read<SavedDeck[]>("decks") ?? []).Where(d => d is { Name.Length: > 0, Code.Length: > 0 }).ToArray();
        _selectedDeck = SavedDecks.FirstOrDefault(d => d.Code == _preview.Code) ?? SavedDecks.FirstOrDefault();
        if (_selectedDeck?.Code == _preview.Code) _deckName = _selectedDeck.Name;
        Records = [Live, .. (Read<TrackerRecord[]>("history") ?? [])
            .Where(r => r is { SessionId.Length: > 0, History: not null } && r.History.All(e => e is not null))
            .Take(30)];
        StartCommand = new(() => start(_preview.Code), () => CanEdit && _preview.Valid);
        StopCommand = Action(stop, () => _active && _standalone);
        ParseCommand = Action(Preview, () => CanEdit);
        SaveDeckCommand = Action(SaveDeck, () => CanEdit && _preview.Valid && !string.IsNullOrWhiteSpace(DeckName));
        DeleteDeckCommand = Action(DeleteDeck, () => CanEdit && SelectedDeck is not null);
        LoadDeckCommand = Action(LoadDeck, () => CanEdit && SelectedDeck is not null);
        ApplyMatchCommand = Action(() => Send("select", code: SelectedMatch!.Code), () => CanApplyMatch);
        UndoCommand = Action(() => Send("undo"), () => CanRecord && _snapshot!.CanUndo);
        NextTurnCommand = Action(() => Send("next_turn"), () => CanRecord);
        ConfirmOpponentCommand = Action(() => Send("confirm_opponent", _snapshot!.OpponentHint),
            () => HasOpponentHint && CanRecord);
        PlayedCommand = Register("played");
        OverdrawCommand = Register("overdraw");
        ReturnedCommand = Register("returned");
        GeneratedCommand = Register("generated");
        OpponentCommand = Register("opponent");
        BuildRows();
        RefreshChoices();
    }

    private RelayCommand Action(Action perform, Func<bool> enabled)
    {
        var command = new RelayCommand(() => { if (enabled()) perform(); }, enabled);
        _actions.Add(command);
        return command;
    }

    private RelayCommand Register(string kind) =>
        Action(() => Send(kind, SelectedCard!.CardId), () => CanRecord && SelectedCard is not null);

    public AsyncCommand StartCommand { get; }
    public RelayCommand StopCommand { get; }
    public RelayCommand ParseCommand { get; }
    public RelayCommand SaveDeckCommand { get; }
    public RelayCommand DeleteDeckCommand { get; }
    public RelayCommand LoadDeckCommand { get; }
    public RelayCommand ApplyMatchCommand { get; }
    public RelayCommand UndoCommand { get; }
    public RelayCommand NextTurnCommand { get; }
    public RelayCommand PlayedCommand { get; }
    public RelayCommand OverdrawCommand { get; }
    public RelayCommand GeneratedCommand { get; }
    public RelayCommand ReturnedCommand { get; }
    public RelayCommand OpponentCommand { get; }
    public RelayCommand ConfirmOpponentCommand { get; }

    public bool CanEdit => !IsBusy && !_active;
    public bool CanRecord => _active && _standalone && SelectedRecord == Live
        && _snapshot is { SessionId.Length: > 0, State: not ("ended" or "stopped" or "mulligan") };
    public bool IsBusy
    {
        get => _isBusy;
        set { if (SetProperty(ref _isBusy, value)) RefreshCommands(); }
    }
    public string Status { get => _status; private set => SetProperty(ref _status, value); }
    public string DeckCode
    {
        get => _deckCode;
        set { if (CanEdit && SetProperty(ref _deckCode, value ?? "")) Preview(); }
    }
    public string ParseStatus => _preview.Message;
    public int Total => _snapshot?.Total ?? _preview.Counts.Values.Sum();
    public string PendingText => _snapshot switch
    {
        { PendingLoss: > 0, PendingGain: > 0 } s => Tr("tracker.confirmCards", s.PendingLoss, s.PendingGain),
        { PendingLoss: > 0 } s => Tr("tracker.confirmFewerUseMarkCardsOut", s.PendingLoss),
        { PendingGain: > 0 } s => Tr("tracker.confirmExtraUseMarkCards", s.PendingGain),
        _ => "",
    };
    public string OpponentHint => _library.Find(_snapshot?.OpponentHint ?? "")?.Title ?? "";
    public bool HasOpponentHint => CanRecord && OpponentHint.Length > 0;
    public IReadOnlyList<TrackerRow> Entries => _rows;

    public int SortIndex
    {
        get => _sortIndex;
        set { if (value is >= 0 and <= 2 && SetProperty(ref _sortIndex, value)) DisplayChanged(); }
    }
    public bool ShowArt
    {
        get => _showArt;
        set { if (SetProperty(ref _showArt, value)) DisplayChanged(); }
    }
    public string ArtDirectory
    {
        get => _artDirectory;
        set { if (SetProperty(ref _artDirectory, value ?? "")) DisplayChanged(); }
    }
    public double OverlayOpacity
    {
        get => _opacity;
        set { if (double.IsFinite(value) && SetProperty(ref _opacity, Math.Clamp(value, .25, 1))) _settingsChanged = true; }
    }
    public bool ClickThrough { get => _clickThrough; set => SetProperty(ref _clickThrough, value); }
    private void DisplayChanged()
    {
        _settingsChanged = true;
        BuildRows();
    }

    public void SavePreferences()
    {
        if (_settingsChanged && Save("preferences", new TrackerPreferences(ArtDirectory, ShowArt, SortIndex, OverlayOpacity,
                CheckCardUpdates, AutoDownloadCards)))
            _settingsChanged = false;
    }

    public void Begin(bool standalone)
    {
        _retired.Clear();
        _snapshot = null;
        _active = true;
        _standalone = standalone;
        SelectedRecord = Live;
        Status = Tr("tracker.connectingWaitingMatch");
        RefreshSnapshot();
    }

    public void Apply(TrackerSnapshot snapshot)
    {
        if (!_active || _retired.Contains(snapshot.SessionId)) return;
        var previous = _snapshot;
        if (previous?.SessionId == snapshot.SessionId && snapshot.Sequence <= previous.Sequence) return;
        if (previous != null && previous.SessionId != snapshot.SessionId)
        {
            _retired.Add(previous.SessionId);
            Archive(previous);
        }
        _snapshot = snapshot;
        if (_standalone && snapshot.SelectedCode.Length > 0 && snapshot.SelectedCode != _preview.Code)
        {
            _deckCode = snapshot.SelectedCode;
            _preview = _library.Parse(_deckCode);
            DeckName = SavedDecks.FirstOrDefault(d => d.Code == _deckCode)?.Name ?? "";
            OnPropertyChanged(nameof(DeckCode));
            OnPropertyChanged(nameof(ParseStatus));
        }
        Status = $"{snapshot.Reason} · {DateTime.Now:HH:mm:ss}";
        if (snapshot.State == "ended") Archive(snapshot);
        RefreshSnapshot();
    }

    public void End(string message)
    {
        if (!_active) return;
        _active = false;
        Status = Tr("tracker.lastRecordKept", message);
        if (_snapshot != null) Archive(_snapshot);
        if (_pendingPack != null) ActivatePack(_pendingPack);
        RefreshCommands();
        SavePreferences();
    }

    private void Send(string kind, string id = "", string code = "")
    {
        if (_snapshot is null || !_active || !_standalone) return;
        if (!_send(new(_snapshot.SessionId, kind, id, code))) Status = Tr("tracker.notSentTrackingStoppedDisconnected");
    }

    private void Preview()
    {
        _snapshot = null;
        _preview = _library.Parse(DeckCode);
        Status = Tr("tracker.deckPreviewTrackingHasNotStarted");
        OnPropertyChanged(nameof(ParseStatus));
        RefreshSnapshot();
    }

    private void RefreshSnapshot()
    {
        OnPropertyChanged(nameof(Total));
        OnPropertyChanged(nameof(PendingText));
        OnPropertyChanged(nameof(OpponentHint));
        BuildRows();
        UpdateMatches();
        RefreshHistory();
        RefreshCommands();
    }

    private void RefreshCommands()
    {
        OnPropertyChanged(nameof(CanEdit));
        OnPropertyChanged(nameof(CanRecord));
        OnPropertyChanged(nameof(CanApplyMatch));
        OnPropertyChanged(nameof(HasOpponentHint));
        StartCommand.RaiseCanExecuteChanged();
        foreach (var button in _actions) button.RaiseCanExecuteChanged();
        foreach (var button in _rowButtons) button.RaiseCanExecuteChanged();
    }

    private void BuildRows()
    {
        var rows = new List<TrackerRow>();
        var directory = EffectiveArtDirectory;
        _rowButtons.Clear();
        void Add(string id, int min, int max, string? fallback = null)
        {
            var card = _library.Find(id);
            RelayCommand Adjust(string kind, bool valid)
            {
                bool Enabled() => CanRecord && valid;
                var command = new RelayCommand(() => { if (Enabled()) Send(kind, id); }, Enabled);
                _rowButtons.Add(command);
                return command;
            }
            var imageId = card?.ImageId ?? "";
            rows.Add(new(id, card?.Title ?? fallback ?? id.TrimStart('?'), card?.BaseCost, imageId,
                min, max, directory, ShowArt, Adjust("plus", card != null), Adjust("minus", card != null && max > 0),
                ActivePack?.FindArt(imageId), ActivePack?.Sha256 ?? ""));
        }
        if (_snapshot is { Ranges.Count: > 0 } live)
            foreach (var (id, range) in live.Ranges) Add(id, range[0], range[1]);
        else if (_snapshot is { } legacy)
            foreach (var item in legacy.Entries) Add("", item.Count, item.Count, item.Name);
        else if (!_active || _standalone)
            foreach (var (id, count) in _preview.Counts) Add(id, count, count);
        _rows = (SortIndex switch
        {
            1 => rows.OrderBy(r => r.Name),
            2 => rows.OrderByDescending(r => r.Max).ThenByDescending(r => r.Min),
            _ => rows.OrderBy(r => r.Cost ?? int.MaxValue),
        }).ThenBy(r => r.Name).ToArray();
        OnPropertyChanged(nameof(Entries));
        if (CardQuery.Length == 0) RefreshChoices();
    }

    private T? Read<T>(string name)
    {
        try { return _store.Read<T>(name); }
        catch (Exception e) when (e is IOException or JsonException or UnauthorizedAccessException)
        {
            Status = Tr("tracker.cannotReadTrackerData", name, e.Message);
            return default;
        }
    }

    private bool Save<T>(string name, T data)
    {
        try { _store.Save(name, data); return true; }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException)
        {
            Status = Tr("tracker.couldNotSaveTrackerData", e.Message);
            return false;
        }
    }
}
