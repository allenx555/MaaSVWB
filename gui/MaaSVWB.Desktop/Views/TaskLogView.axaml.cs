using Avalonia.Controls;

namespace MaaSVWB.Desktop.Views;

public partial class TaskLogView : UserControl
{
    public TaskLogView() => InitializeComponent();

    private void LogBox_OnTextChanged(object? sender, TextChangedEventArgs args)
    {
        if (sender is TextBox textBox)
            textBox.CaretIndex = textBox.Text?.Length ?? 0;
    }
}
