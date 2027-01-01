using System.Text.Json.Serialization;

namespace MaaSVWB.Desktop.Models;

public sealed class FrontendSettings
{
    public DesktopPreferences Preferences { get; set; } = new();
    public MaintenanceSettings Maintenance { get; set; } = new();
    public WindowLayout? Layout { get; set; }

    public string ProjectRoot { get; set; } = string.Empty;

    public string PythonPath { get; set; } = string.Empty;

    public string AdbPath { get; set; } = string.Empty;

    public string DeviceSerial { get; set; } = string.Empty;

    public bool WindowsHd { get; set; }
    public bool Steam { get; set; }
    public bool Epic { get; set; }
    internal Services.RunnerPlatform SelectedPlatform => Epic ? Services.RunnerPlatform.Epic
        : Steam ? Services.RunnerPlatform.Steam
        : WindowsHd ? Services.RunnerPlatform.Windows : Services.RunnerPlatform.Android;

    public bool SteamAutoStart { get; set; }
    public bool SteamRestart { get; set; }
    public bool SteamClose { get; set; }
    public bool EpicAutoStart { get; set; }
    public bool EpicRestart { get; set; }
    public bool EpicClose { get; set; }
    public int WindowsStartupIndex { get; set; }
    public string WindowsLoginPlatform { get; set; } = "current";
    public string WindowsEntry { get; set; } = string.Empty;
    public string SevoPath { get; set; } = string.Empty;
    public bool? WindowsStartMuMu { get; set; }
    public string MuMuCli { get; set; } = string.Empty;
    public string MuMuIndex { get; set; } = string.Empty;
    public bool LauncherForeground { get; set; }
    public bool WindowsRestart { get; set; }
    public bool WindowsClose { get; set; }

    // Older builds wrote SaveDraw=false even for untouched defaults. A new key
    // enables drawings once for those profiles and keeps subsequent opt-outs.
    [JsonPropertyName("SaveRecognitionImages")]
    public bool SaveDraw { get; set; } = true;

    public int PuzzleRetries { get; set; }
    public bool SkipFailedPuzzles { get; set; }

    public int DungeonBattleCount { get; set; } = 1;
    // Preserve older clients' selection on save. Both current tabs use the per-client deck instead.
    public string DungeonProfileId { get; set; } = Services.DungeonProfile.DefaultId;

    public string TrackerDeckCode { get; set; } = string.Empty;
    public string EpicTrackerDeckCode { get; set; } = string.Empty;
    public string SteamTrackerDeckCode { get; set; } = string.Empty;
}
