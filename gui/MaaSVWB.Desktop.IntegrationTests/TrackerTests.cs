using System.Threading.Channels;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using static MaaSVWB.Desktop.Services.AutomationRequest;

internal static partial class Program
{
    private static readonly (string Name, Func<Task> Run)[] TrackerTests =
    [
        ("tracker card index, alternate printings and opening matches", TrackerCards),
        ("deck hub tags, filters, sorting, local copies and tracker guards", DeckHubBrowsing),
        ("deck QR images, alternate printings and dungeon recommendation", DeckQrCodes),
        ("deck hub submissions, preview privacy and public catalog checks", DeckHubSubmissions),
        ("deck hub online updates, revisions and offline recovery", DeckHubUpdates),
        ("deck hub shared cache across different card indexes", DeckHubSharedCache),
        ("deck hub first publication against offline history", DeckHubPublication),
        ("card resource pack validation and recovery", CardResourcePackTests),
        ("resource feed, import, deferred activation and Python catalog", CardResourceUpdates),
        ("tracker session, corrections, undo and opponent history over stdin", TrackerPipe),
        ("tracker preview, commands, stale updates and isolated storage", TrackerView),
    ];

    private const string Storm = "10131320"; // 暴风破, short codes cfTu and fKNE.
    private const string Enemy = "10503210";
    private const string Triples = "cH06.cH1g.cH3E.cH3O.cHFk.cHFu.cHIs.cfQc.cfQm.cfQw.cfR4.cfTk";
    private const string Deck = $"1.3.{Triples}.{Triples}.{Triples}.cfTu.fKNE.cfgE.cfgE";
    private static string Alternate => Deck.Replace("cfgE", "cfgO");

    private static Task TrackerCards()
    {
        var library = new TrackerLibrary(_source);
        var preview = library.Parse("#巫师#\n" + Deck + "\n分享牌组");
        Check(preview.Valid && preview.Code == Deck && preview.Counts.Values.Sum() == 40
            && preview.Counts.Count == 14 && preview.Counts[Storm] == 2, "Mixed printings were not grouped");
        Check(library.Find(Storm) is { Name: "暴风破", BaseCost: 1, ImageId.Length: > 0 }
            && library.Search("新的旅途", []).Any(c => c.CardId == Enemy)
            && library.Search("fKNE", []).Single().CardId == Storm, "Lost costs, art IDs, printing or OCR aliases");
        Check(!library.Parse(Deck.Replace("fKNE", "fknE")).Valid && !library.Parse(Deck + "\n" + Deck).Valid
            && !library.Parse(Deck[..Deck.LastIndexOf('.')]).Valid, "Invalid deck code was accepted");
        var unnamed = library.Parse(Deck.Replace("fKNE", "55SrU"));
        Check(unnamed.Valid && unnamed.Message.Contains("缺少名称"), "Unnamed card was treated as an unknown ID");
        SavedDeck[] decks = [new("甲", Deck), new("乙", Alternate), new("坏码", "1.3.cfgE")];
        Check(!library.Matches(decks, new Dictionary<string, int>()).Any(), "An empty hand matched all decks");
        Check(library.Matches(decks, new Dictionary<string, int> { [Storm] = 2 }).Count() == 2
            && !library.Matches(decks, new Dictionary<string, int> { [Storm] = 3 }).Any()
            && library.Matches(decks, new Dictionary<string, int> { ["10132110"] = 2 }).Single() == decks[0],
            "Opening matches ignored copy limits, an alternate list or an invalid deck");
        return Task.CompletedTask;
    }

