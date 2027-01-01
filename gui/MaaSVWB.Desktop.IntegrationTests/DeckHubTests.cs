using System.Net;
using System.Text.Json;
using System.Text.Json.Nodes;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using SkiaSharp;

internal static partial class Program
{
    private static byte[] DeckBytes(DeckCatalog catalog) => JsonSerializer.SerializeToUtf8Bytes(catalog, DeckCatalog.Json);

    private static void CheckDeckPublication(DeckCatalog bundled, DeckCatalog next)
    {
        // Publishing the bundled snapshot itself is valid, but a different snapshot needs a new
        // version and must upgrade the decks already available in offline installations.
        if (next.Version == bundled.Version && DeckBytes(bundled).SequenceEqual(DeckBytes(next))) return;
        DeckFeed.CheckUpgrade(bundled, next);
    }

    // Also used by the dry-run publisher. Validate the exact bytes the desktop will load.
    private static int ValidateDecks(string root, string path, string? previous)
    {
        try
        {
            var library = new TrackerLibrary(root);
            DeckCatalog Read(string file) => DeckCatalog.Read(File.ReadAllBytes(file), library);
            var next = Read(path);
            // Read the source file: an incremental build can retain an older embedded resource
            // when a maintainer copies a library with its original timestamp.
            CheckDeckPublication(Read(Path.Combine(root, "assets", "decks", "library.json")), next);
            if (previous != null) DeckFeed.CheckUpgrade(Read(previous), next);
            Console.WriteLine($"Deck catalog {next.Version}: {next.Latest.Count()} lists, {next.Decks.Length} revisions.");
            return 0;
        }
        catch (Exception ex) when (ex is IOException or InvalidDataException or JsonException or UnauthorizedAccessException)
        {
            Console.Error.WriteLine(ex.Message);
            return 1;
        }
    }

    private const string MainId = "SV-99000001", VariantId = "SV-99000002";
    private static string HubCache(string dir) => Path.Combine(dir, "cards", "deck-hub");

    // Keep the actual bundle in the validation path, but do not require specific live IDs, revisions
    // or tags. Each isolated profile starts with a small, already revised catalog.
    private static TrackerViewModel HubTracker(string dir)
    {
        var tracker = new TrackerViewModel(_source, "", new TrackerStore(dir), _ => throw new Exception("unexpected start"),
            () => throw new Exception("unexpected stop"), _ => throw new Exception("unexpected input"),
            Path.Combine(dir, "cards"));
        var path = Path.Combine(HubCache(dir), "library.json");
        if (!File.Exists(path))
        {
            var code = DungeonProfile.Load(_source).Single(p => p.Id == "aggro_nightmare").RecommendedCode!;
            var main = new PublishedDeck(MainId, 1, new DateOnly(2026, 12, 30), "快攻梦魇", code,
                "测试", "国服", "适配 11.11.0 版本", Style: "快攻", Featured: true, SourceTag: "超凡");
            var variant = main with
            {
                Id = VariantId, Name = "变体", Code = code.Replace("fndG", "e4Gg"),
                Style = "", Updated = main.Updated.AddDays(-1), Featured = false, SourceTag = "",
            };
            var catalog = new DeckCatalog(1, DeckFeed.Bundled(tracker.Library).Version + 1,
                [main, variant, variant with { Revision = 2, Guide = "第二版" }]);
            Directory.CreateDirectory(HubCache(dir));
            File.WriteAllBytes(path, DeckBytes(catalog));
        }
        return tracker;
    }

