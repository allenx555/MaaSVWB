using System.Text.Json;
using System.Text.RegularExpressions;

namespace MaaSVWB.Desktop.Services;

public sealed record DungeonProfile(string Id, string Name, string Description, bool HasDeck, string? RecommendedCode)
{
    public const string DefaultId = "default_midrange";
    private const string NightmareId = "aggro_nightmare";
    public bool CanCopyDeck => DeckCatalog.IsLongCode(RecommendedCode);
    public static bool SupportsAutomaticSelection(IReadOnlyList<DungeonProfile> profiles) =>
        profiles.Any(p => p.Id == DefaultId) && profiles.Any(p => p.Id == NightmareId);
    internal static string? RecommendedDeckCode(IReadOnlyList<DungeonProfile> profiles) =>
        profiles.FirstOrDefault(p => p.Id == NightmareId && p.CanCopyDeck)?.RecommendedCode;
    public static string? RecommendedDeckText(IReadOnlyList<DungeonProfile> profiles) =>
        RecommendedDeckCode(profiles) is { } code
            ? $"#快梦#\n#无限制#\n#梦魇#\n{code}\n#在游戏中点击【卡牌】-【新牌组】-【使用牌组码】进行粘贴 #"
            : null;
    private Dictionary<string, int>? InitialCards { get; init; }

    internal bool MatchesDeck(DeckPreview deck, TrackerLibrary library)
    {
        if (!HasDeck || RecommendedCode == null || InitialCards == null || !deck.Valid) return false;
        var recommended = library.Parse(RecommendedCode);
        return recommended.Valid && DeckCatalog.Fingerprint(recommended) == DeckCatalog.Fingerprint(deck)
            && InitialCards.Count == deck.Counts.Count
            && InitialCards.All(c => deck.Counts.GetValueOrDefault(c.Key) == c.Value);
    }

    private static Dictionary<string, int>? ReadCards(JsonElement deck)
    {
        var cards = new Dictionary<string, int>();
        foreach (var row in deck.EnumerateArray())
            if (row.ValueKind != JsonValueKind.Object ||
                !row.TryGetProperty("card_id", out var id) || id.ValueKind != JsonValueKind.String ||
                !row.TryGetProperty("copies", out var count) || count.ValueKind != JsonValueKind.Number ||
                !count.TryGetInt32(out var copies) || copies <= 0 || !cards.TryAdd(id.GetString()!, copies))
                return null;
        return cards;
    }

    public static IReadOnlyList<DungeonProfile> Load(string projectRoot)
    {
        var folder = Path.Combine(projectRoot, "assets", "battle", "profiles");
        if (!Directory.Exists(folder)) folder = Path.Combine(projectRoot, "battle", "profiles");
        var profiles = new List<DungeonProfile>();
        try
        {
            foreach (var path in Directory.EnumerateFiles(folder, "*.json"))
            {
                try
                {
                    var id = Path.GetFileNameWithoutExtension(path);
                    if (!Regex.IsMatch(id, @"^[a-z0-9][a-z0-9_-]{0,63}$") || new FileInfo(path).Length > 1_048_576)
                        continue;
                    using var document = JsonDocument.Parse(File.ReadAllBytes(path));
                    var root = document.RootElement;
                    // Presentation metadata only; Python validates the full profile before play.
                    if (root.GetProperty("id").GetString() != id ||
                        !root.GetProperty("schema_version").TryGetInt32(out var version) || version != 1 ||
                        root.GetProperty("cards").ValueKind != JsonValueKind.Object) continue;
                    var name = root.GetProperty("name").GetString();
                    if (string.IsNullOrWhiteSpace(name)) continue;
                    var hasDeck = root.GetProperty("deck").GetArrayLength() > 0;
                    var midrange = root.TryGetProperty("strategy", out var strategy) && strategy.GetString() == "midrange";
                    if (midrange == hasDeck) continue;
                    var description = root.TryGetProperty("description", out var text) ? text.GetString() : null;
                    var code = root.TryGetProperty("recommended_deck_code", out var value) ? value.GetString() : null;
                    profiles.Add(new(id, I18n.Catalog($"profile.{id}.name", name),
                        string.IsNullOrWhiteSpace(description) ? Tr("dungeonProfile.noDescriptionStrategy")
                            : I18n.Catalog($"profile.{id}.description", description),
                        hasDeck, code is { Length: <= 512 } ? code : null)
                    {
                        InitialCards = ReadCards(root.GetProperty("deck"))
                    });
                }
                catch (Exception e) when (e is JsonException or KeyNotFoundException or InvalidOperationException
                                            or IOException or UnauthorizedAccessException)
                {
                    // A malformed custom profile must not hide the other choices.
                }
            }
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { return []; }

        return profiles.OrderByDescending(p => p.Id == DefaultId).ThenBy(p => p.Id, StringComparer.Ordinal).ToArray();
    }
}
