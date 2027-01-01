using System.Globalization;
using System.Text.Json;
using Avalonia.Controls.Documents;
using MaaSVWB.Desktop;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using MaaSVWB.Desktop.Views;

internal static partial class Program
{
    private static async Task LanguageTests()
    {
        using var fixture = new Fixture("history");
        var previous = SettingsStore.SettingsPath;
        var locale = I18n.Locale;
        try
        {
            SettingsStore.SettingsPath = Path.Combine(fixture.Root, "settings.json");
            var prefs = SettingsStore.LoadLanguages();
            Check(prefs.UiIndex == 0 && Enum.GetValues<RunnerPlatform>().All(p => prefs.Game(p) == "zh-Hans"),
                "Old profiles must use Simplified Chinese for both choices");
            var packRoot = Path.Combine(fixture.Root, "i18n");
            var ui = Path.Combine(packRoot, "ui");
            File.WriteAllText(Path.Combine(ui, "fr.json"), """{"locale.name":"Français","status.succeeded":"Validé"}""");
            File.WriteAllText(Path.Combine(ui, "de.json"), """{"locale.name":"Deutsch"}""");
            File.WriteAllText(Path.Combine(ui, "es.json"), """{"bad":1}""");
            var discovered = new LanguagePacks(packRoot);
            Check(discovered.Ui["fr"]["status.succeeded"] == "Validé" && !discovered.Ui.ContainsKey("de")
                && !discovered.Ui.ContainsKey("es") && !discovered.Games.ContainsKey("fr")
                && discovered.Games.ContainsKey("zh-Hans"), "External UI discovery or game language boundary failed");
            File.Delete(Path.Combine(packRoot, "game", "zh-Hans", "pipeline", "battle.json"));
            Check(!new LanguagePacks(packRoot).Games.ContainsKey("zh-Hans"), "Incomplete OCR bundle was enabled");
            prefs.UiIndex = Array.IndexOf(Languages.SupportedUi, "en");
            SettingsStore.SaveLanguages(prefs);
            I18n.Configure("system", CultureInfo.GetCultureInfo("en-US"));
            Check(I18n.Locale == "en", "English system selection");
            I18n.Configure("system", CultureInfo.GetCultureInfo("ja-JP"));
            Check(I18n.Locale == "ja" && I18n.Tr("status.succeeded") == "確認済み", "Japanese system selection");
            I18n.Configure("system", CultureInfo.InvariantCulture);
            Check(I18n.Locale == "zh-Hans", "Unsupported system language fallback");
            I18n.Configure(SettingsStore.LoadLanguages().UiLocale);
            Check(I18n.Tr("status.succeeded") == "Verified" && I18n.Text("no.key", "fallback") == "fallback",
                "Saved English UI and missing key fallback");
            await PlatformRoundTrip();
            var hub = HubTracker(fixture.Root).Hub;
            hub.Open(checkOnline: false);
            hub.Format = 2;
            hub.Leader = 5;
            var deck = hub.Results.Single(d => d.Id == MainId);
            Check(deck.Exclusive && deck.Tags.SequenceEqual(["Unlimited", "Abysscraft", "Aggro", "超凡"]) &&
                deck.Matches("梦魇") && deck.Matches("Abysscraft"), "Deck filters must use the catalog values");
            hub.Leader = 1;
            Check(!hub.HasDeck, "Translated filters selected the wrong class");
            var draft = hub.Draft();
            draft.Input = deck.Code;
            draft.Region = 1;
            draft.Style = 3;
            using var submission = JsonDocument.Parse(draft.Body);
            Check(draft.Regions[1] == "Global" && draft.Styles[3] == "Tempo" &&
                submission.RootElement.GetProperty("region").GetString() == "国际服" &&
                submission.RootElement.GetProperty("style").GetString() == "变速" &&
                submission.RootElement.GetProperty("code").GetString() == deck.Code,
                "UI translations must not change the deck submission payload");

            Check(I18n.RenderMessage("original", "new.key", []) == "original" &&
                I18n.RenderMessage("original", "missions.progress", []) == "original",
                "Unknown or malformed events must retain the original message");
            Check(ActivityLine.Parse("Completed", default, "error").Tone == "error" &&
                ActivityLine.Parse("Failed", default, "success").Tone == "success", "Severity must come from the event");
            try
            {
                new AutomationRequest.Execute("daily").BuildArguments(new RunnerTarget(GameLocale: "en"), "stop");
                throw new InvalidOperationException("Unsupported game locale reached the Runner");
            }
            catch (ArgumentException error)
            {
                Check(error.Message == I18n.Tr("settings.unsupportedLanguage"), "Unexpected language validation error");
            }

            var catalog = Directory.CreateDirectory(Path.Combine(fixture.Root, "catalog"));
            const string file = "automation_tasks.json";
            var tasks = File.ReadAllText(Path.Combine(_source, "assets", "catalog", file));
            File.WriteAllText(Path.Combine(catalog.FullName, file), tasks
                .Replace("\"$catalog.login_rewards.label\"", "\"Same\"").Replace("\"$catalog.daily_free_pack.label\"", "\"Same\""));
            DailyViewModel NewView() => new(fixture.Root, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root);
            var view = NewView();
            view.Start.Execute(null);
            Check(view.Results.Count(r => r.Label == "Same") == 2, "Custom task labels were overwritten");
            var now = DateTimeOffset.UtcNow;
            var started = new DailyEvent(1, "test", 1, "run_started", "legacy", null, null, null, null, now);
            Check(!view.Apply(started with { GameLocale = "ja" }), "Incompatible game event accepted");
            Check(view.Apply(started) && view.Apply(started with
            {
                Seq = 2, Event = "item_finished", State = "succeeded", ItemId = "daily_free_pack",
                Message = "原文", MessageKey = "missions.progress", MessageArgs = ["2", "3"]
            }), "Daily events rejected");
            var updated = view.Results.Single(r => r.ItemId == "daily_free_pack");
            Check(view.Results.Single(r => r.ItemId == "login_rewards").ResultState == "pending" &&
                updated.Status == "Verified" && updated.DisplayMessage == "Regular missions complete: 2/3",
                "Duplicate display names must not affect task identity");
            Check(view.Apply(started with
            {
                Seq = 3, Event = "run_finished", State = "succeeded", MessageKey = "run.result.succeeded",
                Items = new() { ["daily_free_pack"] = new("succeeded", "original", "missions.scanned", []) },
                MissionSummary = new(1, 0, 0, 1, [new("原始目标", "complete", 1, 1, "unknown")])
            }), "Final result rejected");
            view.End(0, false);
            var log = view.History.Single().LogText;
            prefs.UiIndex = Array.IndexOf(Languages.SupportedUi, "ja");
            SettingsStore.SaveLanguages(prefs);
            I18n.Configure(SettingsStore.LoadLanguages().UiLocale);
            Check(I18n.Locale == "ja" && new Languages { UiLocale = "system" }.UiIndex == Languages.SupportedUi.Length &&
                ScheduleDay.LabelForDay(1) == "月" && ScheduleDay.LabelForDay(7) == "日",
                "Japanese UI preference or weekday order changed");
            await PlatformRoundTrip();
            var japanese = NewView().History.Single();
            Check(japanese.Results.Single().Status == "確認済み" &&
                japanese.Results.Single().DisplayMessage == "通常ミッション 3 枠を読み込みました" &&
                japanese.Status == "選択した項目が完了しました" && japanese.LogText == log,
                "Japanese history must translate events and preserve the original log");
            var japaneseHub = HubTracker(fixture.Root).Hub;
            japaneseHub.Open(checkOnline: false);
            var japaneseDeck = japaneseHub.Results.Single(d => d.Id == MainId);
            Check(japaneseDeck.Code == deck.Code && japaneseDeck.Tags.SequenceEqual(["アンリミテッド", "ナイトメア", "アグロ", "超凡"]) &&
                japaneseDeck.Matches("ナイトメア") && japaneseDeck.Matches("梦魇") && japaneseDeck.Matches("超凡") &&
                DeckLabels.Display("AI 竞技场") == "AI アリーナ",
                "Japanese deck tags must preserve the original deck and search terms");
            foreach (var (language, prefix, reason) in new[]
                     { ("ja", "[エラー]", "失敗の原因：A"), ("en", "[Error]", "Reason for failure: A") })
            {
                I18n.Configure(language);
                var hdTitle = WindowsHdAdmin.Title(true, true, null);
                var mainTitle = WindowsHdAdmin.Title(false, true, RunnerPlatform.Steam.Title());
                var lines = LogInlines.Format($"[Info] ValueError: B\n{prefix} ValueError: A").Cast<Run>().ToArray();
                Check(lines[0].Text!.StartsWith("[Info] ValueError: B\n") &&
                    lines.Single(run => run.Classes.Contains("failureReason")).Text == reason,
                    "Only localized exception lines should highlight a failure reason");
                Check(hdTitle == I18n.Tr("app.adminTitle") &&
                    mainTitle == $"{I18n.Tr("app.mainAdminTitle")} · {RunnerPlatform.Steam.Title()}",
                    "Elevated titles must preserve the active language and profile");
                I18n.Configure("zh-Hans");
            }
            var restored = NewView().History.Single();
            Check(restored.Results.Single().DisplayMessage == I18n.Tr("missions.scanned") &&
                restored.Results.Single().Status == "已核实" && restored.Status == I18n.Tr("daily.selectedTasksCompleted") &&
                restored.Summary.StartsWith("已核实 1/1") && restored.Goals[0].Title.StartsWith("任务 1") &&
                restored.LogText == log, "History did not preserve raw logs or re-render its presentation");

            var legacy = new { run_id = "old", started = now, finished = now, state = "succeeded",
                status = "所选项目已完成", summary = "已核实 1/1", log_text = "原始日志",
                results = new[] { new { label = "旧任务", status = "已核实", message = "原始消息" } },
                goals = Array.Empty<DailyGoal>(), matches = Array.Empty<DailyMatch>() };
            File.WriteAllText(Path.Combine(fixture.Root, "daily-history.json"),
                JsonSerializer.Serialize(new { cleared_at = DateTimeOffset.MinValue, entries = new[] { legacy } }));
            I18n.Configure("en");
            var old = NewView().History.Single();
            Check(old.Results[0] is { Label: "旧任务", Status: "Verified", DisplayMessage: "原始消息" } &&
                old.LogText == "原始日志" && old.Summary == "Verified 1/1" &&
                new DailyRow("X", "已核实", "", "x", "partial").ResultState == "partial" &&
                new DailyRow("Y", "unrecognized", "").ResultState == "unknown",
                "Legacy rows or explicit states were incorrectly interpreted");
        }
        finally
        {
            SettingsStore.SettingsPath = previous;
            I18n.Configure(locale);
        }
    }
}