    private static Task DeckHubBrowsing()
    {
        using var fixture = new Fixture("tracker");
        var tracker = HubTracker(fixture.Root);
        var hub = tracker.Hub;
        hub.Open(false);
        var main = hub.Results.Single(d => d.Id == MainId);
        var variant = hub.Results.Single(d => d.Id == VariantId);
        Check(main.Exclusive && !variant.Exclusive && main.Cards.Length == 15 &&
            main.Curve.Select(c => c.Count).SequenceEqual(new[] { 0, 9, 26, 3, 2, 0, 0, 0, 0 }), "Wrong deck or strategy");
        Check(hub.Sections.SequenceEqual(["全部牌组", "我的收藏", "本地牌组"]) &&
            hub.Formats.SequenceEqual(["全部赛制", "指定", "无限制"]) &&
            main.Tags.SequenceEqual(["无限制", "梦魇", "快攻", "超凡"]) && variant.Tags.SequenceEqual(["无限制", "梦魇"]),
            "Unexpected sections, format, class or optional style");
        Check(hub.Results.SequenceEqual([main, variant]) && hub.ShowSort, "Newest revision should sort first");
        hub.Query = "超凡";
        Check(hub.Results.Single() == main && main.Share.Contains("快攻 · 超凡"), "Missing source tag in search or share");
        hub.ResetFilters();
        hub.ToggleDateOrder();
        Check(hub.Results.SequenceEqual([variant, main]) && hub.Current == main, "Date reversal changed selection");
        hub.Query = "莉莉姆";
        hub.Format = 1;
        Check(!hub.HasDeck, "Format filter ignored");
        hub.Format = 2;
        hub.Leader = 5;
        Check(hub.Results.SequenceEqual([variant, main]), "Search or tag filtering lost chronological order");
        hub.Leader = 1;
        Check(!hub.HasDeck, "Filters were not combined");
        hub.ResetFilters();
        Check(hub.Results.SequenceEqual([main, variant]) && hub.Format == 0 && hub.Leader == 0 && hub.Query == "",
            "Reset left a stale sort or filter");
        hub.Selected = variant;
        hub.ToggleFavorite();
        hub.Section = 1;
        Check(hub.Results.Single().Favorite && hub.Current?.Id == variant.Id, "Favorite disappeared");
        hub.SaveCopy();
        Check(tracker.SavedDecks.Single().Code == variant.Code && tracker.DeckCode == "", "Saving changed preview");
        hub.Query = main.Reference.ToLowerInvariant();
        hub.CopyName = variant.Name;
        hub.SaveCopy();
        Check(tracker.SavedDecks.Length == 2 && tracker.SavedDecks.Any(d => d.Name == variant.Name && d.Code == variant.Code),
            "Collision overwrote a local deck");
        hub.SaveCopy();
        Check(tracker.SavedDecks.Length == 2 && hub.LoadTracker() && tracker.DeckCode == main.Code && tracker.Total == 40,
            "Duplicate save or preview failed");
        tracker.Begin(true);
        hub.Query = Deck;
        hub.SaveCopy();
        Check(!hub.LoadTracker() && tracker.DeckCode == main.Code && tracker.SavedDecks.Length == 2,
            "Live deck or saved lists were overwritten");
        tracker.End("test");
        tracker.IsBusy = true;
        Check(!hub.LoadTracker(), "Busy tracker accepted a deck");
        tracker.IsBusy = false;
        var reopened = HubTracker(fixture.Root).Hub;
        reopened.Open(false);
        reopened.Section = 1;
        Check(reopened.Results.Single().Id == variant.Id, "Favorite did not persist");
        reopened.Section = 2;
        Check(reopened.Results.Length == 2 && !reopened.Current!.IsPublic && !reopened.ShowSort &&
            reopened.Results.All(d => d.Tags.SequenceEqual(["无限制", "梦魇"])), "Local copies or tags lost");
        var separate = HubTracker(Path.Combine(fixture.Root, "steam")).Hub;
        separate.Open(false);
        separate.Section = 1;
        Check(!separate.HasDeck && separate.Tracker.SavedDecks.Length == 0, "Profile leaked");
        separate.Query = main.Share;
        Check(main.Share.Contains("国服长码") && separate.Current?.Code == main.Code,
            "Versioned share did not round trip");
        separate.Query = main.Portal;
        Check(separate.Current?.Code == main.Code && !separate.Current.IsPublic, "Portal preview failed");
        separate.Query = main.Share + "\n" + variant.Code;
        Check(!separate.HasDeck, "Ambiguous share accepted");
        separate.Query = Deck;
        Check(separate.Current?.Tags.SequenceEqual(["指定", "巫师"]) == true && separate.Current.Code == Deck,
            "Temporary deck lost its header or alternate printings");
        return Task.CompletedTask;
    }

