using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class TrackerViewModel
{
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
        var decks = SavedDecks.Where(d => !string.Equals(d.Name, saved.Name, StringComparison.OrdinalIgnoreCase))
            .Append(saved).OrderBy(d => d.Name).ToArray();
        if (!Save("decks", decks)) return;
        SavedDecks = decks;
        OnPropertyChanged(nameof(SavedDecks));
        SelectedDeck = saved;
        Status = $"已保存「{saved.Name}」";
        UpdateMatches();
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
        Status = "已移除保存的牌组，当前牌组码仍可重新保存";
        UpdateMatches();
    }

    private void UpdateMatches()
    {
        var hand = _snapshot?.OpeningHand;
        var candidates = hand == null || !_standalone ? [] : _library.Matches(SavedDecks, hand).ToArray();
        var mismatch = hand?.Any(c => _preview.Counts.GetValueOrDefault(c.Key) < c.Value) == true;
        MatchStatus = hand is not { Count: > 0 } || !_standalone ? ""
            : (mismatch ? "初次识别与当前牌组不符 · " : "") + (candidates.Length switch
            {
                0 => SavedDecks.Length > 0 ? "没有匹配的已存牌组" : "尚未保存牌组",
                1 => $"起手匹配「{candidates[0].Name}」",
                _ => $"起手符合 {candidates.Length} 套，请核对牌组",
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
