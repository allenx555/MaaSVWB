using System.Text.Json.Serialization;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.Models;

public sealed class Languages
{
    public const string Default = "zh-Hans";
    internal static readonly string[] SupportedUi = [.. I18n.Packs.Ui.Keys];
    private static readonly string[] Choices = [.. SupportedUi, "system"];

    public string UiLocale { get; set; } = Default;
    public Dictionary<string, string> GameLocales { get; set => field = value ?? new(); } = new();

    [JsonIgnore]
    public string[] UiNames => [.. SupportedUi.Select(tag => I18n.Packs.Ui[tag].GetValueOrDefault("locale.name", tag)),
        Tr("settings.system")];

    [JsonIgnore]
    public int UiIndex
    {
        get => Math.Max(0, Array.IndexOf(Choices, UiLocale));
        set { if ((uint)value < Choices.Length) UiLocale = Choices[value]; }
    }

    public string Game(RunnerPlatform platform) =>
        GameLocales.GetValueOrDefault(platform.CliValue(), Default) ?? Default;

    internal static void RequireSupported(string locale)
    {
        if (!I18n.Packs.Games.ContainsKey(locale))
            throw new ArgumentException(Tr("settings.unsupportedLanguage"));
    }
}