    private static async Task TrackerPipe()
    {
        using var fixture = new Fixture("tracker");
        var service = fixture.Service;
        var events = Channel.CreateUnbounded<TrackerSnapshot>();
        service.TrackerUpdated += (_, update) => events.Writer.TryWrite(update);
        Check(!service.SendTrackerEdit(new("stale", "minus", Storm)), "Idle service accepted a tracker edit");
        var run = service.RunAsync((fixture.Root, _python), new(Serial: "fixture"),
            new Execute("tracker", DeckCode: Deck), fixture.Output.Enqueue);
        async Task<TrackerSnapshot> Until(Func<TrackerSnapshot, bool> completed)
        {
            using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(10));
            while (true)
            {
                var read = events.Reader.ReadAsync(timeout.Token).AsTask();
                if (await Task.WhenAny(read, run) != read || read.IsCanceled)
                    throw new InvalidOperationException("No matching tracker event. " + string.Join(" | ", fixture.Output));
                var snapshot = await read;
                if (completed(snapshot)) return snapshot;
            }
        }

        var opening = await Until(s => s.State == "tracking" && s.OpeningHand.Count > 0);
        var session = opening.SessionId;
        Check(session.Length > 0 && opening.Total == 35 && opening.OpeningHand["10031110"] == 2
            && opening.PendingLoss == 1 && opening.Ranges[Storm] is [1, 2] && opening.CanSwitch,
            "Incomplete tracker metadata or incorrectly summed lower bounds");
        void Send(string kind, string card = "", string code = "") =>
            Check(service.SendTrackerEdit(new(session, kind, card, code)), $"Failed to write {kind} to the child");

        Send("select", code: Alternate);
        var selected = await Until(s => s.State == "tracking" && s.SelectedCode == Alternate);
        Check(selected.Total == 35 && selected.Ranges.ContainsKey("10132120")
            && !selected.Ranges.ContainsKey("10132110"), "Switch mixed the two decks or re-counted the opening");
        // A stale session's edit precedes the real edit in the same pipe.
        Check(service.SendTrackerEdit(new("another-match", "opponent", Enemy)), "Stale edit was not sent to the fixture");
        Send("minus", Storm);
        var corrected = await Until(s => s.CanUndo && !s.CanSwitch);
        Check(corrected.Total == 35 && corrected.PendingLoss == 0 && corrected.Ranges[Storm] is [1, 1]
            && corrected.History.Last().Kind == "minus" && corrected.History.All(e => e.Kind != "opponent"),
            "Wrong session accepted or unresolved loss counted twice");
        Send("undo");
        var undone = await Until(s => !s.CanUndo);
        Check(undone.Total == 35 && undone.PendingLoss == 1 && undone.Ranges[Storm] is [1, 2]
            && undone.History.SequenceEqual(selected.History), "Undo lost observations or kept the manual edit");
        Send("next_turn");
        Send("opponent", Enemy);
        var marked = await Until(s => s.History.Any(e => e.Kind == "opponent"));
        Check(marked.Total == 35 && marked.Ranges[Storm] is [1, 2] && marked.Turn == 2
            && marked.History[^2].Kind == "next_turn"
            && marked.History[^1] == new TrackerEvent(2, "opponent", Enemy, "大游戏世界", "manual", 1),
            "Opponent registration was reordered or changed our remaining deck");

