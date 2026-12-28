using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Styling;
using Avalonia.Themes.Fluent;
using MaaSVWB.Desktop;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;

internal static partial class Program
{
    private static Task Appearance()
    {
        // Load the compiled application styles without creating a desktop lifetime or any windows.
        var app = new App();
        app.Initialize();
        var preferences = new DesktopPreferences();
        var palettes = app.Styles.OfType<FluentTheme>().Single().Palettes;
        var fills = new HashSet<Color>();
        var liveBrush = (SolidColorBrush)app.FindResource(ThemeVariant.Light, "SvAccentBrush")!;
        Check(liveBrush.Color == Color.Parse("#2464BC"), "The original blue accent changed");

        for (var i = 0; i < 4; i++)
        {
            preferences.Accent = i;
            foreach (var (theme, variant) in new[] { ("light", ThemeVariant.Light), ("dark", ThemeVariant.Dark) })
            {
                AppearanceService.Apply(app, theme, preferences.AccentName);
                Check(app.RequestedThemeVariant == variant, $"Theme {theme} was not applied");
                Color Read(string name) => ((SolidColorBrush)app.FindResource(variant, $"Sv{name}Brush")!).Color;
                var fill = Read("Accent");
                Check(liveBrush.Color == fill && palettes[variant].Accent == fill,
                    "Native controls and existing custom controls must share the accent");
                fills.Add(fill);
                foreach (var (text, background) in new[]
                {
                    ("Text", "Window"), ("Text", "Surface"), ("Muted", "Surface"), ("Muted", "AccentLight"),
                    ("Warning", "WarningBackground"), ("Error", "AccentLight"), ("Success", "Surface"),
                    ("AccentStrong", "Surface"), ("AccentStrong", "AccentLight"), ("AccentStrong", "AccentTint"),
                    ("OnAccent", "Accent"), ("OnAccent", "AccentHover"), ("OnAccent", "AccentPressed")
                })
                {
                    var a = Luminance(Read(text));
                    var b = Luminance(Read(background));
                    Check((Math.Max(a, b) + .05) / (Math.Min(a, b) + .05) >= 4.5,
                        $"Insufficient {theme} {preferences.AccentName} contrast for {text} on {background}");
                }
            }
        }
        Check(fills.Count == 4, "Missing or duplicate accent option");
        AppearanceService.Apply(app, "system", "blue");
        Check(app.RequestedThemeVariant == ThemeVariant.Default && liveBrush.Color == Color.Parse("#2464BC"),
            "Returning to Windows theme or blue accent failed");
        return Task.CompletedTask;
    }

    private static double Luminance(Color color)
    {
        static double Linear(double c) => c <= .04045 ? c / 12.92 : Math.Pow((c + .055) / 1.055, 2.4);
        return .2126 * Linear(color.R / 255d) + .7152 * Linear(color.G / 255d) + .0722 * Linear(color.B / 255d);
    }
}