    private static Task DeckQrCodes()
    {
        using var fixture = new Fixture("tracker");
        var hub = HubTracker(fixture.Root).Hub;
        hub.Open(false);
        var main = hub.Results.Single(d => d.Id == MainId);
        var profiles = DungeonProfile.Load(_source);
        var code = DungeonProfile.RecommendedDeckCode(profiles);
        Check(code == main.Code && DungeonProfile.RecommendedDeckText(profiles)?.Split('\n')[3] == code,
            "Dungeon QR and CN share do not use the same recommended deck");
        Check(DungeonProfile.RecommendedDeckCode([]) == null &&
            DungeonProfile.RecommendedDeckCode([new("aggro_nightmare", "", "", true, "2.5.e3ls")]) == null,
            "Missing or truncated recommendation accepted");

        var recommended = new DeckQrCode(DungeonDeck.DefaultName, code!);
        using var bitmap = SKBitmap.Decode(recommended.Png);
        Check(bitmap != null && bitmap.Width == bitmap.Height && bitmap.Width >= 320 &&
            bitmap.GetPixel(0, 0) == SKColors.White && bitmap.GetPixel(32, 32) == SKColors.Black,
            "QR PNG is unreadable or missing the surrounding white border");
        Check(recommended.Details == "无限制 · 梦魇 · 40 张" && recommended.FileName == "MaaSVWB-快梦.png",
            "Incorrect recommendation label");

        hub.Query = Deck;
        var preview = hub.Current!;
        var qr = new DeckQrCode("测试/异画", preview.Code);
        Check(preview.Portal == "https://shadowverse-wb.com/chs/deck/detail/?hash=" + Deck &&
            qr.FileName == "MaaSVWB-测试_异画.png" && !qr.Png.SequenceEqual(recommended.Png),
            "Temporary deck lost its original printing IDs, file name or image");
        Check(qr.Png.SequenceEqual(new DeckQrCode("另一名称", Deck, main.Reference).Png) &&
            !qr.Png.SequenceEqual(new DeckQrCode("换异画", Deck.Replace("fKNE", "cfTu")).Png),
            "QR must encode only the exact long code in its portal URL");
        return Task.CompletedTask;
    }

