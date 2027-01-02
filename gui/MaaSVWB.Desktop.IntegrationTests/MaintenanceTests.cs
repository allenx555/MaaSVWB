using System.Net;
using System.Text.Json;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static class MaintenanceTests
    {
        private sealed class Responses : HttpMessageHandler
        {
            public int Count { get; private set; }
            protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
            {
                Count++;
                Check(request.Method == HttpMethod.Get && request.Headers.Authorization is null && request.Content is null,
                    "Update check sent credentials or private data");
                if (request.RequestUri?.AbsoluteUri == DesktopUpdateTests.RawUrl)
                    return Task.FromResult(new HttpResponseMessage(HttpStatusCode.NotFound));
                Check(request.RequestUri?.Host == "api.github.com", "Unexpected fallback host");
                var json = request.RequestUri!.PathAndQuery switch
                {
                    "/repos/allenx555/MaaSVWB/releases/latest" =>
                        """{"tag_name":"v0.13.0","draft":false,"prerelease":false,"body":"Stable notes","html_url":"file:///bad"}""",
                    "/repos/allenx555/MaaSVWB/releases?per_page=30" =>
                        """
                        [
                          {"tag_name":"v9.2.0","draft":true},
                          {"tag_name":"v0.14.0-rc.2","draft":false},
                          {"tag_name":"v0.14.0-rc.10","draft":false,"body":"Test notes"},
                          {"tag_name":"v0.13.0","draft":false,"prerelease":false},
                          {"tag_name":"v2.0.0/../../bad","draft":false}
                        ]
                        """,
                    _ => throw new InvalidOperationException("Unexpected release query")
                };
                return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK) { Content = new StringContent(json) });
            }
        }

        private static void CheckDiagnosticSettings(string root)
        {
            var previous = SettingsStore.SettingsPath;
            try
            {
                SettingsStore.SettingsPath = Path.Combine(root, "settings.json");
                Check(SettingsStore.ReadStored().SaveDraw, "New profiles must save recognition images");
                foreach (var windows in new[] { false, true })
                {
                    var path = windows ? Path.Combine(root, "settings.windows.json") : SettingsStore.SettingsPath;
                    File.WriteAllText(path, """{"Maintenance":{}}""");
                    Check(SettingsStore.ReadStored(windows).Maintenance is { AutoClean: true, RetentionDays: 3 },
                        "An empty maintenance section did not use the new defaults");
                    foreach (var legacy in new[] { "{}", """{"SaveDraw":false}""", """{"SaveDraw":true}""" })
                    {
                        File.WriteAllText(path, legacy);
                        var settings = SettingsStore.ReadStored(windows);
                        Check(settings.SaveDraw, "Legacy profiles must start with recognition images enabled");
                        settings.SaveDraw = false;
                        SettingsStore.Save(settings, windows);
                        Check(!SettingsStore.ReadStored(windows).SaveDraw, "A saved opt-out was reset");
                    }
                    File.WriteAllText(path, """{"SaveRecognitionImages":false,"Maintenance":{"AutoClean":false,"RetentionDays":7,"LogLimit":400}}""");
                    var migrated = SettingsStore.ReadStored(windows);
                    Check(!migrated.SaveDraw && migrated.Maintenance is { AutoClean: true, RetentionDays: 3, LogLimit: 400 },
                        "The legacy off/7 pair was not migrated independently of screenshot saving");
                    migrated.Maintenance.AutoClean = false;
                    migrated.Maintenance.RetentionDays = 7;
                    SettingsStore.Save(migrated, windows);
                    Check(SettingsStore.ReadStored(windows).Maintenance is { AutoClean: false, RetentionDays: 7 },
                        "A saved off/7 preference was migrated again");
                    foreach (var (auto, days) in new[] { (false, 1), (true, 7), (false, 30), (true, 365) })
                    {
                        File.WriteAllText(path, JsonSerializer.Serialize(new { Maintenance = new { AutoClean = auto, RetentionDays = days } }));
                        var kept = SettingsStore.ReadStored(windows).Maintenance;
                        Check(kept.AutoClean == auto && kept.RetentionDays == days, "Changed a custom retention preference");
                    }
                }
            }
            finally { SettingsStore.SettingsPath = previous; }
        }

        public static async Task RunAsync()
        {
            using var fixture = new Fixture("normal");
            CheckDiagnosticSettings(fixture.Root);
            var old = JsonSerializer.Deserialize<FrontendSettings>("{}")!.Maintenance;
            Check(old is { CheckOnStartup: true, IncludePrereleases: false, LogLimit: 2000, RetentionDays: 3, AutoClean: true },
                "Missing desktop settings did not use the current defaults");
            var root = fixture.Root;
            Check(ReleaseCatalog.CurrentVersion(root) == "开发版", "Dev builds compared a template version");
            File.WriteAllText(Path.Combine(root, "interface.json"), """{"version":"v1.2.3-preview.1"}""");
            Check(ReleaseCatalog.CurrentVersion(root) == "v1.2.3-preview.1" && ReleaseCatalog.FrameworkVersion() != "未知",
                "Version metadata is missing");
            Check(ReleaseTag.Parse("v1.10.0")!.CompareTo(ReleaseTag.Parse("v1.9.0")) > 0
                && ReleaseTag.Parse("v1.0.0-beta10")!.CompareTo(ReleaseTag.Parse("v1.0.0-beta2")) > 0
                && ReleaseTag.Parse("v1.0.0")!.CompareTo(ReleaseTag.Parse("v1.0.0-rc.2")) > 0,
                "Incorrect numeric version ordering");

            using var responses = new Responses();
            using var client = new HttpClient(responses);
            var busy = false;
            var daily = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }), root);
            var activity = new ActivityViewModel(daily, root);
            var runner = _python;
            using var vm = new MaintenanceViewModel(old, root, () => (root, runner), () => busy, false, activity, client);
            Check(responses.Count == 0, "Constructing the VM triggered external actions");
            await vm.StartAsync();
            await vm.StartAsync();
            Check(responses.Count == 2 && vm.LatestVersion == "v0.13.0" && vm.Notes == "Stable notes", vm.UpdateStatus);
            vm.Channel = 1;
            Check(!vm.HasRelease && vm.Settings.IncludePrereleases, "Switching channels kept the old release");
            var latest = await ReleaseCatalog.LatestAsync(true, default, client);
            Check(latest is { Tag: "v0.14.0-rc.10", Notes: "Test notes" }
                && latest.Page == "https://github.com/allenx555/MaaSVWB/releases/tag/v0.14.0-rc.10", "Incorrect preview release");
            var afterChecks = responses.Count;
            Check(afterChecks == 4, "Expected Raw and API checks for each channel");
            vm.CheckOnStartup = false;
            using var off = new MaintenanceViewModel(vm.Settings, root, () => (root, _python), () => false, false, activity, client);
            await off.StartAsync();
            Check(responses.Count == afterChecks, "Disabled update check still made a request");

            const string sensitive = @"C:\Users\private42\settings.json 私密账号 192.0.2.55 serial-123 2.5.deck.secret history.db";
            async Task<string> Report()
            {
                string? name = null;
                using var output = new MemoryStream();
                output.Write(System.Text.Encoding.UTF8.GetBytes(string.Concat(Enumerable.Repeat(sensitive, 20))));
                output.Position = 0;
                await vm.ExportReportAsync(file => { name = file; return Task.FromResult<Stream?>(output); });
                var text = System.Text.Encoding.UTF8.GetString(output.ToArray());
                Check(name is not null && System.Text.RegularExpressions.Regex.IsMatch(name,
                    @"^MaaSVWB-diagnostic-[0-9]{8}-[0-9]{6}\.txt\z") && vm.Diagnostics.Contains("已保存")
                    && !vm.Working && !text.Contains(root) && !text.Contains("Traceback")
                    && !sensitive.Split(' ').Any(text.Contains), "Private fields in report or suggested filename");
                return text;
            }
            var empty = await Report();
            Check(empty.Contains("无运行记录") && empty.Contains("未执行"), "Reported data without a run or self-check");
            var at = DateTimeOffset.Now;
            activity.Append(at, sensitive);
            daily.History.Add(new(sensitive, at, at, "blocked", sensitive, sensitive, sensitive,
                [new(sensitive, sensitive, sensitive)], [], [], Scheduled: true));
            var script = Path.Combine(root, "tools", "run_android.py");
            const string selfCheck = """
                import json, os, sys
                assert sys.argv[1:] == ["--self-check"]
                print('@maasvwb-event ' + json.dumps(dict(event="self_check", state="succeeded", role="runner",
                    native_check="resource_registration", project_root=os.getcwd())))
                """;
            File.WriteAllText(script, selfCheck);
            await vm.SelfCheckAsync();
            Check(vm.Diagnostics.Contains("自检通过"), vm.Diagnostics);
            var shared = await Report();
            Check(shared.Contains("动作注册已确认") && shared.Contains("定时日常") && shared.Contains("任务受阻")
                && activity.CaptureExport()!.Text.Contains(sensitive), "Redacted and detailed exports were mixed");
            runner = "another-runtime";
            Check((await Report()).Contains("未执行"), "Reused self-check after runtime changed");
            runner = _python;
            File.WriteAllText(script, selfCheck.Replace("os.getcwd()", "'wrong-project'"));
            await vm.SelfCheckAsync();
            Check(vm.Diagnostics.Contains("未收到"), "Accepted an event from a different project");
            File.WriteAllText(script, "print('no terminal event')");
            await vm.SelfCheckAsync();
            Check(vm.Diagnostics.Contains("未收到"), "Accepted a missing self-check event");
            Check((await Report()).Contains("未收到"), "Missing terminal event reported success");
            File.WriteAllText(script, $"import sys\nprint(r'OCR model is missing or empty: {sensitive}', file=sys.stderr)\nsys.exit(1)");
            await vm.SelfCheckAsync();
            Check((await Report()).Contains("OCR 模型缺失"), "Missing resource went unreported");
            File.WriteAllText(script, $"raise RuntimeError(r'{sensitive}')");
            await vm.SelfCheckAsync();
            Check((await Report()).Contains("自检  失败"), "Self-check failure was lost");
            await vm.ExportReportAsync(_ => Task.FromResult<Stream?>(null));
            Check(!vm.Working && vm.Diagnostics.Contains("取消"), "Picker cancellation reported success");
            await vm.ExportReportAsync(_ => Task.FromResult<Stream?>(new MemoryStream([], writable: false)));
            Check(!vm.Working && vm.Diagnostics.Contains("导出失败") && File.ReadAllText(script).Contains(sensitive)
                && responses.Count == afterChecks, "Write failure, upload, or source mutation");
            busy = true;
            await vm.SelfCheckAsync();
            Check(vm.Diagnostics.Contains("等待"), "Self-check ran while exporting or running tasks");

            const string timestamp = "2026.02.23-13.00.00.123";
            string OldFile(string path, byte[]? contents = null)
            {
                var full = Path.Combine(root, "debug", path);
                Directory.CreateDirectory(Path.GetDirectoryName(full)!);
                File.WriteAllBytes(full, contents ?? [0, 1, 2, 3]);
                File.SetLastWriteTimeUtc(full, DateTime.UtcNow.AddDays(-9));
                return full;
            }
            var backup = OldFile($"maafw.bak.{timestamp}.log");
            byte[] jpeg = [0xff, 0xd8, 0xff, 0xdb];
            byte[] png = [0x89, 0x50, 0x4e, 0x47, 13, 10, 26, 10];
            OldFile($"vision/{timestamp}_示例.jpg", jpeg);
            OldFile($"windows/debug/on_error/{timestamp}_执行计划.png", png);
            OldFile("windows/startup-20261227-234418199-36868.log");
            OldFile("windows/debug/maafw.bak.log");
            OldFile("steam/debug/maafw.bak.log");
            OldFile("other/debug/maafw.bak.log");
            OldFile("steam/debug/manual.log");
            File.SetLastWriteTimeUtc(OldFile($"steam/debug/maafw.bak.{timestamp}.log"), DateTime.UtcNow);
            OldFile("maafw.log");
            OldFile("manual-test.log");
            OldFile("on_error/用户截图.jpg");
            OldFile("vision/account.json");
            OldFile($"vision/自留/{timestamp}_保留.jpg", jpeg);
            OldFile($"vision/{timestamp}_文件头不符.jpg");
            OldFile($"other/{timestamp}_截图.png", png);
            File.SetLastWriteTimeUtc(OldFile($"on_error/{timestamp}_new.png", png), DateTime.UtcNow);
            var report = DiagnosticRetention.Inspect(root, 7, false, default);
            Check(report is { Count: 6, Bytes: 28 } && File.Exists(backup), $"Unsafe cleanup preview: {report}");
            using var held = File.Open(backup, FileMode.Open, FileAccess.ReadWrite, FileShare.None);
            Check(DiagnosticRetention.Inspect(root, 7, false, default) is { Count: 5, Skipped: 1 },
                "An in-use file was included in cleanup");
        }
    }
}
