using System.IO.Compression;
using System.Security.Cryptography;
using System.Text.Json;

namespace MaaSVWB.Desktop.Services;

// The desktop is a single-file publish. Its copy in the backup runs the update
// after the original process exits. Never move the portable directory itself.
internal sealed class UpdateInstallation(UpdateDownload download, string previous)
{
    internal const string Desktop = "MaaSVWB.exe";
    internal const string Runner = "runtime/MaaSVWB.Runner.exe";
    internal const string Agent = "runtime/MaaSVWB.Agent.exe";
    // Identify the running portable install independently of the incoming resources.
    private static readonly string[] InstalledRequired = [Desktop, "interface.json", Runner, Agent,
        "catalog/puzzle_catalog.json", "catalog/automation_tasks.json"];

    // The v0.28.0 package contract is compiled into the updater. Never load a
    // replacement policy from the installation directory or the downloaded ZIP.
    private sealed record Layout(string[] ManagedFiles, string[] ManagedFolders, string[] PackageRequired);
    private static readonly Layout Contract = ReadLayout();

    private static Layout ReadLayout()
    {
        using var stream = typeof(UpdateInstallation).Assembly.GetManifestResourceStream("MaaSVWB.update_layout.json")!;
        return JsonSerializer.Deserialize<Layout>(stream)!;
    }

    internal string Root => download.Root;
    internal string Backup => Path.Combine(Root, $"backup-{previous}-{download.Id:N}");
    internal string Stage => Path.Combine(Backup, ".new");
    internal string Helper => Path.Combine(Backup, Desktop);
    internal string Original => Path.Combine(Root, Desktop);

    internal void CheckTarget()
    {
        if (ReleaseTag.Parse(previous) is not { } current || ReleaseTag.Parse(download.Package.Tag) is not { } next ||
            next.CompareTo(current) <= 0 || ReleaseCatalog.CurrentVersion(Root) != previous ||
            !Path.IsPathFullyQualified(Root) || Root.StartsWith(@"\\", StringComparison.Ordinal) ||
            !DiagnosticPaths.SafeDirectory(new DirectoryInfo(Root)) ||
            Path.Exists(Path.Combine(Root, ".git")) || File.Exists(Path.Combine(Root, "tools", "run_android.py")) ||
            InstalledRequired.Any(name => !File.Exists(Path.Combine(Root, name))))
            throw new InvalidDataException("当前目录或版本不适合原地更新，请从发布页下载完整发行包。");
        foreach (var name in Contract.ManagedFiles.Concat(Contract.ManagedFolders))
        {
            var path = Path.Combine(Root, name);
            if (Path.Exists(path) && (File.GetAttributes(path).HasFlag(FileAttributes.ReparsePoint) ||
                Directory.Exists(path) != Contract.ManagedFolders.Contains(name)))
                throw new InvalidDataException($"程序目录中有链接或同名冲突，未替换 {name}。");
        }
    }

    internal void Extract()
    {
        CheckTarget();
        if (!DiagnosticPaths.SafeDirectory(new DirectoryInfo(Backup)) || Path.Exists(Stage))
            throw new IOException("更新暂存目录已被占用。");
        // Recheck on the same open handle that will be extracted. The user may
        // have left the downloaded package on disk for some time before confirming.
        using var file = File.OpenRead(download.Path);
        if (file.Length != download.Package.Bytes ||
            !Convert.ToHexString(SHA256.HashData(file)).Equals(download.Package.Sha256, StringComparison.OrdinalIgnoreCase))
            throw new InvalidDataException("安装包已改变，请重新下载。");
        file.Position = 0;
        using var archive = new ZipArchive(file, ZipArchiveMode.Read);
        var paths = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        long remaining = 2L * 1024 * 1024 * 1024;
        if (archive.Entries.Count > 20000) throw new InvalidDataException("安装包文件过多。");
        foreach (var entry in archive.Entries)
        {
            var parts = entry.FullName.Split('/');
            if (!(parts.Length == 1 ? Contract.ManagedFiles : Contract.ManagedFolders).Contains(parts[0]))
                throw new InvalidDataException($"更新器不支持安装包中的顶层路径「{parts[0]}」。");
            if (parts.Any(part => part.Length == 0 || part.EndsWith('.') || part.EndsWith(' ') ||
                    part.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0) ||
                !paths.Add(entry.FullName) || (entry.ExternalAttributes & (int)FileAttributes.ReparsePoint) != 0 ||
                ((entry.ExternalAttributes >> 16) & 0xf000) == 0xa000 || entry.Length < 0 || entry.Length > remaining)
                throw new InvalidDataException("安装包中有异常路径、链接、重复文件或解压大小超限。");
            remaining -= entry.Length;
        }
        foreach (var name in Contract.PackageRequired)
            if (archive.GetEntry(name) is not { Length: > 0 })
                throw new InvalidDataException($"发行包缺少必要文件或文件为空「{name}」。");
        var buffer = new byte[81920];
        foreach (var entry in archive.Entries)
        {
            var target = Path.Combine(Stage, entry.FullName);
            var directory = Directory.CreateDirectory(Path.GetDirectoryName(target)!);
            if (!DiagnosticPaths.SafeDirectory(directory)) throw new IOException("无法安全解压安装包。");
            using var input = entry.Open();
            using var output = new FileStream(target, FileMode.CreateNew, FileAccess.Write, FileShare.None);
            for (var left = entry.Length; left > 0;)
            {
                var count = (int)Math.Min(buffer.Length, left);
                input.ReadExactly(buffer, 0, count);
                output.Write(buffer, 0, count);
                left -= count;
            }
            if (input.ReadByte() != -1) throw new InvalidDataException("解压后的文件大小不符。");
        }
        if (ReleaseCatalog.CurrentVersion(Stage) != download.Package.Tag)
            throw new InvalidDataException("安装包版本与 GitHub 发布版本不一致。");
    }

