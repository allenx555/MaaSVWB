using Avalonia.Controls;
using Avalonia.Controls.Primitives;

namespace MaaSVWB.Desktop.Views;

public sealed class ClientPicker : TabStrip
{
    // AlwaysSelected would write Android back before the saved client binding takes effect.
    public ClientPicker() => SelectionMode = SelectionMode.Single;

    protected override Type StyleKeyOverride => typeof(TabStrip);
}
