using System.Text.Json;

namespace MaaSVWB.Desktop.Models;

public sealed record LiquefyOptions(bool KeepThreeNormal, bool Automatic, int MaxKinds, int MaxCopies, int MaxBatches)
{
    public bool Valid => MaxKinds is >= 1 and <= 40 && MaxCopies is >= 1 and <= 999
        && MaxBatches is >= 1 and <= 99 && (Automatic || MaxBatches == 1);
}

public sealed record LiquefyEvent(string State, string Message, int Page = 0, int Pages = 0, int Kinds = 0,
    int Copies = 0, int Gain = 0, int Batches = 0, int TotalCopies = 0, int TotalGain = 0, int Unknown = 0)
{
    internal static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
}
