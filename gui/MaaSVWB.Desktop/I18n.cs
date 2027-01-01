global using static MaaSVWB.Desktop.I18n;

using System.Globalization;
using Avalonia.Markup.Xaml;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop;

// Resolve once at startup. Avoid changing the process culture used by protocol and file formats.
public static class I18n
{
    internal static readonly LanguagePacks Packs = new(LanguagePacks.FindRoot());
    private static Dictionary<string, Dictionary<string, string>> Resources => Packs.Ui;
    private static Dictionary<string, string> Chinese => Resources[Languages.Default];
    public static string Locale { get; private set; } = Languages.Default;

    internal static void Configure(string? preference, CultureInfo? system = null)
    {
        if (preference == "system")
        {
            var culture = system ?? CultureInfo.CurrentUICulture;
            while (!string.IsNullOrEmpty(culture.Name))
            {
                if (Resources.ContainsKey(culture.Name))
                {
                    Locale = culture.Name;
                    return;
                }
                culture = culture.Parent;
            }
        }
        Locale = preference is not null && Resources.ContainsKey(preference) ? preference : Languages.Default;
    }

    public static string Text(string key, string fallback) =>
        Resources[Locale].TryGetValue(key, out var value) && !string.IsNullOrWhiteSpace(value)
            ? value : Chinese.GetValueOrDefault(key, fallback);

    internal static bool Matches(string key, string value) =>
        Resources.Values.Any(strings => strings.TryGetValue(key, out var text) && text == value);

    // Keep labels supplied by user-defined catalogs and profiles.
    public static string Catalog(string key, string source) =>
        source == "$" + key || Chinese.GetValueOrDefault(key) == source ? Text(key, source) : source;

    // Keep original Runner text for old or newer protocol variants and invalid arguments.
    internal static string RenderMessage(string original, string? key, string[]? args)
    {
        if (string.IsNullOrEmpty(key) || !Chinese.ContainsKey(key)) return original;
        try { return string.Format(CultureInfo.CurrentCulture, Text(key, original), args ?? []); }
        catch (FormatException) { return original; }
    }

    public static string Tr(string key, params object?[] args)
    {
        var template = Text(key, key);
        if (args.Length == 0) return template;
        try { return string.Format(CultureInfo.CurrentCulture, template, args); }
        catch (FormatException) { return string.Format(CultureInfo.CurrentCulture, Chinese.GetValueOrDefault(key, key), args); }
    }
}

public sealed class TrExtension(string key) : MarkupExtension
{
    public override object ProvideValue(IServiceProvider serviceProvider) => Tr(key);
}