    private static Task DeckHubSubmissions()
    {
        using var fixture = new Fixture("tracker");
        var tracker = HubTracker(fixture.Root);
        var hub = tracker.Hub;
        hub.Open(false);
        var draft = hub.Draft();
        draft.Input = "private-account-name\n" + hub.Current!.Share + "\nprivate-log";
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
        Check(!payload.ContainsKey("style") && !payload.ContainsKey("purpose") &&
            draft.Styles.SequenceEqual(["不填写", "快攻", "中速", "变速", "组合技", "控制"]),
            "Style should be optional and have only five choices");
        draft.Style = 3;
        Check(!draft.CanSubmit && JsonNode.Parse(draft.Body)!["style"]!.GetValue<string>() == "变速",
            "Style was not exported or retained stale consent");
        payload["id"] = "SV-8888";
        payload["revision"] = 1;
        payload["updated"] = "2026-12-30";
        var catalog = new DeckFeed(HubCache(fixture.Root)).Load(tracker.Library, out _);
        var accepted = payload.Deserialize<PublishedDeck>(DeckCatalog.Json)!;
        DeckCatalog.Read(DeckBytes(catalog with { Decks = [accepted] }), tracker.Library);
        foreach (var style in DeckCatalog.Styles)
            DeckCatalog.Read(DeckBytes(catalog with { Decks = [accepted with { Style = style }] }), tracker.Library);
        void Reject(byte[] bytes)
        {
            try { DeckCatalog.Read(bytes, tracker.Library); }
            catch (Exception ex) when (ex is JsonException or InvalidDataException) { return; }
            throw new Exception("Invalid deck snapshot accepted");
        }
        Reject(DeckBytes(catalog with { Decks = [.. catalog.Decks, accepted] }));
        Reject(DeckBytes(catalog with { Decks = [accepted with { Style = "其他" }] }));
        Reject(DeckBytes(catalog with { Decks = [accepted with { SourceTag = "快攻" }] }));
        Reject(DeckBytes(catalog with { Decks = [.. catalog.Decks, null!] }));
        Reject(DeckBytes(catalog with { Decks = [accepted with { Code = Deck + ".cfgE" }] }));
        Reject(DeckBytes(catalog with { Decks = [accepted with { Code = "3.5." + accepted.Code[4..] }] }));
        Reject(DeckBytes(catalog with { Decks = [accepted with { Code = "2.8." + accepted.Code[4..] }] }));
        Reject(new byte[DeckCatalog.MaxBytes + 1]);
        var node = JsonNode.Parse(DeckBytes(catalog))!;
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
        var directory = HubCache(fixture.Root);
        var original = new DeckFeed(directory).Load(tracker.Library, out _);
        var old = original.Latest.Single(d => d.Id == VariantId);
        var updated = old with
        {
            Revision = old.Revision + 1, Code = Deck, Name = "巫师测试稿", Community = true, SourceTag = "AI 竞技场",
        };
        var next = original with { Version = original.Version + 1, Decks = [.. original.Decks, updated] };
        var body = DeckBytes(next);
        using var client = new HttpClient(new ResourceHost(uri =>
        {
            Check(uri.AbsoluteUri == "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/heads/deck-resources/library.json",
                "Unexpected resource URL");
            return new(HttpStatusCode.OK) { Content = new ByteArrayContent(body) };
        }));
        var feed = new DeckFeed(directory, client);
        var hub = new DeckHubViewModel(tracker, new TrackerStore(fixture.Root), feed, DungeonProfile.Load(_source));
        hub.Open(false);
        hub.Selected = hub.Results.Single(d => d.Id == old.Id);
        hub.ToggleFavorite();
        hub.BeginCopy();
        hub.CopyName = "更新前的构筑";
        await hub.UpdateAsync(null);
        Check(hub.Version == next.Version && hub.Selected?.Id == old.Id &&
            hub.Current is { Updated: true, Exclusive: false, Code: Deck }, "Refresh switched to another list entry");
        Check(hub.CopyName == "更新前的构筑" && hub.CopySource?.Code == old.Code, "Refresh changed pending save");
        hub.SaveCopy();
        hub.EndCopy();
        Check(tracker.SavedDecks.Single() == new SavedDeck("更新前的构筑", old.Code) && hub.CopySource == null,
            "Refresh changed saved deck or title");
        hub.ShowRevision(old);
        Check(hub.Current!.Code == old.Code && hub.Current.Share.Contains($"{old.Id}@{old.Revision}"), "History reference moved");
        var other = hub.Results.Single(d => d.Id == MainId);
        Check(hub.DeckForAction(hub.Selected)?.Code == old.Code && hub.DeckForAction(null)?.Code == old.Code &&
            hub.DeckForAction(other) == other, "Copy and QR actions must honor the clicked row and current revision");
        hub.ToggleDateOrder();
        Check(hub.Current.Code == old.Code && hub.Current.Tags.SequenceEqual(["无限制", "梦魇"]),
            "Reordering the list changed the selected historical version or its tags");
        hub.SaveCopy();
        Check(hub.Current!.Code == old.Code, "Saving historical content jumped to a different version");
        hub.Query = $"{updated.Id}@{updated.Revision}";
        Check(hub.Current!.Code == Deck, "Explicit revision lookup retained previous history");
        hub.ToggleFavorite(true);
        Check(hub.Current!.Favorite && !hub.Current.Updated, "Acknowledgment lost favorite");
        hub.ShowRevision(old);
        hub.ToggleFavorite();
        Check(!hub.Current!.Favorite && hub.Current.Entry == old, "Unfavoriting reset manually selected history");
        hub.ToggleFavorite();
        Check(hub.Current!.Favorite && hub.Current.Entry == old, "Favoriting reset manually selected history");
        hub.Query = updated.Id;
        Check(hub.Current!.Entry == updated, "Fresh ID lookup did not open latest revision");
        hub.Query = "ai";
        Check(hub.Results.Single().Entry == updated && hub.Current!.Tags.SequenceEqual(["指定", "巫师", "AI 竞技场"])
            && hub.Current.Share.Contains("AI 竞技场"), "AI source tag missing from search, preview or share");
        hub.ResetFilters();
        body = DeckBytes(original);
        await hub.UpdateAsync(null);
        Check(hub.Version == next.Version, "Rolled back to an old version");
        body = DeckBytes(next with { Version = next.Version + 1, Decks = [.. original.Decks, updated with { Code = Alternate }] });
        await hub.UpdateAsync(null);
        Check(hub.Version == next.Version && hub.FeedStatus.Contains("保留"), "Changed historical code accepted");
        body = DeckBytes(next with { Version = next.Version + 1, Decks = next.Decks.Where(d => d != old).ToArray() });
        await hub.UpdateAsync(null);
        Check(hub.Version == next.Version && hub.FeedStatus.Contains("保留"), "Missing revision accepted");
        body = new byte[DeckCatalog.MaxBytes + 1];
        await hub.UpdateAsync(null);
        Check(feed.Load(tracker.Library, out _).Version == next.Version, "Bad feed destroyed valid cache");
        var local = Path.Combine(fixture.Root, "manual.json");
        File.WriteAllBytes(local, DeckBytes(next with { Version = next.Version + 2 }));
        await hub.UpdateAsync(local);
        Check(hub.Version == next.Version + 2 && tracker.SavedDecks.Single().Code == old.Code, "Manual import changed copy");
        File.WriteAllText(Path.Combine(directory, "library.json"), "{");
        Check(feed.Load(tracker.Library, out _).Version == DeckFeed.Bundled(tracker.Library).Version,
            "Corrupt cache broke offline fallback");
        await feed.ImportAsync(tracker.Library, original, local, default);
        Check(feed.Load(tracker.Library, out _).Version == next.Version + 2, "Could not replace corrupt cache");

        // Valid JSON can still contradict a revision shipped in the app.
        var bundled = DeckFeed.Bundled(tracker.Library);
        var first = bundled.Decks[0];
        var changed = first with { Code = first.Code == Deck ? Alternate : Deck };
        var broken = bundled with { Version = bundled.Version + 1, Decks = [changed] };
        File.WriteAllBytes(Path.Combine(directory, "library.json"), DeckBytes(broken));
        var fallback = feed.Load(tracker.Library, out _);
        Check(fallback.Version == bundled.Version, "Conflicting cached history replaced the bundle");
        var repaired = bundled with { Version = broken.Version + 1 };
        File.WriteAllBytes(local, DeckBytes(repaired));
        await feed.ImportAsync(tracker.Library, fallback, local, default);
        var restored = feed.Load(tracker.Library, out _);
        Check(restored.Version == repaired.Version && restored.Decks[0] == first,
            "An invalid cached revision prevented repair from a valid update");
    }

