using Avalonia;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Styling;
using Avalonia.Themes.Fluent;

namespace MaaSVWB.Desktop.Services;

public static class AppearanceService
{
    public static void Apply(string theme, string accent)
    {
        if (Application.Current is { } app) Apply(app, theme, accent);
    }

    public static void Apply(Application app, string theme, string accent)
    {
        var colors = app.Resources.MergedDictionaries.OfType<AccentResources>().Single();
        var fill = colors.SetAccent(accent);
        foreach (var palette in app.Styles.OfType<FluentTheme>().Single().Palettes.Values)
            palette.Accent = fill;
        app.RequestedThemeVariant = theme switch
        {
            "system" => ThemeVariant.Default,
            "dark" => ThemeVariant.Dark,
            _ => ThemeVariant.Light
        };
    }
}

// Keep both variants ready so Windows theme changes also update existing controls.
public sealed class AccentResources : ResourceDictionary
{
    private sealed record Palette(string Fill, string Hover, string Pressed, string Light, string Tint,
        string DarkText, string Dark, string DarkTint);

    private readonly ResourceDictionary _light = new(), _dark = new();

    public AccentResources()
    {
        ThemeDictionaries[ThemeVariant.Light] = _light;
        ThemeDictionaries[ThemeVariant.Dark] = _dark;
        SetAccent("blue");
    }

    internal Color SetAccent(string accent)
    {
        Palette colors = accent switch
        {
            "green" => new("#13734E", "#0D5A3C", "#094530", "#E4F6EE", "#CDF0DF",
                "#82EAC1", "#153C32", "#1B4C3F"),
            "purple" => new("#7046B7", "#583395", "#452477", "#F2EEFF", "#E7DEFF",
                "#D4B9FF", "#35294F", "#443463"),
            "orange" => new("#AB4D0D", "#893A05", "#702D00", "#FFF1E4", "#FFE2C7",
                "#FFC490", "#482D1C", "#5A3921"),
            _ => new("#2464BC", "#184F9A", "#123E7F", "#EAF3FF", "#D9EAFF",
                "#A3CFFF", "#1D3653", "#254568")
        };

        // Mutate shared brushes instead of invalidating every dynamic resource once per key.
        static Color Set(ResourceDictionary resources, string key, string hex)
        {
            var color = Color.Parse(hex);
            if (resources.TryGetValue(key, out var old) && old is SolidColorBrush brush) brush.Color = color;
            else resources[key] = new SolidColorBrush(color);
            return color;
        }
        var fill = Set(this, "SvAccentBrush", colors.Fill);
        Set(this, "SvAccentHoverBrush", colors.Hover);
        Set(this, "SvAccentPressedBrush", colors.Pressed);
        Set(_light, "SvAccentStrongBrush", colors.Hover);
        Set(_light, "SvAccentLightBrush", colors.Light);
        Set(_light, "SvAccentTintBrush", colors.Tint);
        Set(_dark, "SvAccentStrongBrush", colors.DarkText);
        Set(_dark, "SvAccentLightBrush", colors.Dark);
        Set(_dark, "SvAccentTintBrush", colors.DarkTint);
        return fill;
    }
}
