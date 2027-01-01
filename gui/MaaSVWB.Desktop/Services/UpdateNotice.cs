using System.Diagnostics;
using System.Text.Json;

namespace MaaSVWB.Desktop.Services;

// Only the freshly installed child gets these release notes. Consume them before
// starting any other process, without leaving a flag in shared user preferences.
internal sealed record UpdateNotice(string Previous, string Tag, string Notes)
{
    internal const string Variable = "MAASVWB_UPDATE_NOTICE";
    private static readonly Version LastDrawingsOffByDefault = new(0, 27, 0);
    private const string DrawingNotice = "「保存识别调试图」现已默认开启。即使在旧版中关闭过此项，本次更新也会重新开启。" +
        "图片保存在本机，可能包含账号信息并占用较多磁盘空间。如不需要，请在「设置 → 调试」中关闭此项并点击「保存设置」。";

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
            // The previous desktop supplies only the destination release notes.
            // Include the change even when the user skips the release that introduced it.
            if (previous.Number <= LastDrawingsOffByDefault && installed.Number > LastDrawingsOffByDefault &&
                !notice.Notes.Contains(DrawingNotice, StringComparison.Ordinal))
                return notice with { Notes = DrawingNotice + "\n\n" + notice.Notes };
            return notice;
        }
        catch (JsonException) { return null; }
    }
}
