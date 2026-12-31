using System.Diagnostics;
using System.Text.Json;

namespace MaaSVWB.Desktop.Services;

// Only the freshly installed child gets these release notes. Consume them before
// starting any other process, without leaving a flag in shared user preferences.
internal sealed record UpdateNotice(string Previous, string Tag, string Notes)
{
    internal const string Variable = "MAASVWB_UPDATE_NOTICE";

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
            return notice;
        }
        catch (JsonException) { return null; }
    }
}
