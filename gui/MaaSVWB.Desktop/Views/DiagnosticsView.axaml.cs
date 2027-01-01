using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using MaaSVWB.Desktop.ViewModels;

namespace MaaSVWB.Desktop.Views;

public partial class DiagnosticsView : UserControl
{
    public DiagnosticsView() => InitializeComponent();

    private async void ExportReport(object? sender, RoutedEventArgs e)
    {
        if (DataContext is not MaintenanceViewModel vm || TopLevel.GetTopLevel(this) is not { } window) return;
        await vm.ExportReportAsync(async name =>
        {
            using var file = await window.StorageProvider.SaveFilePickerAsync(new FilePickerSaveOptions
            {
                Title = Tr("diagnosticsView.saveShareableDiagnosticReport"), SuggestedFileName = name,
                DefaultExtension = "txt", FileTypeChoices = [FilePickerFileTypes.TextPlain]
            });
            return file is null ? null : await file.OpenWriteAsync();
        });
    }
}
