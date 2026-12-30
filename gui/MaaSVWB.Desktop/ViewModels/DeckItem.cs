using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed record DeckCard(CardInfo Card, int Copies, string ArtDirectory, byte[]? PackedArt, string ArtRevision)
    : ICardArtwork
{
    public bool ShowArt => true;
    public string ImageId => Card.ImageId;
    public string Type => Card.Type switch { "follower" => "随从", "spell" => "法术", "amulet" => "护符", _ => "其他" };
    public string Hint => $"{Card.Title}  ·  {Card.BaseCost} 费{Type}  ·  {Copies} 张";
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
        Summary = $"40 张 · {Cards.Length} 种   随从 {Count("follower")}   法术 {Count("spell")}   护符 {Count("amulet")}";
        var costs = new int[9];
        foreach (var card in Cards) costs[Math.Min(8, card.Card.BaseCost)] += card.Copies;
        var maxCost = Math.Max(1, costs.Max());
        Curve = costs.Select((n, i) => new CostBar(i == 8 ? "8+" : i.ToString(), n, 34d * n / maxCost)).ToArray();
        var profile = profiles.FirstOrDefault(p => p.MatchesDeck(preview, tracker.Library));
        Strategy = profile != null ? $"专属策略 · {profile.Name}"
            : Format == "无限制" && profiles.Any(p => p.Id == DungeonProfile.DefaultId)
                ? "可尝试通用中速 · 未验证" : "手动使用";
        Exclusive = profile != null;
        SearchText = string.Join('\n', Cards.Select(c => $"{c.Card.Title} {string.Join(' ', c.Card.Aliases)}"));
    }

    public string Name { get; }
    public DeckPreview Preview { get; }
    public PublishedDeck? Entry { get; }
    public string Code => Preview.Code;
    public string Id => Entry?.Id ?? "";
    public string Reference => Entry == null ? "" : $"{Id}@{Entry.Revision}";
    public string Key => Entry == null ? Name + "\n" + Code : Reference;
    public string Leader => DeckCatalog.Leader(Code);
    public string Format => DeckCatalog.Format(Code);
    public string Strategy { get; }
    public bool Exclusive { get; }
    public bool Favorite { get; }
    public bool Updated { get; }
    public bool IsPublic => Entry != null;
    public string Source => Entry == null ? "本地" : Entry.Community ? "社区投稿" : "维护者";
    public string Tagline => Entry == null ? $"{Leader} · {Format}" : $"{Leader} · {Format} · {Entry.Style} · {Entry.Purpose}";
    public string Byline => Entry == null ? "仅保存在本机" : $"{Entry.Author}  ·  {Entry.Updated:yyyy-MM-dd}  ·  {Id}";
    public string Metadata => Entry == null ? "本地预览" :
        $"{Reference}  ·  {Entry.Region}  ·  {Source}  ·  {Entry.Author}  ·  {Entry.Updated:yyyy-MM-dd}" +
        (Entry.Game.Length > 0 ? $"  ·  游戏 {Entry.Game}" : "");
    public string FavoriteText => Favorite ? "★ 已收藏" : "☆ 收藏";
    public string Share => $"【MaaSVWB】{Name}  {Reference}\n{Tagline}\n" +
        (Entry == null ? "" : $"{Entry.Author} · {Entry.Summary}\n") + Code;
    public string Portal => "https://shadowverse-wb.com/chs/deck/detail/?hash=" + Uri.EscapeDataString(Code);
    public string Summary { get; }
    public DeckCard[] Cards { get; }
    public DeckCard[] FeaturedCards { get; }
    public CostBar[] Curve { get; }
    private string SearchText { get; }

    public bool Matches(string query) =>
        $"{Name}\n{Reference}\n{Entry?.Author}\n{Tagline}\n{Strategy}\n{SearchText}".Contains(query, StringComparison.OrdinalIgnoreCase);

    public string DifferenceFrom(DeckItem other)
    {
        var same = Preview.Counts.Sum(p => Math.Min(p.Value, other.Preview.Counts.GetValueOrDefault(p.Key)));
        if (same == 40) return "40 张牌完全相同。";
        static string Extra(DeckItem source, DeckItem target) => string.Join("、", source.Cards
            .Select(c => (c.Card.Title, Count: c.Copies - target.Preview.Counts.GetValueOrDefault(c.Card.Id)))
            .Where(p => p.Count > 0).Select(p => $"{p.Title} ×{p.Count}"));
        return $"相同 {same}/40 张，从「{other.Name}」换到「{Name}」\n\n移除  {Extra(other, this)}\n\n加入  {Extra(this, other)}";
    }
}
