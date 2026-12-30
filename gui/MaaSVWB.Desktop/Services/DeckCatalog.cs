using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace MaaSVWB.Desktop.Services;

// The feed contains only text and deck codes. Never accept strategy IDs, commands or art paths.
public sealed record PublishedDeck(string Id, int Revision, DateOnly Updated, string Name, string Code,
    string Author, string Region, string Purpose, string Style, string Summary,
    string Game = "", string Opening = "", string Guide = "", string Credit = "",
    string Changes = "", bool Community = false, bool Featured = false);

public sealed record DeckCollection(string Id, string Name, string[] Decks)
{
    public override string ToString() => $"{Name}  ·  {Decks.Length} 套";
}

public sealed record DeckCatalog(int Schema, long Version, DeckCollection[] Collections, PublishedDeck[] Decks)
{
    public const int MaxBytes = 2 * 1024 * 1024;
    public static readonly string[] Classes = ["精灵", "皇家护卫", "巫师", "龙族", "梦魇", "主教", "超越者"];
    public static readonly string[] Formats = ["指定系列", "无限制"];
    public static readonly string[] Regions = ["国服", "国际服", "双服", "未核实"];
    public static readonly string[] Purposes = ["天梯", "地城", "日常", "新手", "娱乐", "比赛"];
    public static readonly string[] Styles = ["快攻", "中速", "控制", "组合技", "其他"];
    internal static readonly JsonSerializerOptions Json = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow,
        AllowDuplicateProperties = false,
        RespectNullableAnnotations = true,
        RespectRequiredConstructorParameters = true,
        MaxDepth = 8,
    };

    [JsonIgnore]
    public IEnumerable<PublishedDeck> Latest => Decks.GroupBy(d => d.Id).Select(g => g.MaxBy(d => d.Revision)!);

    public static string Format(string code) => Formats[code[0] - '1'];
    public static string Leader(string code) => Classes[code[2] - '1'];

    public static string Fingerprint(DeckPreview preview) => preview.Code[..3] + ":" +
        string.Join(',', preview.Counts.OrderBy(k => k.Key, StringComparer.Ordinal).Select(k => $"{k.Key}x{k.Value}"));

    // A portal URL can be inspected offline. Only extract its hash, never request a pasted URL.
    public static DeckPreview Parse(TrackerLibrary cards, string input)
    {
        if (input.Length > 8192) return new("", [], "分享内容过长，请只粘贴一份牌组。", false);
        var text = input.Trim();
        if (Uri.TryCreate(text, UriKind.Absolute, out var uri) && uri.Scheme == "https" &&
            uri.Host == "shadowverse-wb.com" && uri.AbsolutePath.EndsWith("/deck/detail/", StringComparison.Ordinal))
        {
            var hashes = uri.Query.TrimStart('?').Split('&').Where(p => p.StartsWith("hash=", StringComparison.Ordinal));
            text = string.Join(" ", hashes.Select(p => Uri.UnescapeDataString(p[5..])));
        }
        var parsed = cards.Parse(text);
        if (!parsed.Valid) return parsed;
        if (!Regex.IsMatch(parsed.Code, @"^[12]\.[1-7]\."))
            return parsed with { Valid = false, Message = "暂不支持这份牌组的赛制或职业。" };
        if (parsed.Counts.Values.Any(n => n > 3))
            return parsed with { Valid = false, Message = "同一张牌合并异画后超过 3 张。" };
        return parsed;
    }

    public static DeckCatalog Read(byte[] bytes, TrackerLibrary cards)
    {
        var catalog = ReadSnapshot(bytes);
        catalog.ValidateCards(cards);
        return catalog;
    }

    // The cache is shared by profiles with potentially different card indexes. Its version and
    // revision history must still be available when a newer card cannot be previewed here.
    internal static DeckCatalog ReadSnapshot(byte[] bytes)
    {
        if (bytes.Length > MaxBytes) throw new InvalidDataException("牌组文件超过 2 MB。");
        var data = JsonSerializer.Deserialize<DeckCatalog>(bytes, Json);
        if (data is not { Schema: 1, Version: > 0, Decks.Length: > 0 and <= 3000, Collections.Length: <= 200 })
            throw new InvalidDataException("牌组库版本或条目数量无效。");

        var ids = new HashSet<string>();
        var revisions = new HashSet<(string, int)>();
        foreach (var deck in data.Decks)
        {
            if (deck is null || !Regex.IsMatch(deck.Id, @"\ASV-[0-9]{4,8}\z") ||
                deck.Revision is < 1 or > 99999 || !revisions.Add((deck.Id, deck.Revision)) ||
                deck.Updated == default || !Text(deck.Name, 48) || !Text(deck.Author, 40) ||
                !Text(deck.Summary, 300) || !Text(deck.Game, 32, true) || !Text(deck.Opening, 500, true) ||
                !Text(deck.Guide, 4000, true) || !Text(deck.Credit, 500, true) || !Text(deck.Changes, 300, true) ||
                !Regions.Contains(deck.Region) || !Purposes.Contains(deck.Purpose) || !Styles.Contains(deck.Style))
                throw new InvalidDataException($"牌组 {deck?.Id} 的编号、版本或内容无效。");
            if (!Regex.IsMatch(deck.Code, @"\A[12]\.[1-7](?:\.[A-Za-z0-9_-]{4,5}){40}\z"))
                throw new InvalidDataException($"{deck.Id} 需要一份完整的 40 张牌组长码。");
            ids.Add(deck.Id);
        }
        var collections = new HashSet<string>();
        foreach (var group in data.Collections)
        {
            if (group is null || !Regex.IsMatch(group.Id, @"\ASC-[0-9]{4,8}\z") || !collections.Add(group.Id) ||
                !Text(group.Name, 48) || group.Decks is not { Length: > 0 and <= 500 } ||
                group.Decks.Distinct().Count() != group.Decks.Length || !group.Decks.All(ids.Contains))
                throw new InvalidDataException("合集编号、名称或引用的牌组无效。");
        }
        return data;
    }

    internal void ValidateCards(TrackerLibrary cards)
    {
        var lists = new Dictionary<string, string>();
        foreach (var deck in Decks)
        {
            var preview = Parse(cards, deck.Code);
            if (!preview.Valid || preview.Code != deck.Code)
                throw new InvalidDataException($"{deck.Id} 长码无效，请核对牌表或更新卡牌资源。{preview.Message}");
            var key = Fingerprint(preview);
            if (lists.TryGetValue(key, out var previous) && previous != deck.Id)
                throw new InvalidDataException($"{deck.Id} 与 {previous} 的牌表相同。");
            lists[key] = deck.Id;
        }
    }

    private static bool Text(string value, int limit, bool optional = false) =>
        value.Length <= limit && (optional || !string.IsNullOrWhiteSpace(value)) &&
        !value.Any(c => char.IsControl(c) && c is not ('\r' or '\n' or '\t'));
}
