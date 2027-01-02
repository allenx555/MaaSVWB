using System.Text.Json.Serialization;

namespace MaaSVWB.Desktop.Models;

public sealed class MaintenanceSettings
{
    internal const int DefaultRetentionDays = 3;
    internal bool LoadFailed { get; init; }

    // Older builds saved the previous defaults even when the user never edited them.
    // Mark the new format so explicitly choosing off/7 again survives a restart.
    [JsonConstructor]
    public MaintenanceSettings(bool autoClean = true, int retentionDays = DefaultRetentionDays, int cleanupVersion = 0)
    {
        var oldDefaults = cleanupVersion == 0 && !autoClean && retentionDays == 7;
        AutoClean = oldDefaults || autoClean;
        RetentionDays = oldDefaults ? DefaultRetentionDays : retentionDays;
        CleanupVersion = Math.Max(1, cleanupVersion);
    }

    public bool CheckOnStartup { get; set; } = true;
    public bool IncludePrereleases { get; set; }
    public int LogLimit { get; set; } = 2000;
    public bool AutoClean { get; set; }
    public int RetentionDays { get; set; }
    public int CleanupVersion { get; }
}
