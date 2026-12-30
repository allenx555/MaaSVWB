using Avalonia.Controls;

namespace MaaSVWB.Desktop.Views;

public partial class TaskLogView : UserControl
{
    public TaskLogView()
    {
        InitializeComponent();
        LogBox.PropertyChanged += (_, args) =>
        {
            if (args.Property == TextBlock.InlinesProperty && LogBox.Inlines is not { Count: > 0 })
                LogBox.ClearSelection();
        };
    }

    private void FollowLog(object? sender, ScrollChangedEventArgs args)
    {
        if (sender is ScrollViewer scroll && args.ExtentDelta.Y > 0)
            scroll.ScrollToEnd();
    }
}
