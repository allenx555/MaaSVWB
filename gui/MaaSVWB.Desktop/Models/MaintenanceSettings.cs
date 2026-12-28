namespace MaaSVWB.Desktop.Models;

public sealed class MaintenanceSettings
{
    public bool CheckOnStartup { get; set; } = true;
    public bool IncludePrereleases { get; set; }
    public int LogLimit { get; set; } = 2000;
    public bool AutoClean { get; set; }
    public int RetentionDays { get; set; } = 7;
}
