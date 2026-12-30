using System.Net;
using System.Text.Json;
using System.Text.Json.Nodes;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    // Also used by the dry-run publisher. Validate the exact bytes the desktop will load.
    private static int ValidateDecks(string root, string path, string? previous)
    {
        try
        {
            var library = new TrackerLibrary(root);
            DeckCatalog Read(string file) => DeckCatalog.Read(File.ReadAllBytes(file), library);
            var next = Read(path);
            if (previous != null) DeckFeed.CheckUpgrade(Read(previous), next);
            Console.WriteLine($"Deck catalog {next.Version}: {next.Latest.Count()} lists, " +
                $"{next.Decks.Length} revisions, {next.Collections.Length} collections.");
            return 0;
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or JsonException or UnauthorizedAccessException)
        {
            Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }

    private static TrackerViewModel HubTracker(string dir) =>
        new(_source, "", new TrackerStore(dir), _ => throw new Exception("unexpected start"),
            () => throw new Exception("unexpected stop"), _ => throw new Exception("unexpected input"),
            Path.Combine(dir, "cards"));

    private static Task DeckHubBrowsing()
    {
        using var fixture = new Fixture("tracker");
        var tracker = HubTracker(fixture.Root);
        var hub = tracker.Hub;
        hub.Open(false);
        var main = hub.Results.Single(d => d.Id == "SV-0001");
        var variant = hub.Results.Single(d => d.Id == "SV-0003");
        Check(main.Exclusive && !variant.Exclusive && main.Cards.Length == 15 &&
            main.Curve.Select(c => c.Count).SequenceEqual(new[] { 0, 9, 26, 3, 2, 0, 0, 0, 0 }), "Wrong deck or strategy");
        hub.Query = "莉莉姆";
        Check(hub.Results.Contains(main) && hub.Results.Contains(variant), "Card search failed");
        hub.Leader = 1;
        Check(!hub.HasDeck, "Filters were not combined");
        hub.ResetFilters();
        hub.Query = "sc-0002";
        Check(hub.Results.Length == 2, "Collection lookup failed");
        hub.Section = 1;
        hub.Collection = hub.Collections.Single(c => c.Id == "SC-0002");
        hub.Selected = main;
        hub.ToggleComparison();
        hub.Selected = variant;
        Check(hub.Comparison.Contains("34/40") && hub.Comparison.Contains("幽冥中尉 ×3"), "Comparison reversed or wrong");
        hub.ToggleFavorite();
        hub.Section = 2;
        Check(hub.Results.Single().Favorite && hub.Current?.Id == variant.Id, "Favorite disappeared");
        hub.SaveCopy();
        Check(tracker.SavedDecks.Single().Code == variant.Code && tracker.DeckCode == "", "Saving changed preview");
        hub.Query = "sv-0001@1";
        hub.CopyName = variant.Name;
        hub.SaveCopy();
        Check(tracker.SavedDecks.Length == 2 && tracker.SavedDecks.Any(d => d.Name == variant.Name && d.Code == variant.Code),
            "Collision overwrote a local deck");
        hub.SaveCopy();
        Check(tracker.SavedDecks.Length == 2 && hub.LoadTracker() && tracker.DeckCode == main.Code && tracker.Total == 40,
            "Duplicate save or preview failed");
        tracker.Begin(true);
        hub.Query = "SV-0002";
        hub.SaveCopy();
        Check(!hub.LoadTracker() && tracker.DeckCode == main.Code && tracker.SavedDecks.Length == 2,
            "Live deck or saved lists were overwritten");
        tracker.End("test");
        tracker.IsBusy = true;
        Check(!hub.LoadTracker(), "Busy tracker accepted a deck");
        tracker.IsBusy = false;
        var reopened = HubTracker(fixture.Root).Hub;
        reopened.Open(false);
        reopened.Section = 2;
        Check(reopened.Results.Single().Id == variant.Id, "Favorite did not persist");
        reopened.Section = 3;
        Check(reopened.Results.Length == 2 && !reopened.Current!.IsPublic, "Local copies lost");
        var separate = HubTracker(Path.Combine(fixture.Root, "steam")).Hub;
        separate.Open(false);
        separate.Section = 2;
        Check(!separate.HasDeck && separate.Tracker.SavedDecks.Length == 0, "Profile leaked");
        separate.Query = main.Share;
        Check(separate.Current?.Code == main.Code, "Share did not round trip");
        separate.Query = main.Portal;
        Check(separate.Current?.Code == main.Code && !separate.Current.IsPublic, "Portal preview failed");
        separate.Query = main.Code + "\n" + variant.Code;
        Check(!separate.HasDeck, "Ambiguous share accepted");
        return Task.CompletedTask;
    }

    private static Task DeckHubSubmissions()
    {
        using var fixture = new Fixture("tracker");
        var tracker = HubTracker(fixture.Root);
        var hub = tracker.Hub;
        hub.Open(false);
        var draft = hub.Draft();
        draft.Input = "private-account-name\n" + hub.Current!.Code + "\nprivate-log";
        draft.Name = "测试 & 练习";
        draft.Summary = "用来测试分享。";
        Check(!draft.CanSubmit && draft.Warning.Contains(hub.Current.Id), "Missing duplicate warning or consent gate");
        draft.Consent = true;
        Check(draft.CanSubmit && !draft.Body.Contains("private-") && draft.CardList.Contains("莉莉姆"),
            "Shared unrelated data or missing preview");
        var link = draft.FormUri(out var paste);
        Check(!paste && link.Host == "github.com" && link.Query.Contains("template=cn-deck.yaml")
            && Uri.UnescapeDataString(link.Query).EndsWith("&deck=" + draft.Body), "Broken prefilled issue form");
        draft.Guide = new string('牌', 1200);
        Check(!draft.CanSubmit, "Editing a confirmed submission kept consent");
        draft.Consent = true;
        Check(!draft.FormUri(out paste).Query.Contains("&deck=") && paste, "Long submission truncated into a URL");
        var payload = JsonNode.Parse(draft.Body)!.AsObject();
        payload["id"] = "SV-8888";
        payload["revision"] = 1;
        payload["updated"] = "2026-12-30";
        var catalog = DeckFeed.Bundled(tracker.Library);
        var accepted = payload.Deserialize<PublishedDeck>(DeckCatalog.Json)!;
        byte[] Bytes(DeckCatalog file) => JsonSerializer.SerializeToUtf8Bytes(file, DeckCatalog.Json);
        DeckCatalog.Read(Bytes(catalog with { Decks = [accepted], Collections = [] }), tracker.Library);
        void Reject(byte[] bytes)
        {
            try { DeckCatalog.Read(bytes, tracker.Library); }
            catch (Exception ex) when (ex is JsonException or InvalidDataException) { return; }
            throw new Exception("Invalid deck snapshot accepted");
        }
        Reject(Bytes(catalog with { Decks = [.. catalog.Decks, accepted] }));
        Reject(Bytes(catalog with { Collections = [new("SC-0001", "空引用", ["SV-8888"])] }));
        Reject(Bytes(catalog with { Decks = [.. catalog.Decks, null!] }));
        Reject(Bytes(catalog with { Decks = [accepted with { Code = Deck + ".cfgE" }], Collections = [] }));
        Reject(Bytes(catalog with { Decks = [accepted with { Code = "3.5." + accepted.Code[4..] }], Collections = [] }));
        Reject(new byte[DeckCatalog.MaxBytes + 1]);
        var node = JsonNode.Parse(Bytes(catalog))!;
        node["decks"]![0]!["strategy"] = "untrusted";
        Reject(JsonSerializer.SerializeToUtf8Bytes(node));
        draft.Input = Deck.Replace("cfgE", "cfTu");
        draft.Consent = true;
        Check(!draft.CanSubmit && draft.Details.Contains("超过"), "Alternate art bypassed copy limit");
        draft.Input = "1234";
        draft.Consent = true;
        Check(!draft.CanSubmit && draft.Body.Length == 0, "Temporary code accepted");
        return Task.CompletedTask;
    }

    private static async Task DeckHubUpdates()
    {
        using var fixture = new Fixture("tracker");
        var tracker = HubTracker(fixture.Root);
        var original = DeckFeed.Bundled(tracker.Library);
        var old = original.Latest.Single(d => d.Id == "SV-0001");
        var updated = old with { Revision = 2, Code = Deck, Name = "巫师测试稿", Community = true };
        var next = original with { Version = original.Version + 1, Decks = [.. original.Decks, updated] };
        static byte[] Bytes(DeckCatalog file) => JsonSerializer.SerializeToUtf8Bytes(file, DeckCatalog.Json);
        var body = Bytes(next);
        using var client = new HttpClient(new ResourceHost(uri =>
        {
            Check(uri.AbsoluteUri == "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/heads/deck-resources/library.json",
                "Unexpected resource URL");
            return new(HttpStatusCode.OK) { Content = new ByteArrayContent(body) };
        }));
        var directory = Path.Combine(fixture.Root, "feed");
        var feed = new DeckFeed(directory, client);
        var hub = new DeckHubViewModel(tracker, new TrackerStore(fixture.Root), feed, DungeonProfile.Load(_source));
        hub.Open(false);
        hub.Query = old.Id;
        hub.ToggleFavorite();
        hub.SaveCopy();
        await hub.UpdateAsync(null);
        Check(hub.Version == next.Version && hub.Current is { Updated: true, Exclusive: false, Code: Deck }
            && tracker.SavedDecks.Single().Code == old.Code, "Update did not leave the local copy alone");
        hub.ShowRevision(old);
        Check(hub.Current!.Code == old.Code && hub.Current.Share.Contains("SV-0001@1"), "History reference moved");
        hub.SaveCopy();
        Check(hub.Current!.Code == old.Code, "Saving historical content jumped to a different version");
        hub.Query = "SV-0001@2";
        Check(hub.Current!.Code == Deck, "Explicit revision lookup retained previous history");
        hub.ToggleFavorite(true);
        Check(hub.Current!.Favorite && !hub.Current.Updated, "Acknowledgment lost favorite");
        body = Bytes(original);
        await hub.UpdateAsync(null);
        Check(hub.Version == next.Version, "Rolled back to an old version");
        body = Bytes(next with { Version = next.Version + 1, Decks = [.. original.Decks, updated with { Code = Alternate }] });
        await hub.UpdateAsync(null);
        Check(hub.Version == next.Version && hub.FeedStatus.Contains("保留"), "Changed historical code accepted");
        body = Bytes(next with { Version = next.Version + 1, Decks = next.Decks.Where(d => d != old).ToArray() });
        await hub.UpdateAsync(null);
        Check(hub.Version == next.Version && hub.FeedStatus.Contains("保留"), "Missing revision accepted");
        body = new byte[DeckCatalog.MaxBytes + 1];
        await hub.UpdateAsync(null);
        Check(feed.Load(tracker.Library, out _).Version == next.Version, "Bad feed destroyed valid cache");
        var local = Path.Combine(fixture.Root, "manual.json");
        File.WriteAllBytes(local, Bytes(next with { Version = next.Version + 2 }));
        await hub.UpdateAsync(local);
        Check(hub.Version == next.Version + 2, "Manual import failed");
        File.WriteAllText(Path.Combine(directory, "library.json"), "{");
        Check(feed.Load(tracker.Library, out _).Version == original.Version, "Corrupt cache broke offline fallback");
    }
}
