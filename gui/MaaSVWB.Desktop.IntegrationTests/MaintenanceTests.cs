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
                Check(request.Method == HttpMethod.Get && request.Headers.Authorization is null && request.Content is null
                    && request.RequestUri?.Host == "api.github.com", "Update check sent credentials or private data");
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

        public static async Task RunAsync()
        {
            using var fixture = new Fixture("normal");
            var old = JsonSerializer.Deserialize<FrontendSettings>("{}")!.Maintenance;
            Check(old is { CheckOnStartup: true, IncludePrereleases: false, LogLimit: 2000, RetentionDays: 7, AutoClean: false },
                "Old desktop settings lost their defaults or silently enabled deletion");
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
            using var vm = new MaintenanceViewModel(old, root, () => (root, _python), () => busy, false, client);
            Check(responses.Count == 0, "Constructing the VM triggered external actions");
            await vm.StartAsync();
            await vm.StartAsync();
            Check(responses.Count == 1 && vm.LatestVersion == "v0.13.0" && vm.Notes == "Stable notes", vm.UpdateStatus);
            vm.Channel = 1;
            Check(!vm.HasRelease && vm.Settings.IncludePrereleases, "Switching channels kept the old release");
            var latest = await ReleaseCatalog.LatestAsync(true, default, client);
            Check(latest is { Tag: "v0.14.0-rc.10", Notes: "Test notes" }
                && latest.Page == "https://github.com/allenx555/MaaSVWB/releases/tag/v0.14.0-rc.10", "Incorrect preview release");
            vm.CheckOnStartup = false;
            using var off = new MaintenanceViewModel(vm.Settings, root, () => (root, _python), () => false, false, client);
            await off.StartAsync();
            Check(responses.Count == 2, "Disabled update check still made a request");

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
            File.WriteAllText(script, selfCheck.Replace("os.getcwd()", "'wrong-project'"));
            await vm.SelfCheckAsync();
            Check(vm.Diagnostics.Contains("未收到"), "Accepted an event from a different project");
            File.WriteAllText(script, "print('no terminal event')");
            await vm.SelfCheckAsync();
            Check(vm.Diagnostics.Contains("未收到"), "Accepted a missing self-check event");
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
            OldFile("maafw.log");
            OldFile("manual-test.log");
            OldFile("on_error/用户截图.jpg");
            OldFile("vision/account.json");
            OldFile($"vision/自留/{timestamp}_保留.jpg", jpeg);
            OldFile($"vision/{timestamp}_文件头不符.jpg");
            OldFile($"other/{timestamp}_截图.png", png);
            File.SetLastWriteTimeUtc(OldFile($"on_error/{timestamp}_new.png", png), DateTime.UtcNow);
            var report = DiagnosticRetention.Inspect(root, 7, false, default);
            Check(report is { Count: 4, Bytes: 20 } && File.Exists(backup), $"Unsafe cleanup preview: {report}");
            using var held = File.Open(backup, FileMode.Open, FileAccess.ReadWrite, FileShare.None);
            Check(DiagnosticRetention.Inspect(root, 7, false, default) is { Count: 3, Skipped: 1 },
                "An in-use file was included in cleanup");
        }
    }
}
