using System.IO.Compression;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text.Json;
using MaaSVWB.Desktop.Services;

// Built against each historical desktop, never the candidate's updater. Only
// the candidate's three offline self-check entry points are launched.
if (args is not [var previous, var target, var archivePath])
    throw new ArgumentException("Expected installed tag, target tag and release ZIP");
var archive = new FileInfo(archivePath);
var digest = Hash(archive.FullName);
var release = JsonSerializer.SerializeToElement(new
{
    assets = new[] { new { name = archive.Name, size = archive.Length, state = "uploaded", digest = "sha256:" + digest } }
});
var package = ReleasePackage.Find(release, target, RuntimeInformation.ProcessArchitecture)
    ?? throw new InvalidDataException($"{previous} cannot select {archive.Name} on {RuntimeInformation.ProcessArchitecture}");

// The driver runs in a disposable checkout. Deep Windows TEMP paths can
// exceed the native DLL loader limit after adding backup-*/.new/runtime.
var work = Directory.CreateDirectory(Path.GetRandomFileName());
try
{
    var root = work.CreateSubdirectory("旧版 with spaces").FullName;
    var appData = work.CreateSubdirectory("AppData").FullName;
    Environment.SetEnvironmentVariable("APPDATA", appData);

    // Independent old installation fixture. These marker files are only
    // inspected, locked and moved by the real historical installer.
    var original = new Dictionary<string, string>();
    void Seed(string relative, string content)
    {
        var path = Path.Combine(root, relative);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, content);
        original.Add(relative, content);
    }
    Seed("interface.json", JsonSerializer.Serialize(new { version = previous }));
    foreach (var name in new[] {
        "MaaSVWB.exe", "runtime/MaaSVWB.Runner.exe", "runtime/MaaSVWB.Agent.exe",
        "catalog/puzzle_catalog.json", "catalog/tutorial_catalog.json", "catalog/automation_tasks.json",
        "battle/card_catalog.json", "cards/index.json", "resource/default_pipeline.json",
        "runtime/_runner/base_library.zip", "resource/model/ocr/det.onnx", "resource/model/ocr/rec.onnx",
        "resource/model/ocr/keys.txt", "i18n/ui/zh-Hans.json", "i18n/game/zh-Hans/pack.json",
        "i18n/game/zh-Hans/solutions.json", "i18n/game/zh-Hans/recognition.json",
        "i18n/game/zh-Hans/pipeline/battle.json", "resource/obsolete.json", "licenses/old.txt" })
        Seed(name, previous);
    var personal = new[] { "config/settings.json", "debug/old.log", "battle/profiles/user_compat_test.json",
        Path.Combine(appData, "MaaSVWB", "settings.json"), Path.Combine(appData, "MaaSVWB", "daily-history.json") };
    foreach (var name in personal) Seed(name, "user data");

    using var download = new UpdateDownload(root, Guid.NewGuid(), package);
    File.Copy(archive.FullName, download.Path);
    var update = new UpdateInstallation(download, previous);
    Directory.CreateDirectory(update.Backup);
    File.Copy(update.Original, update.Helper);
    update.Extract();
    await UpdateRuntimeCheck.VerifyAsync(update.Stage);
    update.CheckRuntimeIdle();

    void CheckFiles(string directory, IEnumerable<string> names)
    {
        foreach (var name in names)
            if (File.ReadAllText(Path.Combine(directory, name)) != original[name])
                throw new InvalidDataException($"Original content changed: {name}");
    }
    var restarted = false;
    try
    {
        update.Replace(() =>
        {
            if (ReleaseCatalog.CurrentVersion(root) != target) throw new InvalidDataException("Incomplete replacement");
            restarted = true;
            throw new InvalidOperationException("Simulated restart failure");
        });
    }
    catch (InvalidOperationException error) when (restarted && error.Message == "Simulated restart failure") { }
    if (!restarted) throw new InvalidDataException("Missing restart attempt");
    CheckFiles(root, original.Keys);

    update.Replace(() => CheckFiles(root, personal));
    CheckFiles(update.Backup, original.Keys.Except(personal).Append("battle/profiles/user_compat_test.json"));
    if (ReleaseCatalog.CurrentVersion(root) != target || File.Exists(Path.Combine(root, "resource/obsolete.json")))
        throw new InvalidDataException("Old files left in installation");
    using var zip = ZipFile.OpenRead(archive.FullName);
    foreach (var entry in zip.Entries)
    {
        using var input = entry.Open();
        if (Hash(Path.Combine(root, entry.FullName)) != Convert.ToHexString(SHA256.HashData(input)))
            throw new InvalidDataException($"Update lost or changed {entry.FullName}");
    }
    Console.WriteLine($"PASS {previous} -> {target}: asset, extract, desktop/Runner/Agent, rollback, replacement, backup and user data");
}
finally
{
    work.Delete(recursive: true);
}

static string Hash(string file)
{
    using var input = File.OpenRead(file);
    return Convert.ToHexString(SHA256.HashData(input));
}
