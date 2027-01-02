using System.Diagnostics;
using System.Text.Json;

namespace MaaSVWB.Desktop.Services;

// Only the freshly installed child gets these release notes. Consume them before
// starting any other process, without leaving a flag in shared user preferences.
internal sealed record UpdateNotice(string Previous, string Tag, string Notes)
{
    internal const string Variable = "MAASVWB_UPDATE_NOTICE";
    private static readonly Version LastDrawingsOffByDefault = new(0, 27, 0);
    private const string DrawingNoticeKey = "updates.debugImages";

    internal void Attach(ProcessStartInfo start) => start.Environment[Variable] = JsonSerializer.Serialize(this);

    internal static UpdateNotice? Take(string[] args, string directory)
    {
        var value = Environment.GetEnvironmentVariable(Variable);
        if (value is null) return null;
        Environment.SetEnvironmentVariable(Variable, null);
        if (args is not (["--no-admin"] or ["--windows"])) return null;
        try
        {
            var notice = JsonSerializer.Deserialize<UpdateNotice>(value);
            if (notice?.Notes is not { Length: > 0 and <= 4096 } ||
                ReleaseTag.Parse(notice.Previous) is not { } previous ||
                ReleaseTag.Parse(notice.Tag) is not { } installed || installed.CompareTo(previous) <= 0 ||
                notice.Tag != ReleaseCatalog.CurrentVersion(directory)) return null;
            // Older updaters pass only a short preview. Read the full range from
            // the installed package after validating this one-time restart.
            var notes = notice.InstalledNotes(directory, previous, installed);
            if (previous.Number <= LastDrawingsOffByDefault && installed.Number > LastDrawingsOffByDefault)
                notes = PinDrawingNotice(notes);
            return notice with { Notes = notes };
        }
        catch (JsonException) { return null; }
    }

    private static string PinDrawingNotice(string notes)
    {
        // A skipped release may already contain the privacy warning as a list item.
        var warning = Tr(DrawingNoticeKey);
        var rest = string.Join('\n', notes.Split('\n').Where(line =>
            !I18n.Matches(DrawingNoticeKey, line.StartsWith("• ", StringComparison.Ordinal) ? line[2..] : line))).Trim();
        if (rest.Length == 0) return warning;
        return rest.Contains(warning, StringComparison.Ordinal) ? rest : $"{warning}\n\n{rest}";
    }

    private string InstalledNotes(string directory, ReleaseTag previous, ReleaseTag installed)
    {
        try
        {
            var file = new FileInfo(Path.Combine(directory, "catalog", "release_history.json"));
            if (!file.Exists || file.Attributes.HasFlag(FileAttributes.ReparsePoint) ||
                !DiagnosticPaths.SafeDirectory(file.Directory)) return Notes;
            using var stream = file.OpenRead();
            if (stream.Length > 4 * 1024 * 1024) return Notes;
            var history = JsonSerializer.Deserialize<Dictionary<string, string?>>(stream);
            if (history is null || !history.TryGetValue(Tag, out var target) || string.IsNullOrWhiteSpace(target))
                return Notes;

            var sections = new SortedDictionary<ReleaseTag, string> { [installed] = Section(Tag, target) };
            foreach (var (tag, body) in history)
            {
                if (ReleaseTag.Parse(tag) is not { } version || version.CompareTo(previous) <= 0 ||
                    version.CompareTo(installed) >= 0 || (installed.Suffix == "" && version.Suffix != "")) continue;
                sections[version] = Section(tag, body);
            }
            return string.Join("\n\n", sections.Values.Reverse());
        }
        catch (Exception e) when (e is IOException or UnauthorizedAccessException or JsonException)
        {
            return Notes;
        }
    }

    private static string Section(string tag, string? body)
    {
        var text = ReleaseCatalog.DisplayNotes(body?.Trim(), truncate: false);
        // New release headings start with vX.Y.Z, older git-cliff headings with X.Y.Z.
        var first = text.Split([' ', '\n'], 2)[0];
        return first == tag ? text : first == tag[1..] ? "v" + text : $"{tag}\n{text}";
    }
}
