using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;

namespace MaaSVWB.Desktop.Services;

// The feed contains only text and deck codes. Never accept strategy IDs, commands or art paths.
public sealed record PublishedDeck(string Id, int Revision, DateOnly Updated, string Name, string Code,
    string Author, string Region, string Summary, string Style = "",
    string Game = "", string Opening = "", string Guide = "", string Credit = "",
    string Changes = "", bool Community = false, bool Featured = false, string SourceTag = "");

public sealed record DeckCatalog(int Schema, long Version, PublishedDeck[] Decks)
{
    public const int MaxBytes = 2 * 1024 * 1024;
    public static readonly string[] Classes = ["精灵", "皇家护卫", "巫师", "龙族", "梦魇", "主教", "超越者"];
    public static readonly string[] Formats = ["指定", "无限制"];
    public static readonly string[] Regions = ["国服", "国际服", "双服", "未核实"];
    public static readonly string[] Styles = ["快攻", "中速", "变速", "组合技", "控制"];
    public static readonly string[] SourceTags = ["超凡", "AI 竞技场"];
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
    internal static bool IsLongCode(string? code) =>
        code != null && Regex.IsMatch(code, @"\A[12]\.[1-7](?:\.[A-Za-z0-9_-]{4,5}){40}\z");

    internal static string PortalUrl(string code) =>
        "https://shadowverse-wb.com/chs/deck/detail/?hash=" + Uri.EscapeDataString(code);

    public static string Fingerprint(DeckPreview preview) => preview.Code[..3] + ":" +
        string.Join(',', preview.Counts.OrderBy(k => k.Key, StringComparer.Ordinal).Select(k => $"{k.Key}x{k.Value}"));

    // A portal URL can be inspected offline. Only extract its hash, never request a pasted URL.
    public static DeckPreview Parse(TrackerLibrary cards, string input)
    {
        if (input.Length > 8192) return new("", [], Tr("hub.pasteTooLong"), false);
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
            return parsed with { Valid = false, Message = Tr("hub.unsupported") };
        if (parsed.Counts.Values.Any(n => n > 3))
            return parsed with { Valid = false, Message = Tr("hub.tooMany") };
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
        if (bytes.Length > MaxBytes) throw new InvalidDataException(Tr("hub.fileLimit"));
        var data = JsonSerializer.Deserialize<DeckCatalog>(bytes, Json);
        if (data is not { Schema: 1, Version: > 0, Decks.Length: > 0 and <= 3000 })
            throw new InvalidDataException(Tr("hub.badCatalog"));

        var revisions = new HashSet<(string, int)>();
        foreach (var deck in data.Decks)
        {
            if (deck is null || !Regex.IsMatch(deck.Id, @"\ASV-[0-9]{4,8}\z") ||
                deck.Revision is < 1 or > 99999 || !revisions.Add((deck.Id, deck.Revision)) ||
                deck.Updated == default || !Text(deck.Name, 48) || !Text(deck.Author, 40) ||
                !Text(deck.Summary, 300) || !Text(deck.Game, 32, true) || !Text(deck.Opening, 500, true) ||
                !Text(deck.Guide, 4000, true) || !Text(deck.Credit, 500, true) || !Text(deck.Changes, 300, true) ||
                !Regions.Contains(deck.Region) || (deck.Style != "" && !Styles.Contains(deck.Style)) ||
                (deck.SourceTag != "" && !SourceTags.Contains(deck.SourceTag)))
                throw new InvalidDataException(Tr("hub.badEntry", deck?.Id));
            if (!IsLongCode(deck.Code))
                throw new InvalidDataException(Tr("hub.fullCode", deck.Id));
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
                throw new InvalidDataException(Tr("hub.badCode", deck.Id, preview.Message));
            var key = Fingerprint(preview);
            if (lists.TryGetValue(key, out var previous) && previous != deck.Id)
                throw new InvalidDataException(Tr("hub.duplicate", deck.Id, previous));
            lists[key] = deck.Id;
        }
    }

    private static bool Text(string value, int limit, bool optional = false) =>
        value.Length <= limit && (optional || !string.IsNullOrWhiteSpace(value)) &&
        !value.Any(c => char.IsControl(c) && c is not ('\r' or '\n' or '\t'));
}
