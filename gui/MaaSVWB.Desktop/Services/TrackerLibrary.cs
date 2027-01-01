using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public sealed record CardInfo(string Id, string DeckCodeId, [property: JsonRequired] string? Name,
    [property: JsonRequired] int BaseCost, string ImageId, string[] Aliases, string Type)
{
    public string Title => Name ?? Tr("trackerLibrary.untitled", DeckCodeId);
}

public sealed record DeckPreview(string Code, Dictionary<string, int> Counts, string Message, bool Valid);

public sealed class TrackerLibrary
{
    private static readonly Regex CodePattern = new(@"^[0-9]+\.[0-9]+(?:\.[A-Za-z0-9_-]+)+$");
    private readonly Dictionary<string, CardInfo> _byCode = [];
    private readonly Dictionary<string, CardInfo> _byId = [];
    private readonly string _version;

    internal static string IndexPath(string project)
    {
        var path = Path.Combine(project, "assets", "cards", "index.json");
        return File.Exists(path) ? path : Path.Combine(project, "cards", "index.json");
    }

    public string Snapshot => _version;

    public TrackerLibrary(string project, byte[]? index = null)
    {
        try
        {
            using var document = JsonDocument.Parse(index ?? File.ReadAllBytes(IndexPath(project)));
            var root = document.RootElement;
            if (!root.GetProperty("schema_version").TryGetInt32(out var schema) || schema != 1)
                throw new JsonException(Tr("trackerLibrary.unsupportedCardIndexVersion"));
            _version = root.GetProperty("snapshot").GetString() ?? "";
            if (string.IsNullOrWhiteSpace(_version) || _version.Length > 128) throw new JsonException(Tr("trackerLibrary.invalidCardVersion"));
            var cards = root.GetProperty("cards").Deserialize<CardInfo[]>(TrackerSnapshot.Json);
            if (cards is not { Length: > 0 }) throw new JsonException(Tr("trackerLibrary.emptyCardLibrary"));
            foreach (var card in cards)
            {
                if (card is not { Id.Length: > 0 and <= 16, DeckCodeId.Length: 4 or 5, Aliases: not null,
                        ImageId.Length: > 0 and <= 16, BaseCost: >= 0, Type: "follower" or "amulet" or "spell" or "other" }
                    || !card.Id.All(char.IsAsciiDigit) || !card.ImageId.All(char.IsAsciiDigit)
                    || !card.DeckCodeId.All(c => char.IsAsciiLetterOrDigit(c) || c is '_' or '-')
                    || card.Name != null && string.IsNullOrWhiteSpace(card.Name)
                    || card.Aliases.Any(string.IsNullOrWhiteSpace) || card.Aliases.Contains(card.Name)
                    || card.Aliases.Distinct().Count() != card.Aliases.Length
                    || !_byCode.TryAdd(card.DeckCodeId, card))
                    throw new JsonException(Tr("trackerLibrary.duplicateInvalidCardShortCode"));
                if (!_byId.TryAdd(card.Id, card))
                {
                    var other = _byId[card.Id];
                    if (other.Name != card.Name || other.Type != card.Type || other.BaseCost != card.BaseCost
                        || !other.Aliases.SequenceEqual(card.Aliases))
                        throw new JsonException(Tr("trackerLibrary.nameAliasesTypeCostDifferSame"));
                }
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException
                                      or InvalidOperationException or KeyNotFoundException)
        {
            _byCode.Clear();
            _byId.Clear();
            _version = Tr("trackerLibrary.couldNotLoadCardLibrary", ex.Message);
        }
    }

    public static string ValidateIndex(byte[] index, byte[] baseline)
    {
        var updated = new TrackerLibrary("", index);
        if (updated._byCode.Count == 0) throw new InvalidDataException(updated.Snapshot);
        var original = new TrackerLibrary("", baseline);
        if (original._byCode.Count == 0 || original._byCode.Any(pair =>
                updated._byCode.GetValueOrDefault(pair.Key)?.Id != pair.Value.Id))
            throw new InvalidDataException(Tr("trackerLibrary.packRemovedChangedExistingCardShort"));
        return updated.Snapshot;
    }

    public CardInfo? Find(string id) => _byId.GetValueOrDefault(id);

    public DeckPreview Parse(string text)
    {
        if (_byCode.Count == 0) return new("", [], _version, false);
        var codes = text.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries)
            .Where(t => CodePattern.IsMatch(t)).ToArray();
        // A game version such as 11.11.0 also matches CodePattern. Keep partial previews for a lone
        // token, but disambiguate shares by the two header fields and 40 card IDs before parsing.
        if (codes.Length > 1) codes = codes.Where(t => t.Count(c => c == '.') == 41).Take(2).ToArray();
        if (codes.Length != 1) return new("", [], Tr("trackerLibrary.pasteCompleteCardDeckCode"), false);
        var parts = codes[0].Split('.')[2..];
        Dictionary<string, int> counts = [];
        HashSet<string> missing = [];
        int unnamed = 0;
        foreach (var code in parts)
        {
            var card = _byCode.GetValueOrDefault(code);
            if (card is null) missing.Add(code);
            else if (card.Name is null) unnamed++;
            var id = card?.Id ?? "?" + code;
            counts[id] = counts.GetValueOrDefault(id) + 1;
        }
        var message = Tr("trackerLibrary.cardsDistinct", parts.Length, counts.Count);
        if (parts.Length != 40) message += Tr("trackerLibrary.required");
        if (missing.Count != 0) message += Tr("trackerLibrary.missing", string.Join("、", missing.Take(5)));
        if (unnamed != 0) message += Tr("trackerLibrary.cardsHaveNoNameCannotBe", unnamed);
        return new(codes[0], counts, $"{message} · {_version}", parts.Length == 40 && missing.Count == 0);
    }

    public IEnumerable<SavedDeck> Matches(IEnumerable<SavedDeck> decks, IReadOnlyDictionary<string, int> hand)
    {
        if (hand.Count == 0) yield break;
        foreach (var deck in decks)
        {
            var parsed = Parse(deck.Code);
            if (parsed.Valid && hand.All(c => c.Value > 0 && parsed.Counts.GetValueOrDefault(c.Key) >= c.Value))
                yield return deck;
        }
    }

    public CardOption[] Search(string query, IEnumerable<string> deck)
    {
        var q = query.Trim();
        if (_byCode.TryGetValue(q, out var hit))
            return [new(hit.Id, $"{hit.BaseCost} · {hit.Title}")];
        var cards = q.Length == 0
            ? deck.Select(Find).OfType<CardInfo>()
            : _byId.Values.Where(c => c.Title.Contains(q, StringComparison.OrdinalIgnoreCase)
                || c.Aliases.Any(a => a.Contains(q, StringComparison.OrdinalIgnoreCase))
                || c.Id == q || c.DeckCodeId == q);
        return cards.OrderByDescending(c => c.Title == q).ThenBy(c => c.BaseCost).ThenBy(c => c.Title)
            .Take(80).Select(c => new CardOption(c.Id, $"{c.BaseCost} · {c.Title}")).ToArray();
    }
}
