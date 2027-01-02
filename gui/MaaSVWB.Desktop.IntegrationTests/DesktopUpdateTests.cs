using System.Diagnostics;
using System.IO.Compression;
using System.Net;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static class DesktopUpdateTests
    {
        private const string Old = "v1.2.3", Next = "v1.2.4";
        private const string Asset = "MaaSVWB-win-x86_64-v1.2.4.zip";
        internal const string RawUrl = "https://raw.githubusercontent.com/allenx555/MaaSVWB/refs/heads/update-resources/version.json";
        private static string Digest(byte[] bytes) => Convert.ToHexStringLower(SHA256.HashData(bytes));
        private static string Interface(string tag) => JsonSerializer.Serialize(new { name = "MaaSVWB", version = tag });

        private sealed class Feed(byte[] bytes) : HttpMessageHandler
        {
            public int Requests;
            public string Redirect = "https://release-assets.githubusercontent.com/asset";
            public byte[] Data = bytes.ToArray();
            public bool Wait;
            public string Tag = Next;
            public Func<HttpResponseMessage>? RawResponse;
            public HttpStatusCode ApiStatus = HttpStatusCode.OK;
            public string Json => JsonSerializer.Serialize(new
            {
                tag_name = Tag, draft = false, prerelease = Tag.Contains('-'), body = "### 更新公告\r\n- 修复启动",
                assets = new[] { "aarch64", "x86_64" }.Select(arch => new
                {
                    name = $"MaaSVWB-win-{arch}-{Tag}.zip", size = bytes.Length, state = "uploaded",
                    digest = "sha256:" + Digest(bytes), browser_download_url = "https://untrusted.invalid/zip"
                })
            });

            protected override async Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
            {
                Requests++;
                Check(request.Headers.Authorization == null && request.Method == HttpMethod.Get && request.Content == null,
                    "Unexpected credentials or upload");
                var uri = request.RequestUri!;
                if (uri.AbsoluteUri == RawUrl)
                    return RawResponse?.Invoke() ?? Ok(Snapshot(Json));
                if (uri.AbsoluteUri == "https://api.github.com/repos/allenx555/MaaSVWB/releases/latest")
                {
                    Check(Requests == 2 && RawResponse != null, "Expected Raw first and a single API fallback");
                    return new(ApiStatus) { Content = new StringContent(Json) };
                }
                var arch = RuntimeInformation.ProcessArchitecture == Architecture.Arm64 ? "aarch64" : "x86_64";
                if (uri.AbsoluteUri == $"{ReleaseCatalog.Repository}/releases/download/{Next}/MaaSVWB-win-{arch}-{Next}.zip")
                    return new(HttpStatusCode.Redirect) { Headers = { Location = new Uri(Redirect) } };
                Check(uri.AbsoluteUri == "https://release-assets.githubusercontent.com/asset", "Unsafe download URL");
                if (Wait) await Task.Delay(Timeout.Infinite, token);
                return new(HttpStatusCode.OK) { Content = new ByteArrayContent(Data) };
            }
        }

        private static HttpResponseMessage Ok(string json) => new(HttpStatusCode.OK) { Content = new StringContent(json) };
        private static string Snapshot(params string[] releases) =>
            """{"schema_version":1,"releases":[""" + string.Join(',', releases) + "]}";

        internal static async Task CatalogAsync()
        {
            using var feed = new Feed([1, 2, 3]);
            using var client = new HttpClient(feed);
            var stable = feed.Json;
            feed.Tag = "v1.3.0-beta.10";
            var beta = feed.Json;
            feed.Tag = "v1.3.0-beta.2";
            var snapshot = Snapshot(beta, stable, feed.Json);
            feed.RawResponse = () => Ok(snapshot);
            Check((await ReleaseCatalog.LatestAsync(false, default, client))?.Tag == Next &&
                (await ReleaseCatalog.LatestAsync(true, default, client))?.Tag == "v1.3.0-beta.10" && feed.Requests == 2,
                "Raw channel selection or numeric version ordering failed");

            feed.Tag = Next;
            async Task Fallback(Func<HttpResponseMessage> response)
            {
                feed.Requests = 0;
                feed.RawResponse = response;
                var result = await ReleaseCatalog.LatestAsync(false, default, client);
                Check(result is { Tag: Next, Package: not null } && feed.Requests == 2, "Missing API fallback");
            }
            await Fallback(() => throw new HttpRequestException("Raw unavailable"));
            await Fallback(() => throw new TaskCanceledException("Raw timed out"));
            await Fallback(() => new(HttpStatusCode.Forbidden));
            foreach (var bad in new[] { "{", "null", Snapshot(), Snapshot(beta), Snapshot(stable).Replace("version\":1", "version\":2"),
                Snapshot(stable.Replace(Next, @"\ud800")), Snapshot(stable.Replace("sha256:", "md5:")),
                Snapshot(stable.Replace("uploaded", "new")),
                Snapshot(stable.Replace("draft\":false", "draft\":true")), Snapshot(stable.Replace(Next, "v1.2.4/../bad")),
                Snapshot(beta.Replace("prerelease\":true", "prerelease\":false")), Snapshot(stable) + new string(' ', 1024 * 1024) })
                await Fallback(() => Ok(bad));

            feed.Requests = 0;
            feed.ApiStatus = HttpStatusCode.Forbidden;
            feed.RawResponse = () => new(HttpStatusCode.NotFound);
            try { await ReleaseCatalog.LatestAsync(false, default, client); throw new Exception("Suppressed API failure"); }
            catch (HttpRequestException e) when (e.StatusCode == HttpStatusCode.Forbidden) { }
            using var cancel = new CancellationTokenSource();
            feed.Requests = 0;
            feed.RawResponse = () => { cancel.Cancel(); throw new OperationCanceledException(cancel.Token); };
            try { await ReleaseCatalog.LatestAsync(false, cancel.Token, client); throw new Exception("Suppressed caller cancellation"); }
            catch (OperationCanceledException) { }
            Check(feed.Requests == 1, "Caller cancellation triggered an API request");
        }

        internal static async Task DownloadAsync()
        {
            using var fixture = new Fixture("normal");
            var root = Directory.CreateDirectory(Path.Combine(fixture.Root, "已安装")).FullName;
            File.WriteAllText(Path.Combine(root, "interface.json"), Interface(Old));
            byte[] bytes = [1, 2, 3];
            using var feed = new Feed(bytes);
            using var client = new HttpClient(feed);
            using var metadata = JsonDocument.Parse(feed.Json);
            var release = metadata.RootElement;
            Check(ReleasePackage.Find(release, Next, Architecture.X64)?.Name == Asset &&
                ReleasePackage.Find(release, Next, Architecture.Arm64)?.Name == Asset.Replace("x86_64", "aarch64") &&
                ReleasePackage.Find(release, Next, Architecture.X86) == null &&
                ReleasePackage.Find(release, Old, Architecture.X64) == null, "Wrong release or architecture");
            foreach (var invalid in new[] { feed.Json.Replace("sha256:", ""), feed.Json.Replace("uploaded", "new"),
                feed.Json.Replace("aarch64", "x86_64"), feed.Json.Replace(Digest(bytes), new string('z', 64)) })
            {
                using var bad = JsonDocument.Parse(invalid);
                Check(ReleasePackage.Find(bad.RootElement, Next, Architecture.X64) == null, "Accepted unsafe asset");
            }

            var daily = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), fixture.Root);
            var activity = new ActivityViewModel(daily, fixture.Root);
            var busy = false;
            using var vm = new MaintenanceViewModel(new(), fixture.Root, () => (fixture.Root, _python), () => busy,
                false, activity, client) { InstallRoot = root, RestartForUpdate = _ => throw new Exception("Unexpected exit") };
            bool Clean() => !Directory.EnumerateFiles(root, "*.zip").Any() && !vm.ReadyToInstall;
            await vm.StartAsync();
            Check(feed.Requests == 1 && vm.HasUpdate && vm.CanDownload && Clean(), "Startup downloaded the package");
            Check(vm.Notes == "更新公告\n• 修复启动", "Missing release announcement");
            await vm.DownloadUpdate.ExecuteAsync(null);
            Check(vm.ReadyToInstall && !vm.CanDownload && !vm.CanCheck && vm.Percent == 100 &&
                File.ReadAllBytes(Directory.GetFiles(root, "*.zip").Single()).SequenceEqual(bytes) &&
                !Directory.EnumerateFiles(fixture.Root, "*.zip").Any(), vm.UpdateStatus);
            vm.Channel = 1;
            await vm.CheckNow.ExecuteAsync(null);
            Check(feed.Requests == 3 && vm.Channel == 0 && vm.ReadyToInstall, "Release changed during confirmation");
            busy = true;
            await vm.InstallUpdate.ExecuteAsync(null);
            Check(vm.ReadyToInstall && vm.UpdateStatus.Contains("等待"), "Exit attempted while busy");
            vm.CancelUpdate.Execute(null);
            Check(Clean() && vm.CanDownload, "Declining the update did not remove the download");
            feed.Wait = true;
            var waiting = vm.DownloadUpdate.ExecuteAsync(null);
            Check(vm.Downloading, "Missing download state");
            vm.CancelUpdate.Execute(null);
            await waiting;
            Check(Clean() && vm.UpdateStatus.Contains("取消"), "Download was not cancelled");
            feed.Wait = false;
            foreach (var invalid in new byte[][] { [3, 2, 1], [1], [1, 2, 3, 4] })
            {
                feed.Data = invalid;
                await vm.DownloadUpdate.ExecuteAsync(null);
                Check(Clean() && vm.CanDownload, "Corrupt or incomplete download was retained");
            }
            feed.Data = bytes;
            foreach (var redirect in new[] { "https://github.com.evil.invalid/new", "http://release-assets.githubusercontent.com/new" })
            {
                feed.Redirect = redirect;
                await vm.DownloadUpdate.ExecuteAsync(null);
                Check(Clean(), "Followed untrusted redirect");
            }
            feed.Tag = Old;
            await vm.CheckNow.ExecuteAsync(null);
            Check(!vm.HasUpdate && !vm.CanDownload, "Offered the current version");
        }

        internal static Task NoticeAsync()
        {
            using var fixture = new Fixture("normal");
            var root = Directory.CreateDirectory(Path.Combine(fixture.Root, "新版")).FullName;
            File.WriteAllText(Path.Combine(root, "interface.json"), Interface(Next));
            const string key = UpdateNotice.Variable;
            var original = Environment.GetEnvironmentVariable(key);
            try
            {
                Environment.SetEnvironmentVariable(key, null);
                var notes = ReleaseCatalog.DisplayNotes(new string('测', 3999) + "🐛");
                Check(!notes.Contains('\ud83d') && notes.Contains("完整说明"), "Truncated emoji in release notes");
                var notice = new UpdateNotice(Old, Next, notes);
                var start = new ProcessStartInfo();
                notice.Attach(start);
                Check(Environment.GetEnvironmentVariable(key) == null, "Notice leaked to the parent");
                foreach (var windows in new[] { false, true })
                {
                    string[] args = [DesktopUpdater.RestartArgument(windows)];
                    Environment.SetEnvironmentVariable(key, start.Environment[key]);
                    Check(UpdateNotice.Take(args, root) == notice && UpdateNotice.Take(args, root) == null,
                        "Missing or repeated announcement");
                    foreach (var previous in new[] { "v0.26.2", "v0.27.0" })
                    {
                        Environment.SetEnvironmentVariable(key, JsonSerializer.Serialize(notice with { Previous = previous }));
                        var message = UpdateNotice.Take(args, root)?.Notes;
                        Check(message != null && message.StartsWith("「保存识别调试图」") && message.Contains("设置 → 调试")
                            && message.Contains("关闭") && message.Contains("保存设置") && message.EndsWith(notes)
                            && UpdateNotice.Take(args, root) == null, "Missing or repeated drawing notice on upgrade");
                    }
                }
                Environment.SetEnvironmentVariable(key, start.Environment[key]);
                Check(UpdateNotice.Take([], root) == null && Environment.GetEnvironmentVariable(key) == null,
                    "Ordinary launch displayed an announcement");
                foreach (var invalid in new[] { "{", "null", JsonSerializer.Serialize(notice with { Tag = "v1.2.5" }),
                    JsonSerializer.Serialize(notice with { Previous = Next }), JsonSerializer.Serialize(notice with { Previous = "v2.0.0" }) })
                {
                    Environment.SetEnvironmentVariable(key, invalid);
                    Check(UpdateNotice.Take(["--no-admin"], root) == null && Environment.GetEnvironmentVariable(key) == null,
                        "Invalid, stale or rolled back announcement");
                }
                CheckCombinedNotice(root);
            }
            finally { Environment.SetEnvironmentVariable(key, original); }
            return Task.CompletedTask;
        }

        private static void CheckCombinedNotice(string root)
        {
            var catalog = Directory.CreateDirectory(Path.Combine(root, "catalog"));
            var path = Path.Combine(catalog.FullName, "release_history.json");
            string? Restart(string previous, string tag, string history, bool windows = false)
            {
                File.WriteAllText(Path.Combine(root, "interface.json"), Interface(tag));
                File.WriteAllText(path, history);
                var notice = new UpdateNotice(previous, tag, "下载时的摘要");
                string[] args = [DesktopUpdater.RestartArgument(windows)];
                Environment.SetEnvironmentVariable(UpdateNotice.Variable, JsonSerializer.Serialize(notice));
                var message = UpdateNotice.Take(args, root)?.Notes;
                Check(UpdateNotice.Take(args, root) == null, "A second announcement was queued after the combined notice");
                return message;
            }

            var details = new string('测', 5000) + "🐛";
            var history = JsonSerializer.Serialize(new Dictionary<string, string>
            {
                ["v1.9.0"] = "### 本次更新\r\n- 改进连接",
                ["v1.8.0"] = "already installed",
                ["v1.10.0-beta.2"] = "beta two",
                ["v1.10.0"] = $"## v1.10.0 · 更新助手\n- 修复启动\n\n## 详细变更\n{details}",
                ["v1.10.0-beta.10"] = "beta ten",
                ["v1.11.0"] = "future",
                ["cards-42"] = "resource"
            });
            var stable = $"v1.10.0 · 更新助手\n• 修复启动\n\n详细变更\n{details}";
            var middle = "v1.9.0\n本次更新\n• 改进连接";
            Check(Restart("v1.8.0", "v1.10.0", history) == $"{stable}\n\n{middle}",
                "Stable notice omitted, truncated, duplicated or misordered release notes");
            Check(Restart("v1.9.0", "v1.10.0", history) == stable, "Adjacent upgrade repeated prior changes");
            Check(Restart("v1.8.0", "v1.10.0-beta.10", history) ==
                $"v1.10.0-beta.10\nbeta ten\n\nv1.10.0-beta.2\nbeta two\n\n{middle}",
                "Preview notice did not include intervening previews and stable releases in numeric order");
            foreach (var bad in new[] { "{", "null", """{"v1.9.0":"stale"}""", """{"v1.10.0":42}""" })
                Check(Restart("v1.8.0", "v1.10.0", bad) == "下载时的摘要", "Lost notice on invalid history");

            var warning = MaaSVWB.Desktop.I18n.Tr("updates.debugImages");
            var skipped = JsonSerializer.Serialize(new Dictionary<string, string>
            {
                ["v0.27.1"] = $"## 0.27.1 (2027-01-01)\n### 注意事项\n- {warning}\n- 其他提醒",
                ["v0.28.0"] = "- 新功能",
                ["v0.28.1"] = "- 修复问题"
            });
            foreach (var windows in new[] { false, true })
                Check(Restart("v0.27.0", "v0.28.1", skipped, windows) ==
                    $"{warning}\n\nv0.28.1\n• 修复问题\n\nv0.28.0\n• 新功能\n\nv0.27.1 (2027-01-01)\n注意事项\n• 其他提醒",
                    "Expected one notice with the privacy warning and all three releases");
        }

        private static byte[] Archive(string version, string? extra = null, string? omit = null)
        {
            using var output = new MemoryStream();
            using (var archive = new ZipArchive(output, ZipArchiveMode.Create, true))
            {
                void Write(string name, string content)
                {
                    using var writer = new StreamWriter(archive.CreateEntry(name).Open());
                    writer.Write(content);
                }
                Write("interface.json", Interface(version));
                foreach (var name in new[] { "MaaSVWB.exe", "runtime/MaaSVWB.Agent.exe", "runtime/MaaSVWB.Runner.exe",
                    "resource/default_pipeline.json", "catalog/automation_tasks.json", "catalog/puzzle_catalog.json",
                    "catalog/tutorial_catalog.json", "battle/card_catalog.json", "battle/profiles/default.json",
                    "cards/index.json", "README.md", "licenses/license.txt", "runtime/_runner/base_library.zip",
                    "resource/model/ocr/det.onnx", "resource/model/ocr/rec.onnx", "resource/model/ocr/keys.txt",
                    "i18n/ui/zh-Hans.json", "i18n/game/zh-Hans/pack.json", "i18n/game/zh-Hans/solutions.json",
                    "i18n/game/zh-Hans/recognition.json", "i18n/game/zh-Hans/pipeline/battle.json" })
                    if (name != omit) Write(name, version);
                if (extra != null) Write(extra, "extra");
            }
            return output.ToArray();
        }

        internal static async Task RuntimeAsync()
        {
            using var fixture = new Fixture("normal");
            var stage = Path.Combine(fixture.Root, "新版 目录", ".new");
            ZipFile.ExtractToDirectory(new MemoryStream(Archive(Next)), stage);
            var called = new List<string>();
            string Report(string role, string native, string root, string state = "succeeded") =>
                "@maasvwb-event " + JsonSerializer.Serialize(new
                {
                    @event = "self_check", state, role, native_check = native, project_root = root
                }) + "\n";
            var runner = Report("runner", "resource_registration", stage);
            var agent = Report("agent", "agent_library_load", stage);
            async Task<string> Probe(ProcessStartInfo start, TimeSpan timeout)
            {
                var file = Path.GetRelativePath(stage, start.FileName).Replace('\\', '/');
                called.Add(file);
                Check(start.WorkingDirectory == stage && !start.UseShellExecute && start.CreateNoWindow &&
                    start.RedirectStandardInput && start.RedirectStandardOutput && start.RedirectStandardError &&
                    start.ArgumentList.Single() == (file == "MaaSVWB.exe" ? "--check-runtime" : "--self-check") &&
                    !new[] { "MAASVWB_ROOT", "MAAFW_BINARY_PATH", "PYTHONPATH", "PYTHONHOME" }.Any(start.Environment.ContainsKey),
                    "Staged probe inherited the parent's runtime or update pipes");
                // Exercise both redirected streams, UTF-8 paths and stdin EOF with a real child.
                start.FileName = _python;
                start.ArgumentList.Clear();
                start.ArgumentList.Add("-c");
                start.ArgumentList.Add("import sys; assert not sys.stdin.read(); print('ready'); " +
                    "sys.stderr.write('!'*131072); print(sys.argv[1])");
                start.ArgumentList.Add(file switch
                {
                    "runtime/MaaSVWB.Runner.exe" => runner,
                    "runtime/MaaSVWB.Agent.exe" => agent,
                    _ => ""
                });
                return await UpdateRuntimeCheck.RunAsync(start, timeout);
            }
            await UpdateRuntimeCheck.VerifyAsync(stage, Probe);
            Check(called.SequenceEqual(["MaaSVWB.exe", "runtime/MaaSVWB.Runner.exe", "runtime/MaaSVWB.Agent.exe"]),
                "Did not check all three staged executables");

            foreach (var bad in new[] { "", "@maasvwb-event {", runner + runner, agent,
                         Report("runner", "agent_library_load", stage), Report("runner", "resource_registration", fixture.Root),
                         Report("runner", "resource_registration", stage, "failed") })
            {
                try
                {
                    await UpdateRuntimeCheck.VerifyAsync(stage, (start, _) =>
                        Task.FromResult(Path.GetFileName(start.FileName) == "MaaSVWB.Runner.exe" ? bad : ""));
                    throw new Exception("Accepted an invalid self-check");
                }
                catch (InvalidDataException e) when (e.Message.Contains("Runner")) { }
            }
            foreach (var mode in new[] { "broken", "nonzero", "timeout" })
            {
                try
                {
                    await UpdateRuntimeCheck.VerifyAsync(stage, (start, timeout) =>
                    {
                        if (Path.GetFileName(start.FileName) != "MaaSVWB.Agent.exe") return Task.FromResult(runner);
                        if (mode == "broken") return UpdateRuntimeCheck.RunAsync(start, timeout);
                        start.FileName = _python;
                        start.ArgumentList.Clear();
                        start.ArgumentList.Add("-c");
                        start.ArgumentList.Add(mode == "timeout" ? "import time; time.sleep(10)" :
                            "import sys; print(sys.argv[1]); sys.exit(1)");
                        start.ArgumentList.Add(agent);
                        return UpdateRuntimeCheck.RunAsync(start, mode == "timeout" ? TimeSpan.FromMilliseconds(300) : timeout);
                    });
                    throw new Exception("Accepted a broken Agent");
                }
                catch (InvalidDataException e) when (mode != "timeout" && e.Message.Contains("Agent")) { }
                catch (TimeoutException e) when (mode == "timeout" && e.Message.Contains("Agent")) { }
            }
        }

        internal static Task InstallAsync()
        {
            using var fixture = new Fixture("normal");
            var root = Path.Combine(fixture.Root, "测试 目录");
            const string languageFile = "i18n/game/zh-Hans/pipeline/battle.json";
            ZipFile.ExtractToDirectory(new MemoryStream(Archive(Old, omit: languageFile)), root);
            string Local(string name) => Path.Combine(root, name);
            void UserFile(string name)
            {
                Directory.CreateDirectory(Path.GetDirectoryName(Local(name))!);
                File.WriteAllText(Local(name), "mine");
            }
            string[] personal = ["debug/my.log", "config/saved.json", "my.txt", "battle/profiles/custom.json"];
            foreach (var name in personal) UserFile(name);
            UserFile("battle/profiles/default.json");
            UserFile("resource/removed.json");
            UpdateInstallation Create(byte[] zip, bool tamper = false)
            {
                var download = new UpdateDownload(root, Guid.NewGuid(), new(Next, Asset, zip.Length, Digest(zip)));
                if (tamper) zip[0] ^= 1;
                File.WriteAllBytes(download.Path, zip);
                var result = new UpdateInstallation(download, Old);
                Directory.CreateDirectory(result.Backup);
                File.Copy(result.Original, result.Helper);
                return result;
            }
            var missing = Create(Archive(Next, omit: languageFile));
            missing.CheckTarget();
            try { missing.Extract(); throw new Exception("Accepted incomplete update"); }
            catch (InvalidDataException e) when (e.Message.Contains(languageFile)) { }
            Check(!Directory.Exists(missing.Stage), "Extracted before checking all required files");
            var agent = Local("runtime/MaaSVWB.Agent.exe");
            File.Move(agent, agent + ".moved");
            try { missing.CheckTarget(); throw new Exception("Accepted unrelated install"); }
            catch (InvalidDataException) { }
            finally { File.Move(agent + ".moved", agent); }
            foreach (var bad in new[] { "history/notes.json", "resource/../my.txt", "runtime/bad:ads", "resource/a\\b", "debug/file",
                "cards/INDEX.json", "catalog/file. ", "config/settings.json" })
            {
                try { Create(Archive(Next, bad)).Extract(); throw new Exception("Unsafe ZIP entry " + bad); }
                catch (InvalidDataException) { }
            }
            try { Create(Archive(Old)).Extract(); throw new Exception("Mismatched package version"); }
            catch (InvalidDataException) { }
            try { Create(Archive(Next), true).Extract(); throw new Exception("Replaced ZIP after verification"); }
            catch (InvalidDataException error) when (error.Message.Contains("已改变")) { }
            var install = Create(Archive(Next, "catalog/release_history.json"));
            install.Extract();
            void Intact() => Check(ReleaseCatalog.CurrentVersion(root) == Old && File.ReadAllText(install.Original) == Old &&
                File.ReadAllText(Local("runtime/MaaSVWB.Runner.exe")) == Old && !File.Exists(Local(languageFile)) &&
                personal.All(path => File.ReadAllText(Local(path)) == "mine"), "Old installation changed");
            using (File.Open(Local("runtime/MaaSVWB.Runner.exe"), FileMode.Open, FileAccess.Read, FileShare.Read))
            {
                try { install.Replace(() => throw new Exception("Restarted with active Runner")); }
                catch (IOException) { }
                Intact();
            }
            using (File.Open(Local("README.md"), FileMode.Open, FileAccess.Read, FileShare.None))
            {
                try { install.Replace(() => throw new Exception("Restarted after partial replacement")); }
                catch (IOException) { }
                Intact();
            }
            var attempted = false;
            try
            {
                install.Replace(() =>
                {
                    attempted = true;
                    Check(ReleaseCatalog.CurrentVersion(root) == Next, "Restarted before replacement");
                    throw new InvalidOperationException("simulate failed launch");
                });
            }
            catch (InvalidOperationException e) when (e.Message == "simulate failed launch") { }
            Check(attempted, "No restart attempt");
            Intact();
            using var transient = File.Open(Local("runtime/_runner/base_library.zip"), FileMode.Open, FileAccess.Read, FileShare.None);
            using var unlock = new Timer(_ => transient.Dispose(), null, 1900, Timeout.Infinite);
            install.Replace(() => Check(File.ReadAllText(install.Original) == Next, "Relaunch target changed"));
            Check(ReleaseCatalog.CurrentVersion(root) == Next && File.ReadAllText(install.Helper) == Old &&
                ReleaseCatalog.CurrentVersion(install.Backup) == Old &&
                File.ReadAllText(Path.Combine(install.Backup, "battle/profiles/default.json")) == "mine" &&
                File.ReadAllText(Local("battle/profiles/default.json")) == Next && !File.Exists(Local("resource/removed.json")) &&
                File.ReadAllText(Local(languageFile)) == Next && File.ReadAllText(Local("catalog/release_history.json")) == "extra" &&
                personal.All(path => File.ReadAllText(Local(path)) == "mine"), "Backup or personal data lost");
            foreach (var windows in new[] { false, true })
            {
                string[] args = [DesktopUpdater.RestartArgument(windows)];
                Check(DesktopStartup.WindowsProfile(args) == windows &&
                    !DesktopStartup.ShouldRunDaily(args, new DesktopPreferences { RunDailyOnLaunch = true }, !windows),
                    "Restart replayed a daily task or changed the profile");
            }
            return Task.CompletedTask;
        }
    }
}