        await service.StopAsync();
        Check(await run == 130 && service.WasStopped && !service.SendTrackerEdit(new(session, "undo")),
            "The stopped observer still accepts edits");
        var snapshots = fixture.Snapshots.ToArray();
        Check(snapshots.Last().State == "stopped" && snapshots.All(s => s.SessionId == session)
            && snapshots.Select(s => s.Sequence).SequenceEqual(Enumerable.Range(1, snapshots.Length).Select(i => (long)i)),
            "Session ID or event order changed during a single match");
        await fixture.AssertStopped();
    }

    private static Task TrackerView()
    {
        using var fixture = new Fixture("normal");
        // Use a packaged-layout copy, a temporary store and no platform settings.
        Directory.CreateDirectory(Path.Combine(fixture.Root, "cards"));
        File.Copy(Path.Combine(_source, "assets", "cards", "index.json"), Path.Combine(fixture.Root, "cards", "index.json"));
        var edits = new List<TrackerEdit>();
        TrackerViewModel Open() => new(fixture.Root, Deck, new TrackerStore(fixture.Root),
            _ => Task.CompletedTask, () => { }, edit => { edits.Add(edit); return true; });
        var view = Open();
        Check(view.StartCommand.CanExecute(null) && view.Total == 40
            && view.Entries.Select(e => e.Cost).SequenceEqual(view.Entries.Select(e => e.Cost).Order()),
            "Preview should be ready and sorted by cost");
        view.DeckCode = Alternate;
        view.DeckName = "备选";
        view.SaveDeckCommand.Execute(null);
        view.DeckCode = Deck;
        view.DeckName = "主牌组";
        view.SaveDeckCommand.Execute(null);
        Check(view.SavedDecks.Length == 2, "Unrelated saved decks overwrote each other");
        view.Begin(true);
        view.IsBusy = true;
        Check(!view.CanRecord && !view.StartCommand.CanExecute(null), "Started editing before a session arrived");
        var first = new TrackerSnapshot([], 1, "match-A", 2, "tracking", "测试")
        {
            Ranges = new() { [Storm] = [0, 1], ["10031110"] = [0, 0], ["10031210"] = [0, 1] },
            OpeningHand = new() { [Storm] = 1, ["10031110"] = 2, ["10031210"] = 1 },
            PendingLoss = 1, CanSwitch = true, SelectedCode = Deck,
        };
        view.Apply(first);
        var empty = view.Entries.Single(e => e.CardId == "10031110");
        var uncertain = view.Entries.Single(e => e.CardId == Storm);
        Check(view.CanRecord && empty.IsEmpty && empty.RowOpacity < uncertain.RowOpacity && !uncertain.IsEmpty
            && !empty.MinusCommand.CanExecute(null) && uncertain.MinusCommand.CanExecute(null)
            && view.PendingText.Length > 0, "A possible copy was greyed out or an empty row allowed removal");
        Check(view.MatchDecks.Length == 2 && edits.Count == 0, "Ambiguous opening caused an automatic switch");
        view.SelectedMatch = view.MatchDecks.Single(d => d.Code == Alternate);
        view.ApplyMatchCommand.Execute(null);
        Check(edits.Single() == new TrackerEdit("match-A", "select", Code: Alternate) && view.DeckCode == Deck,
            "Switch was applied before the observer acknowledged it");
        var accepted = first with { Sequence = 3, SelectedCode = Alternate, CanSwitch = false,
            OpponentHint = Enemy, History = [new(1, "played", Storm, "暴风破", "manual", 1)] };
        view.Apply(accepted);
        view.Apply(first with { Total = 99 });
        view.Apply(accepted with { Total = 98 });
        Check(view.DeckCode == Alternate && view.Total == 1 && !view.CanApplyMatch, "Stale snapshot replaced live data");
        view.ConfirmOpponentCommand.Execute(null);
        Check(edits.Last() == new TrackerEdit("match-A", "confirm_opponent", Enemy), "Public card was not confirmed");
        view.Apply(accepted with { Sequence = 4, State = "ended" });
        Check(!view.CanRecord, "Finished session allowed edits");
        view.Apply(new TrackerSnapshot([], 40, "match-B", 1, "waiting"));
        view.Apply(first with { Sequence = 100 });
        Check(view.Total == 40 && view.Records.Count(r => r.SessionId == "match-A") == 1,
            "An old match resurfaced or was archived twice");
        view.SelectedRecord = view.Records.Single(r => r.SessionId == "match-A");
        Check(!view.CanRecord && view.Played.Single().Contains("暴风破"), "Saved history did not isolate live edits");
        view.End("停止");
        view.IsBusy = false;
        var restored = Open();
        Check(restored.SavedDecks.Length == 2 && restored.Records.Single(r => r.SessionId == "match-A")
            .History.SequenceEqual(accepted.History), "Local deck or timeline did not survive a restart");
        restored.Begin(false);
        restored.IsBusy = true;
        restored.Apply(first);
        Check(!restored.CanRecord && !restored.UndoCommand.CanExecute(null), "Dungeon tracking exposed manual edits");
        restored.End("停止");
        restored.IsBusy = false;
        return Task.CompletedTask;
    }
}
