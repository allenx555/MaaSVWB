using System.Runtime.InteropServices;

namespace MaaSVWB.Desktop.Services;

internal enum RuntimeCheck { NotRun, Passed, MissingOcr, Failed, Incomplete, Interrupted, Unavailable }
public enum HdrCheck { Unknown, DisplayOff, AutoOff, Enabled }

// Only fixed descriptions and typed values cross into the shareable file. Never
// format log lines, runner events, exception messages, or history objects here.
internal static class DiagnosticReport
{
    public static string Format(DateTimeOffset collected, string version, RunnerPlatform platform,
        string category, string? state, RuntimeCheck check, DateTimeOffset? checkedAt,
        HdrCheck hdr = HdrCheck.Unknown)
    {
        var build = ReleaseTag.Parse(version) is { } tag
            ? $"v{tag.Number}" + (tag.Suffix.Length > 0 ? Tr("diagnosticReport.preRelease") : "")
            : version == Tr("app.devBuild") ? Tr("app.devBuild") : Tr("status.unknown");
        var stage = category switch
        {
            "probe" => Tr("diagnosticReport.connectionTest"), "launch" => Tr("diagnosticReport.startupCheck"), "daily" => Tr("diagnosticReport.dailyRun"),
            "scheduled" => Tr("diagnosticReport.scheduledRun"), "tracker" => Tr("diagnosticReport.tracking"), "dungeon" => Tr("diagnosticReport.dungeon"),
            "tutorial" => Tr("diagnosticReport.tutorial"), "puzzle" => Tr("diagnosticReport.puzzle"), _ => Tr("status.unknown")
        };
        var (error, summary) = state switch
        {
            null => (Tr("status.unknown"), Tr("diagnosticReport.noRunsRecorded")),
            "succeeded" => (Tr("diagnosticReport.none"), Tr("diagnosticReport.taskFinishedNormally")),
            "failed" => (Tr("diagnosticReport.runFailed"), Tr("diagnosticReport.taskDidNotFinishNormally")),
            "blocked" => (Tr("diagnosticReport.prerequisite"), Tr("diagnosticReport.taskBlockedCheckPrerequisites")),
            "partial" => (Tr("diagnosticReport.partiallyCompleted"), Tr("diagnosticReport.someTasksStillUnverified")),
            "cancelled" => (Tr("activity.cancel"), Tr("diagnosticReport.taskStopped")),
            _ => (Tr("status.unknown"), Tr("diagnosticReport.noConfirmedResult"))
        };
        var result = check switch
        {
            RuntimeCheck.Passed => Tr("diagnosticReport.passedDependenciesResourceLoadingActionRegistration"),
            RuntimeCheck.MissingOcr => Tr("diagnosticReport.failedOcrModelMissingEmptyOther"),
            RuntimeCheck.Failed => Tr("diagnosticReport.failedCouldNotVerifyAllDependencies"),
            RuntimeCheck.Incomplete => Tr("diagnosticReport.unconfirmedNoCompleteResultProject"),
            RuntimeCheck.Interrupted => Tr("diagnosticReport.incompleteTimedOutCancelled"),
            RuntimeCheck.Unavailable => Tr("diagnosticReport.incompleteCouldNotRunSelfCheck"),
            _ => Tr("diagnosticReport.notRunDependencyResourceStatusUnknown")
        };
        var display = platform == RunnerPlatform.Android ? Tr("diagnosticReport.notApplicable") : hdr switch
        {
            HdrCheck.DisplayOff => Tr("diagnosticReport.hdrOffOnGameDisplay"),
            HdrCheck.AutoOff => Tr("diagnosticReport.displayHdrOnAutoHdrOff"),
            HdrCheck.Enabled => Tr("diagnosticReport.displayHdrAutoHdrOnDisable"),
            _ => Tr("diagnosticReport.uncheckedUnconfirmed")
        };
        return Tr("diagnostics.report",
            collected.UtcDateTime,
            build,
            RuntimeInformation.OSArchitecture,
            RuntimeInformation.ProcessArchitecture,
            platform.Title(),
            display,
            checkedAt?.UtcDateTime.ToString("O") ?? Tr("diagnosticReport.none"),
            result,
            (state is null ? Tr("diagnosticReport.noRecord") : stage),
            error,
            summary);
    }
}