    private static async Task DeckHubSharedCache()
    {
        using var fixture = new Fixture("tracker");
        var tracker = HubTracker(fixture.Root);
        var feed = new DeckFeed(HubCache(fixture.Root));
        var original = feed.Load(tracker.Library, out _);
        var baseline = File.ReadAllBytes(TrackerLibrary.IndexPath(_source));
        var index = JsonNode.Parse(baseline)!;
        index["cards"]!.AsArray().Add(new
        {
            id = "99999001", deck_code_id = "x_Z-0", name = "追加测试卡", aliases = Array.Empty<string>(),
            base_cost = 3, type = "spell", image_id = "999990010"
        });
        var bytes = JsonSerializer.SerializeToUtf8Bytes(index);
        TrackerLibrary.ValidateIndex(bytes, baseline);
        var newerCards = new TrackerLibrary(_source, bytes);
        var added = original.Decks[0] with { Id = "SV-99000003", Code = Deck.Replace("cfgE", "x_Z-0") };
        var latest = original with { Version = original.Version + 2, Decks = [.. original.Decks, added] };
        var local = Path.Combine(fixture.Root, "manual.json");
        File.WriteAllBytes(local, DeckBytes(latest));
        await feed.ImportAsync(newerCards, original, local, default);
        var hub = tracker.Hub;
        hub.Open(false);
        Check(hub.Version < original.Version, "An old index activated unknown cards");
        foreach (var version in new[] { latest.Version - 1, latest.Version })
        {
            File.WriteAllBytes(local, DeckBytes(original with { Version = version }));
            await hub.UpdateAsync(local);
            Check(hub.Version < original.Version && hub.FeedStatus.Contains("保留") &&
                feed.Load(newerCards, out _).Version == latest.Version, "Old index overwrote a newer shared snapshot");
        }
        var replacement = added with { Code = Deck };
        File.WriteAllBytes(local, DeckBytes(latest with
        {
            Version = latest.Version + 1, Decks = [.. original.Decks, replacement]
        }));
        await hub.UpdateAsync(local);
        Check(feed.Load(newerCards, out _).Decks.Last() == added, "Old index silently rewrote a newer revision");
    }

    private static Task DeckHubPublication()
    {
        using var fixture = new Fixture("tracker");
        var tracker = HubTracker(fixture.Root);
        var bundled = new DeckFeed(HubCache(fixture.Root)).Load(tracker.Library, out _);
        var old = bundled.Decks[0];
        var change = old with { Code = Alternate };
        var next = bundled with { Version = bundled.Version + 1 };
        CheckDeckPublication(bundled, bundled);
        CheckDeckPublication(bundled, next with
        {
            Decks = [.. bundled.Decks, change with { Revision = old.Revision + 1 }]
        });
        void Reject(DeckCatalog candidate)
        {
            try { CheckDeckPublication(bundled, candidate); }
            catch (InvalidDataException) { return; }
            throw new Exception("First publication bypassed bundle compatibility");
        }
        Reject(bundled with { Version = bundled.Version - 1 });
        Reject(bundled with { Decks = [old with { Name = "未递增版本" }, .. bundled.Decks.Skip(1)] });
        Reject(next with { Decks = [change, .. bundled.Decks.Skip(1)] });
        return Task.CompletedTask;
    }
}
