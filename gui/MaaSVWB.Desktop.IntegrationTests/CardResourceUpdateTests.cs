using System.IO.Compression;
using System.Net;
using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Nodes;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using SkiaSharp;

internal static partial class Program
{
    private sealed class ResourceHost(Func<Uri, HttpResponseMessage> respond) : HttpMessageHandler
    {
        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
            => Task.FromResult(respond(request.RequestUri!));
    }

    private static async Task CardResourceUpdates()
    {
        using var fixture = new Fixture("tracker");
        var folder = Directory.CreateDirectory(Path.Combine(fixture.Root, "cards")).FullName;
        var baseline = File.ReadAllBytes(Path.Combine(_source, "assets", "cards", "index.json"));
        File.WriteAllBytes(Path.Combine(folder, "index.json"), baseline);
        var catalog = JsonNode.Parse(baseline)!;
        catalog["snapshot"] = "fixture-new";
        catalog["cards"]!.AsArray().Add(new
        {
            id = "99999001", deck_code_id = "x_Z-0", name = "追加测试卡", aliases = Array.Empty<string>(),
            base_cost = 3, type = "spell", image_id = "999990010"
        });
        byte[] Pack(int version)
        {
            using var stream = new MemoryStream();
            using (var archive = new ZipArchive(stream, ZipArchiveMode.Create, true))
            {
                using (var metadata = archive.CreateEntry("resource.json").Open())
                    JsonSerializer.Serialize(metadata, new
                    {
                        schema_version = 1, version, snapshot = "fixture-new", art_version = "art-test", image_count = 1
                    });
                using (var index = archive.CreateEntry("index.json").Open()) JsonSerializer.Serialize(index, catalog);
                using var image = new SKBitmap(120, 65);
                image.Erase(SKColors.Blue);
                using var data = image.Encode(SKEncodedImageFormat.Webp, 80);
                using var entry = archive.CreateEntry("art/999990010.webp").Open();
                data.SaveTo(entry);
            }
            return stream.ToArray();
        }

        var cache = Path.Combine(fixture.Root, "cache");
        var import = Path.Combine(folder, "import.zip");
        File.WriteAllBytes(import, Pack(1));
        var update = Pack(2);
        const string refs = "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/";
        var latest = new CardResourceRelease(1, 2, "fixture-new", "art-test", 1, update.Length,
            Convert.ToHexStringLower(SHA256.HashData(update)), refs + "tags/cards-2/cards.zip");
        var remote = latest;
        var downloads = 0;
        var redirect = false;
        using var client = new HttpClient(new ResourceHost(uri =>
        {
            if (uri.AbsoluteUri == refs + "heads/card-resources/version.json")
                return new(HttpStatusCode.OK) { Content = new ByteArrayContent(
                    JsonSerializer.SerializeToUtf8Bytes(remote, TrackerSnapshot.Json)) };
            Check(uri.AbsoluteUri == latest.Url, "Untrusted host contacted");
            if (redirect)
                return new(HttpStatusCode.Found) { Headers = { Location = new Uri("https://example.invalid/redirect") } };
            downloads++;
            return new(HttpStatusCode.OK) { Content = new ByteArrayContent(update) };
        }));
        var code = Deck.Replace("cfgE", "x_Z-0");
        TrackerViewModel Open() => new(fixture.Root, code, new TrackerStore(fixture.Root),
            _ => Task.CompletedTask, () => { }, _ => false, cache, new CardResourceFeed(client));
        var view = Open();
        await view.StartResourcesAsync();
        Check(!view.StartCommand.CanExecute(null) && view.ActivePack is null, "No pack should be active yet");
        await view.ImportResourcesAsync(import);
        Check(view.ActivePack?.Version == 1 && view.StartCommand.CanExecute(null)
            && view.Entries.Single(row => row.CardId == "99999001").PackedArt?.Length > 0,
            "Import did not immediately refresh the new card and art");
        remote = latest with { Url = "https://example.invalid/cards.zip" };
        await view.CheckResourcesAsync(false);
        Check(!view.HasResourceUpdate && downloads == 0, "Accepted untrusted manifest URL");
        remote = latest with { Sha256 = new string('0', 64) };
        await view.CheckResourcesAsync(false);
        Check(view.HasResourceUpdate && downloads == 0, "Check-only mode fetched an asset");
        await view.DownloadResourcesAsync();
        Check(view.ActivePack?.Version == 1 && downloads == 1, "Hash mismatch replaced working pack");
        remote = latest;
        redirect = true;
        await view.CheckResourcesAsync(false);
        await view.DownloadResourcesAsync();
        Check(view.ActivePack?.Version == 1 && downloads == 1, "Followed an untrusted redirect");
        redirect = false;
        view.CheckCardUpdates = view.AutoDownloadCards = true;
        view.SavePreferences();
        view = Open();
        view.Begin(true);
        await view.StartResourcesAsync();
        Check(downloads == 2 && view.ActivePack is null, "Active match switched to a different index");
        view.End("test");
        Check(view.ActivePack?.Version == 2 && !view.HasResourceUpdate, "Missing deferred update");
        var persisted = Open();
        await persisted.StartResourcesAsync();
        Check(persisted.ActivePack?.Version == 2 && downloads == 2, "Failed to reuse cached update");
        var ready = new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
        fixture.Service.TrackerUpdated += (_, snapshot) =>
        {
            if (snapshot.Ranges.ContainsKey("99999001")) ready.TrySetResult(true);
        };
        var run = fixture.Service.RunAsync((fixture.Root, _python), new(Serial: "fixture"),
            new AutomationRequest.Execute("tracker", DeckCode: code), fixture.Output.Enqueue, trackerPack: persisted.ActivePack);
        try
        {
            await Task.WhenAny(run, ready.Task).WaitAsync(TimeSpan.FromSeconds(10));
            Check(ready.Task.IsCompletedSuccessfully, "Python did not see the new card: " + string.Join(" | ", fixture.Output));
        }
        finally { await fixture.Service.StopAsync(); }
        Check(await run == 130, "Tracker fixture did not stop");
    }
}