    private void CopyCustomProfiles()
    {
        var profiles = new DirectoryInfo(Path.Combine(Root, "battle", "profiles"));
        if (!profiles.Exists) return;
        if (!DiagnosticPaths.SafeDirectory(profiles)) throw new IOException("旧版策略目录是链接，已停止更新。");
        var target = Directory.CreateDirectory(Path.Combine(Stage, "battle", "profiles"));
        foreach (var profile in profiles.EnumerateFiles("*.json"))
        {
            var destination = Path.Combine(target.FullName, profile.Name);
            if (!File.Exists(destination) && !profile.Attributes.HasFlag(FileAttributes.ReparsePoint))
                profile.CopyTo(destination);
        }
    }

    internal void CheckRuntimeIdle()
    {
        // Windows also prevents a directory rename while our own probes are open.
        // Close them before moving runtime, which itself fails if a job intervenes.
        foreach (var name in new[] { Runner, Agent })
        {
            try
            {
                using var probe = File.Open(Path.Combine(Root, name), FileMode.Open, FileAccess.Write, FileShare.None);
            }
            catch (IOException error)
            {
                throw new IOException($"{Path.GetFileName(name)} 正被占用，请等待定时任务或独立进程结束后再试。", error);
            }
        }
    }

    private static void Rename(string from, string to, bool folder)
    {
        // One open file anywhere in runtime can block the entire directory.
        // Allow up to 9 s for a tree and 1.5 s for a file, including on rollback.
        var retries = folder ? 20 : 5;
        for (var attempt = 0; ; attempt++)
        {
            try
            {
                if (folder) Directory.Move(from, to);
                else File.Move(from, to);
                return;
            }
            catch (Exception error) when (attempt < retries && error is IOException or UnauthorizedAccessException &&
                (error.HResult & 0xffff) is 5 or 32 or 33 && Path.Exists(from) && !Path.Exists(to))
            {
                Thread.Sleep(Math.Min(500, 100 * (attempt + 1)));
            }
        }
    }

    internal void Replace(Action restart)
    {
        CheckTarget();
        CopyCustomProfiles();
        // Keep the old executable until restart succeeds. The running helper is
        // already its identical copy at backup-.../MaaSVWB.exe.
        var saved = Path.Combine(Backup, ".original");
        var moves = new Stack<(string From, string To, bool Folder)>();
        void Move(string from, string to, bool folder)
        {
            Rename(from, to, folder);
            moves.Push((from, to, folder));
        }
        try
        {
            // Scheduled jobs can outlive the GUI. Refuse to move a live Runner
            // or Agent, and put the new runtime back only when its data is ready.
            CheckRuntimeIdle();
            Move(Original, saved, false);
            Move(Path.Combine(Root, "runtime"), Path.Combine(Backup, "runtime"), true);
            foreach (var name in Contract.ManagedFolders.Where(name => name != "runtime")
                         .Concat(Contract.ManagedFiles.Where(name => name != Desktop)))
            {
                var path = Path.Combine(Root, name);
                var folder = Contract.ManagedFolders.Contains(name);
                if (Path.Exists(path)) Move(path, Path.Combine(Backup, name), folder);
                var next = Path.Combine(Stage, name);
                if (Path.Exists(next)) Move(next, path, folder);
            }
            Move(Path.Combine(Stage, "runtime"), Path.Combine(Root, "runtime"), true);
            Move(Path.Combine(Stage, Desktop), Original, false);
            restart();
        }
        catch (Exception failure)
        {
            try
            {
                foreach (var (from, to, folder) in moves) Rename(to, from, folder);
            }
            catch (Exception rollback)
            {
                throw new AggregateException($"自动恢复未完成。请保留当前目录和备份目录 {Backup}。", failure, rollback);
            }
            throw;
        }
        try { File.Delete(saved); }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException) { }
    }
}
