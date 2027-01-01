using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

// The deck library and submission form use fixed values for these fields.
internal static class DeckLabels
{
    internal static string Display(string value) => value switch
    {
        "精灵" => Tr("hub.forest"), "皇家护卫" => Tr("hub.sword"), "巫师" => Tr("hub.rune"),
        "龙族" => Tr("hub.dragon"), "梦魇" => Tr("hub.abyss"), "主教" => Tr("hub.haven"),
        "超越者" => Tr("hub.portal"), "指定" => Tr("hub.rotation"), "无限制" => Tr("hub.unlimited"),
        "快攻" => Tr("hub.aggro"), "中速" => Tr("hub.midrange"), "变速" => Tr("hub.tempo"),
        "组合技" => Tr("hub.combo"), "控制" => Tr("hub.control"),
        "国服" => Tr("hub.cn"), "国际服" => Tr("hub.global"), "双服" => Tr("hub.both"),
        "AI 竞技场" => Tr("hub.aiArena"), "未核实" => Tr("hub.unverified"), _ => value
    };
}

public sealed record DeckCard(CardInfo Card, int Copies, string ArtDirectory, byte[]? PackedArt, string ArtRevision)
    : ICardArtwork
{
    public bool ShowArt => true;
    public string ImageId => Card.ImageId;
    public string Type => Card.Type switch { "follower" => Tr("hub.follower"), "spell" => Tr("hub.spell"), "amulet" => Tr("hub.amulet"), _ => Tr("hub.other") };
    public string Hint => Tr("hub.cardHint", Card.Title, Card.BaseCost, Type, Copies);
}

public sealed record CostBar(string Label, int Count, double Height);

public sealed class DeckItem
{
    public DeckItem(TrackerViewModel tracker, DeckPreview preview, string name, PublishedDeck? entry,
        IReadOnlyList<DungeonProfile> profiles, int favoriteRevision = 0)
    {
        Name = name;
        Preview = preview;
        Entry = entry;
        Tags = new[] { Format, Leader, entry?.Style, entry?.SourceTag }.OfType<string>()
            .Where(tag => tag.Length > 0).Select(DeckLabels.Display).ToArray();
        Favorite = favoriteRevision > 0;
        Updated = entry != null && Favorite && favoriteRevision < entry.Revision;
        Cards = preview.Counts.Select(pair =>
        {
            var card = tracker.Library.Find(pair.Key)!;
            return new DeckCard(card, pair.Value, tracker.EffectiveArtDirectory,
                tracker.ActivePack?.FindArt(card.ImageId), tracker.ActivePack?.Sha256 ?? "");
        }).OrderBy(c => c.Card.BaseCost).ThenBy(c => c.Card.Title).ToArray();
        FeaturedCards = Cards.OrderByDescending(c => c.Copies).ThenByDescending(c => c.Card.BaseCost).Take(3).ToArray();
        int Count(string type) => Cards.Where(c => c.Card.Type == type).Sum(c => c.Copies);
        Summary = Tr("hub.composition", Cards.Length, Count("follower"), Count("spell"), Count("amulet"));
        var costs = new int[9];
        foreach (var card in Cards) costs[Math.Min(8, card.Card.BaseCost)] += card.Copies;
        var maxCost = Math.Max(1, costs.Max());
        Curve = costs.Select((n, i) => new CostBar(i == 8 ? "8+" : i.ToString(), n, 34d * n / maxCost)).ToArray();
        var profile = profiles.FirstOrDefault(p => p.MatchesDeck(preview, tracker.Library));
        Strategy = profile != null ? Tr("hub.strategyMatch", profile.Name)
            : Format == "无限制" && profiles.Any(p => p.Id == DungeonProfile.DefaultId)
                ? Tr("hub.tryDefault") : Tr("hub.manual");
        Exclusive = profile != null;
        SearchText = string.Join('\n', Cards.Select(c => $"{c.Card.Title} {string.Join(' ', c.Card.Aliases)}"));
    }

    public string Name { get; }
    public DeckPreview Preview { get; }
    public PublishedDeck? Entry { get; }
    public string Code => Preview.Code;
    public string Id => Entry?.Id ?? "";
    public string Reference => Entry == null ? "" : $"{Id}@{Entry.Revision}";
    public string Key => Entry?.Id ?? Name + "\n" + Code;
    public string Leader => DeckCatalog.Leader(Code);
    public string Format => DeckCatalog.Format(Code);
    public string Strategy { get; }
    public bool Exclusive { get; }
    public bool Favorite { get; }
    public bool Updated { get; }
    public bool IsPublic => Entry != null;
    public string Source => Entry == null ? Tr("hub.local") : Entry.Community ? Tr("hub.community") : Tr("hub.maintainer");
    public string[] Tags { get; }
    private string Tagline => string.Join(" · ", Tags);
    public string Byline => Entry == null ? Tr("hub.deviceOnly") : $"{Entry.Author}  ·  {Entry.Updated:yyyy-MM-dd}  ·  {Id}";
    public string Metadata => Entry == null ? Tr("hub.localPreview") :
        $"{Reference}  ·  {DeckLabels.Display(Entry.Region)}  ·  {Source}  ·  {Entry.Author}  ·  {Entry.Updated:yyyy-MM-dd}" +
        (Entry.Game.Length > 0 ? Tr("hub.version", Entry.Game) : "");
    public string FavoriteText => Favorite ? Tr("hub.saved") : Tr("hub.favorite");
    public string Share => $"【MaaSVWB】{Name}  {Reference}\n{Tagline}\n" +
        (Entry == null ? "" : $"{Entry.Author} · {Entry.Summary}\n") + Tr("hub.cnLong") + "\n" + Code;
    public string Portal => DeckCatalog.PortalUrl(Code);
    public string Summary { get; }
    public DeckCard[] Cards { get; }
    public DeckCard[] FeaturedCards { get; }
    public CostBar[] Curve { get; }
    private string SearchText { get; }

    public bool Matches(string query) =>
        $"{Name}\n{Reference}\n{Entry?.Author}\n{Tagline}\n{Format} {Leader} {Entry?.Style} {Entry?.SourceTag}\n{Strategy}\n{SearchText}".Contains(query, StringComparison.OrdinalIgnoreCase);
}
