using System.Text.Json;
using System.Text.RegularExpressions;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public sealed record CardInfo(string Id, string DeckCodeId, string? Name, int BaseCost, string? ImageId,
    string[] Aliases)
{
    public string Title => Name ?? $"未命名 · {DeckCodeId}";
}

public sealed record DeckPreview(string Code, Dictionary<string, int> Counts, string Message, bool Valid);

public sealed class TrackerLibrary
{
    private static readonly Regex CodePattern = new(@"^[0-9]+\.[0-9]+(?:\.[A-Za-z0-9_-]+)+$");
    private readonly Dictionary<string, CardInfo> _byCode = [];
    private readonly Dictionary<string, CardInfo> _byId = [];
    private readonly string _version;

    public TrackerLibrary(string project)
    {
        var path = Path.Combine(project, "assets", "cards", "index.json");
        if (!File.Exists(path)) path = Path.Combine(project, "cards", "index.json");
        try
        {
            using var document = JsonDocument.Parse(File.ReadAllBytes(path));
            var root = document.RootElement;
            if (root.GetProperty("schema_version").GetInt32() != 1)
                throw new JsonException("不支持的卡牌索引版本");
            _version = root.GetProperty("snapshot").GetString() ?? "";
            var cards = root.GetProperty("cards").Deserialize<CardInfo[]>(TrackerSnapshot.Json);
            if (cards is not { Length: > 0 }) throw new JsonException("卡牌目录为空");
            foreach (var card in cards)
            {
                if (card is not { Id.Length: > 0, DeckCodeId.Length: > 0, Aliases: not null }
                    || !_byCode.TryAdd(card.DeckCodeId, card))
                    throw new JsonException("重复或无效的卡牌短码");
                _byId.TryAdd(card.Id, card);
            }
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException
                                      or InvalidOperationException or KeyNotFoundException)
        {
            _byCode.Clear();
            _byId.Clear();
            _version = $"卡牌目录加载失败，{ex.Message}";
        }
    }

    public CardInfo? Find(string id) => _byId.GetValueOrDefault(id);

    public DeckPreview Parse(string text)
    {
        if (_byCode.Count == 0) return new("", [], _version, false);
        var codes = text.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries)
            .Where(t => CodePattern.IsMatch(t)).Take(2).ToArray();
        if (codes.Length != 1) return new("", [], "请粘贴一份完整的 40 张牌组码", false);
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
        var message = $"{parts.Length} 张 · {counts.Count} 种";
        if (parts.Length != 40) message += " · 需要 40 张";
        if (missing.Count != 0) message += $" · 未收录 {string.Join("、", missing.Take(5))}";
        if (unnamed != 0) message += $" · {unnamed} 张缺少名称，无法按卡名识别";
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
