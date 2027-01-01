using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class TrackerView : UserControl
{
    private TrackerOverlayWindow? _overlay;

    public TrackerView()
    {
        InitializeComponent();
        DataContextChanged += (_, _) =>
        {
            if (_overlay is { } overlay && overlay.DataContext != DataContext) overlay.Close();
        };
    }

    private async void OnSubmitDeck(object? sender, RoutedEventArgs args)
    {
        if (DataContext is not TrackerViewModel { CanEdit: true, SelectedDeck: { } selected } tracker ||
            TopLevel.GetTopLevel(this) is not Window owner) return;
        var draft = tracker.Hub.Draft();
        draft.Input = selected.Code;
        draft.Name = selected.Name;
        await new DeckSubmissionWindow { DataContext = draft }.ShowDialog(owner);
    }

    private async void ChooseArtDirectory(object? sender, RoutedEventArgs args)
    {
        if (TopLevel.GetTopLevel(this) is not { } owner || DataContext is not TrackerViewModel model)
            return;
        var selection = await owner.StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions
        {
            Title = Tr("trackerView.selectLocalCardArtFolder"),
            AllowMultiple = false,
        });
        if (selection.FirstOrDefault()?.TryGetLocalPath() is { } path)
            model.ArtDirectory = path;
    }

    private void ToggleOverlay(object? sender, RoutedEventArgs args)
    {
        if (TopLevel.GetTopLevel(this) is Window owner && DataContext is TrackerViewModel model)
            ToggleOverlay(owner, model);
    }

    internal void ToggleOverlay(Window owner, TrackerViewModel model)
    {
        if (_overlay is not null)
        {
            _overlay.Close();
            return;
        }
        // Show independently: minimizing the main window must leave the tracker visible.
        // Tie shutdown to the main window, not to the tab's visual lifetime.
        var overlay = new TrackerOverlayWindow { DataContext = model };
        _overlay = overlay;
        OverlayToggle.Content = Tr("trackerOverlayWindow.closeOverlay");
        OverlayError.IsVisible = false;
        void CloseWithOwner(object? s, EventArgs e) => overlay.Close();
        owner.Closed += CloseWithOwner;
        overlay.Closed += (_, _) =>
        {
            owner.Closed -= CloseWithOwner;
            _overlay = null;
            OverlayToggle.Content = Tr("tracker.showOverlay");
        };
        overlay.InputModeFailed += message =>
        {
            OverlayError.Text = message;
            OverlayError.IsVisible = true;
        };
        if ((owner.Screens.ScreenFromWindow(owner) ?? owner.Screens.Primary) is { } screen)
        {
            var area = screen.WorkingArea;
            // Fit the initial deck at one 28-DIP row per distinct card. Do not
            // resize as cards change, so a manually adjusted window stays put.
            var desired = model.Entries.Count == 0 ? overlay.Height : 108 + model.Entries.Count * 28;
            overlay.Height = Math.Clamp(desired, overlay.MinHeight,
                Math.Max(overlay.MinHeight, area.Height / screen.Scaling - 56));
            overlay.Position = new(area.Right - (int)((overlay.Width + 18) * screen.Scaling),
                area.Y + (int)(28 * screen.Scaling));
        }
        overlay.Show();
    }
}
