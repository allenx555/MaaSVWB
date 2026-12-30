using System.ComponentModel;
using System.Text.Json.Serialization;

namespace MaaSVWB.Desktop.Models;

public sealed record WindowLayout(int X, int Y, double Width, double Height, bool Maximized);

public sealed class DesktopPreferences : INotifyPropertyChanged
{
    public bool ElevateOnHdStartup { get; set; } = true;
    public bool RunDailyOnLaunch { get; set; }
    public bool MinimizeToTray { get; set; }
    public bool ConfirmExit { get; set; } = true;
    public bool SingleInstance { get; set; } = true;
    public bool LocalControl { get; set; } = true;
    public bool RememberWindow { get; set; } = true;
    public bool GlobalHotkeys { get; set; }
    public string StartKey { get; set; } = "F10";
    public string StopKey { get; set; } = "F11";
    public string OverlayKey { get; set; } = "Ctrl+Shift+O";
    public string ThroughKey { get; set; } = "Ctrl+Shift+P";
    public int ManualNotification { get; set; }

    private bool _showOptionPreview = true;
    private int _theme, _accent;
    public bool ShowOptionPreview
    {
        get => _showOptionPreview;
        set { _showOptionPreview = value; Changed(nameof(ShowOptionPreview)); }
    }

    public int Theme
    {
        get => _theme;
        set { if (value is >= 0 and <= 2) { _theme = value; Changed(nameof(Theme)); } }
    }
    public int Accent
    {
        get => _accent;
        set { if (value is >= 0 and <= 3) { _accent = value; Changed(nameof(Accent)); } }
    }

    [JsonIgnore] public string ThemeName => Theme switch { 1 => "light", 2 => "dark", _ => "system" };
    [JsonIgnore] public string AccentName => Accent switch { 1 => "green", 2 => "purple", 3 => "orange", _ => "blue" };
    public bool ShouldNotify(bool success) => ManualNotification == 2 || ManualNotification == 1 && !success;
    public event PropertyChangedEventHandler? PropertyChanged;
    private void Changed(string name) => PropertyChanged?.Invoke(this, new(name));
}
