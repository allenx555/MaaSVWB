using System.Text.Json;
using System.Text.Json.Serialization;
using System.Windows.Input;

namespace MaaSVWB.Desktop.Models;

public record TrackerEntry(string Name, [property: JsonPropertyName("remaining")] int Count);
public sealed record TrackerEvent(int Turn, string Kind, string CardId, string Name, string Source, int Count);
public sealed record TrackerEdit(string SessionId, string Kind, string CardId = "", string Code = "");

public sealed record TrackerSnapshot(IReadOnlyList<TrackerEntry> Entries, int Total,
    string SessionId = "", long Sequence = 0, string State = "", string Reason = "")
{
    public static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
    public Dictionary<string, int[]> Ranges { get; init; } = [];
    public Dictionary<string, int> OpeningHand { get; init; } = [];
    public TrackerEvent[] History { get; init; } = [];
    public int PendingLoss { get; init; }
    public int PendingGain { get; init; }
    public int Turn { get; init; } = 1;
    public string OpponentHint { get; init; } = "";
    public bool CanUndo { get; init; }
    public bool CanSwitch { get; init; }
    public string SelectedCode { get; init; } = "";

    public static TrackerSnapshot? Parse(JsonElement element)
    {
        var state = element.Deserialize<TrackerSnapshot>(Json);
        if (state is not { Ranges: not null, History: not null, Entries: not null, OpeningHand: not null,
                Total: >= 0, Turn: > 0, SessionId: not null, OpponentHint: not null, SelectedCode: not null }
            || state.Ranges.Values.Any(r => r is not [>= 0, >= 0] || r[0] > r[1])
            || state.History.Any(e => e is not { Turn: > 0, Name: not null, Count: > 0, Kind: not null })
            || state.Entries.Any(e => e is not { Name: not null })) return null;
        return state;
    }
}

public sealed record SavedDeck(string Name, string Code);
public sealed record CardOption(string CardId, string Label);
public sealed record TrackerRecord(string Label, string SessionId, TrackerEvent[] History);
public interface ICardArtwork
{
    string ImageId { get; }
    string ArtDirectory { get; }
    bool ShowArt { get; }
    byte[]? PackedArt { get; }
    string ArtRevision { get; }
}

public sealed record TrackerRow(string CardId, string Name, int? Cost, string ImageId, int Min, int Max,
    string ArtDirectory, bool ShowArt, ICommand PlusCommand, ICommand MinusCommand,
    byte[]? PackedArt = null, string ArtRevision = "") : ICardArtwork
{
    public bool IsEmpty => Max == 0;
    public double RowOpacity => IsEmpty ? .42 : 1;
    public string CostText => Cost?.ToString() ?? "–";
    public string Quantity => Min == Max ? Max.ToString() : $"{Min}–{Max}";
}
