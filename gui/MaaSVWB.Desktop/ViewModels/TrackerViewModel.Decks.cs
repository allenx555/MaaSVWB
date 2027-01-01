using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class TrackerViewModel
{
    private DeckHubViewModel? _hub;
    internal bool UpdatingResources => ResourceBusy || _hub?.Updating == true;
    public DeckHubViewModel Hub => _hub ??= new(this, _store, new DeckFeed(Path.Combine(_cache, "deck-hub")),
        DungeonProfile.Load(_root), _resourceLifetime.Token);
    internal TrackerLibrary Library => _library;
    internal string EffectiveArtDirectory => ActivePack is null && ArtDirectory.Length == 0 ? _legacyArtDirectory : ArtDirectory;

    internal bool PreviewFromHub(string name, string code)
    {
        if (!CanEdit || !_library.Parse(code).Valid) return false;
        SelectedRecord = Live;
        SelectedDeck = SavedDecks.FirstOrDefault(d => d.Code == code);
        DeckName = SelectedDeck?.Name ?? AvailableName(name);
        if (DeckCode == code) Preview();
        else DeckCode = code;
        return true;
    }

    private string AvailableName(string name)
    {
        var next = name;
        for (var i = 2; SavedDecks.Any(d => string.Equals(d.Name, next, StringComparison.OrdinalIgnoreCase)); i++)
            next = $"{name} ({i})";
        return next;
    }

    internal string SaveFromHub(string name, string code)
    {
        if (!CanEdit) return Tr("hub.busy");
        if (!_library.Parse(code).Valid) return Tr("hub.updateCards");
        if (SavedDecks.FirstOrDefault(d => d.Code == code) is { } existing) return Tr("hub.exists", existing.Name);
        var copy = new SavedDeck(AvailableName(name), code);
        return StoreDeck(copy) ? Tr("hub.savedLocal", copy.Name) : Status;
    }

    public SavedDeck[] SavedDecks { get; private set; }
    private SavedDeck? _selectedDeck, _selectedMatch;
    private string _matchStatus = "";
    public SavedDeck[] MatchDecks { get; private set; } = [];
    public bool HasMatches => MatchDecks.Length != 0;
    public bool CanApplyMatch => SelectedRecord == Live && _standalone && _active
        && _snapshot is { CanSwitch: true, Turn: 1 } && SelectedMatch is not null && SelectedMatch.Code != _preview.Code;
    public string MatchStatus { get => _matchStatus; private set => SetProperty(ref _matchStatus, value); }
    public SavedDeck? SelectedDeck
    {
        get => _selectedDeck;
        set { if (SetProperty(ref _selectedDeck, value)) RefreshCommands(); }
    }
    public SavedDeck? SelectedMatch
    {
        get => _selectedMatch;
        set { if (SetProperty(ref _selectedMatch, value)) RefreshCommands(); }
    }
    public string DeckName
    {
        get => _deckName;
        set { if (SetProperty(ref _deckName, value ?? "")) SaveDeckCommand.RaiseCanExecuteChanged(); }
    }

    private void SaveDeck()
    {
        var saved = new SavedDeck(DeckName.Trim(), _preview.Code);
        if (!StoreDeck(saved)) return;
        SelectedDeck = saved;
        Status = Tr("tracker.saved2", saved.Name);
    }

    private bool StoreDeck(SavedDeck saved)
    {
        var decks = SavedDecks.Where(d => !string.Equals(d.Name, saved.Name, StringComparison.OrdinalIgnoreCase))
            .Append(saved).OrderBy(d => d.Name).ToArray();
        if (!Save("decks", decks)) return false;
        SavedDecks = decks;
        OnPropertyChanged(nameof(SavedDecks));
        UpdateMatches();
        return true;
    }

    private void LoadDeck()
    {
        if (SelectedDeck is not { } deck) return;
        DeckName = deck.Name;
        if (DeckCode == deck.Code) Preview();
        else DeckCode = deck.Code;
    }

    private void DeleteDeck()
    {
        var decks = SavedDecks.Where(d => d != SelectedDeck).ToArray();
        if (!Save("decks", decks)) return;
        SavedDecks = decks;
        OnPropertyChanged(nameof(SavedDecks));
        SelectedDeck = SavedDecks.FirstOrDefault();
        Status = Tr("tracker.deckRemovedYouCanSaveCode");
        UpdateMatches();
    }

    private void UpdateMatches()
    {
        var hand = _snapshot?.OpeningHand;
        var candidates = hand == null || !_standalone ? [] : _library.Matches(SavedDecks, hand).ToArray();
        var mismatch = hand?.Any(c => _preview.Counts.GetValueOrDefault(c.Key) < c.Value) == true;
        MatchStatus = hand is not { Count: > 0 } || !_standalone ? ""
            : (mismatch ? Tr("tracker.firstReadingDiffersFromDeck") : "") + (candidates.Length switch
            {
                0 => SavedDecks.Length > 0 ? Tr("tracker.noSavedDeckMatches") : Tr("tracker.noDecksSaved"),
                1 => Tr("tracker.openingHandMatches", candidates[0].Name),
                _ => Tr("tracker.openingHandMatchesDecksCheckDeck", candidates.Length),
            });
        if (MatchDecks.SequenceEqual(candidates)) return;
        var previous = SelectedMatch;
        MatchDecks = candidates;
        OnPropertyChanged(nameof(MatchDecks));
        OnPropertyChanged(nameof(HasMatches));
        SelectedMatch = candidates.FirstOrDefault(d => d == previous) ??
            (candidates.Length == 1 ? candidates[0] : candidates.FirstOrDefault(d => d.Code == _preview.Code));
    }

    public string CardQuery
    {
        get => _cardQuery;
        set { if (SetProperty(ref _cardQuery, value ?? "")) RefreshChoices(); }
    }
    public CardOption[] CardChoices { get; private set; } = [];
    public CardOption? SelectedCard
    {
        get => _selectedCard;
        set { if (SetProperty(ref _selectedCard, value)) RefreshCommands(); }
    }

    private void RefreshChoices()
    {
        var choices = _library.Search(CardQuery, _rows.Select(r => r.CardId));
        if (CardChoices.SequenceEqual(choices)) return;
        var previous = SelectedCard;
        CardChoices = choices;
        OnPropertyChanged(nameof(CardChoices));
        SelectedCard = choices.FirstOrDefault(c => c == previous) ?? (choices.Length == 1 ? choices[0] : null);
    }
}
