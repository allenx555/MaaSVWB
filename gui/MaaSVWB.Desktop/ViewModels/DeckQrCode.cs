using MaaSVWB.Desktop.Services;
using Net.Codecrete.QrCodeGenerator;

namespace MaaSVWB.Desktop.ViewModels;

internal sealed class DeckQrCode
{
    public DeckQrCode(string name, string code, string reference = "")
    {
        if (!DeckCatalog.IsLongCode(code)) throw new ArgumentException("需要完整的 40 张牌组长码。", nameof(code));
        Name = name;
        Details = $"{DeckCatalog.Format(code)} · {DeckCatalog.Leader(code)} · 40 张" +
            (reference.Length == 0 ? "" : $" · {reference}");
        var safeName = string.Join("_", name.Split(Path.GetInvalidFileNameChars()));
        FileName = $"MaaSVWB-{safeName}" + (reference.Length == 0 ? "" : $"-{reference}") + ".png";

        // The official QR contains the deck detail URL, including the original printing IDs and order.
        var qr = QrCode.EncodeTextAdvanced(DeckCatalog.PortalUrl(code), QrCode.Ecc.Low, eci: ECI.UTF8);
        Png = qr.ToPngBitmap(border: 4, scale: 8);
    }

    public string Name { get; }
    public string Details { get; }
    public string FileName { get; }
    public byte[] Png { get; }
}
