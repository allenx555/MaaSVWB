using System.Text.Json;
using MaaSVWB.Desktop.Models;

namespace MaaSVWB.Desktop.Services;

public sealed record TrackerPreferences(string ArtDirectory, bool ShowArt, int SortIndex, double Opacity,
    bool CheckCardUpdates = false, bool AutoDownloadCards = false);

public sealed class TrackerStore(string directory)
{
    public static TrackerStore ForProfile(RunnerPlatform profile) => new(Path.Combine(
        Path.GetDirectoryName(SettingsStore.SettingsPath)!,
        profile == RunnerPlatform.Android ? "tracker" : $"tracker.{profile.CliValue()}"));

    public T? Read<T>(string name)
    {
        var path = Path.Combine(directory, name + ".json");
        return File.Exists(path) ? JsonSerializer.Deserialize<T>(File.ReadAllBytes(path)) : default;
    }

    public void Save<T>(string name, T data)
    {
        Directory.CreateDirectory(directory);
        var path = Path.Combine(directory, name + ".json");
        var temp = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            File.WriteAllBytes(temp, JsonSerializer.SerializeToUtf8Bytes(data));
            File.Move(temp, path, overwrite: true);
        }
        finally { File.Delete(temp); }
    }
}

public static class TrackerHistory
{
    public static string[] Group(TrackerEvent[] events, string kind) =>
        events.Where(e => e.Kind == kind)
            .GroupBy(e => (e.CardId, e.Name, Estimated: e.Source == "estimated"))
            .Select(g => $"{(g.Key.Estimated ? "估计 · " : "")}{g.Key.Name} ×{g.Sum(e => e.Count)}").ToArray();

    public static string Describe(TrackerEvent e)
    {
        var verb = e.Kind switch
        {
            "played" => "我方打出", "opponent" => "对手打出", "overdraw" => "爆牌", "generated" => "生成",
            "returned" => "洗回", "left_hand" => "离手", "draw" => "抽到", "uncertain" => "待确认",
            "minus" => "余量 −1", "plus" => "余量 +1", "next_turn" => "回合开始", _ => e.Kind,
        };
        var source = e.Source switch { "estimated" => "估计", "manual" => "手记", _ => "确认" };
        var name = e.Kind == "next_turn" ? "" : e.Name;
        var count = e.Count <= 1 || e.Kind == "next_turn" ? "" : $" ×{e.Count}";
        return $"T{e.Turn}  {source} · {verb}  {name}{count}".TrimEnd();
    }
}
