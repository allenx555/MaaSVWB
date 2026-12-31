using Avalonia.Threading;
using MaaSVWB.Desktop.Services;

namespace MaaSVWB.Desktop.ViewModels;

public sealed partial class MainWindowViewModel
{
    private LocalControlServer? _control;
    private string? _operation;
    private string _controlStatus = "";
    public string ControlStatus
    {
        get => _controlStatus;
        private set => SetProperty(ref _controlStatus, value);
    }

    internal void ConfigureControl(Func<bool> closing)
    {
        if (!Preferences.LocalControl)
        {
            CloseControl();
            ControlStatus = "本机控制已关闭";
            return;
        }
        if (_control is not null) return;
        try
        {
            _control = new LocalControlServer(Activity.Lines,
                request => HandleControl(request, closing()),
                async (callback, token) =>
                    await Dispatcher.UIThread.InvokeAsync(callback, DispatcherPriority.Normal, token));
            ControlStatus = $"本机控制已开启 · 进程号 {Environment.ProcessId}";
        }
        catch (Exception error)
        {
            ControlStatus = $"本机控制未能开启，{error.Message}";
            AppendLog(ControlStatus);
        }
    }

    internal void CloseControl()
    {
        _control?.Dispose();
        _control = null;
    }

    // All reads and actions are serialized with local button clicks on the desktop dispatcher.
    internal object HandleControl(ControlRequest request, bool closing)
    {
        var platform = _platform.CliValue();
        var pid = Environment.ProcessId;
        switch (request.Command)
        {
            case "status":
                var queue = Daily.Snapshot();
                return new
                {
                    ok = true, pid, platform, profile = _windowsProfile ? "windows" : "standard",
                    busy = IsBusy, task = IsBusy ? _operation : null, status = StatusText,
                    connection = ConnectionStatus, verified = ConnectionVerified,
                    serial = WindowsHd ? null : DeviceSerial, window = WindowsHd ? SelectedWindow : null,
                    selection = new
                    {
                        daily = queue.Tasks, Daily.AutoStart, queue.CloseGame,
                        exitAssistant = queue.CloseGame && Daily.ExitAssistant,
                        windowsStart = WindowsHd ? Startup.ForDaily()?.Route : null,
                        puzzle = Puzzle.IsBatchModeSelected ? "all_incomplete" : Puzzle.SelectedSolution?.Id,
                        tutorial = Tutorial.IsBatchModeSelected ? "all_incomplete" : Tutorial.SelectedSolution?.Id,
                        dungeonBattleCount = DungeonBattleCount, trackerReady = Tracker.StartCommand.CanExecute(null),
                        liquefy = new { Liquefy.KeepThreeNormal, Liquefy.MaxKinds, Liquefy.MaxCopies,
                            previewAvailable = Liquefy.Preview && Liquefy.Start.CanExecute(null) }
                    }
                };
            case "devices":
                return new
                {
                    ok = true, pid, platform, verified = ConnectionVerified,
                    devices = WindowsHd ? [] : Devices.ToArray(), serial = WindowsHd ? null : DeviceSerial,
                    windows = WindowsHd ? Windows.ToArray() : [], window = WindowsHd ? SelectedWindow : null
                };
            case "history":
                return new
                {
                    ok = true, pid, platform, runs = Daily.History.Select(run => new
                    {
                        run.RunId, run.Started, run.Finished, run.Scheduled, run.State,
                        run.Status, run.Summary, run.Results
                    }).ToArray()
                };
        }
        if (closing) return new { ok = false, error = "助手正在退出或等待退出确认。" };
        if (request.Command == "stop")
        {
            if (!IsBusy) return new { ok = false, error = "当前没有运行中的任务。" };
            StopCommand.Execute(null);
            return new { ok = true, pid, stopping = true, task = _operation };
        }
        if (IsBusy) return new { ok = false, error = "已有任务在运行。", task = _operation };
        var action = request.Command == "start" ? request.Task : request.Command;
        if (action == "liquefy" && Liquefy.Automatic)
            return new { ok = false, error = "本机控制只允许普卡预览，请先在小工具中选中预览模式。" };
        var command = action switch
        {
            "daily" => Daily.Start,
            "puzzle" => Puzzle.RunCommand,
            "tutorial" => Tutorial.RunCommand,
            "dungeon" => DungeonRunCommand,
            "tracker" => Tracker.StartCommand,
            "liquefy" => Liquefy.Start,
            "probe" => TestConnectionCommand,
            "refresh" => RefreshDevicesCommand,
            _ => null
        };
        if (command is null || !command.CanExecute(null))
            return new { ok = false, error = "当前任务不可执行，请核对窗口中的选择。" };
        if (action == "daily" && (!Daily.HasSelection || Daily.InvalidEmulator || !Daily.Snapshot().Valid(WindowsHd)))
            return new { ok = false, error = "请检查日常任务勾选和启动设置。" };

        // The same commands as the buttons enter the busy state before their first asynchronous wait.
        // A rejected launch must not be reported as a running job. Never block the dispatcher waiting for exit.
        _operation = null;
        var run = command.ExecuteAsync(null);
        if (run.IsCompleted)
        {
            run.GetAwaiter().GetResult();
            if (_operation is null)
                return new { ok = false, error = action == "daily" ? Daily.Heading : StatusText };
        }
        else _ = ObserveControlAsync(run);
        return new { ok = true, pid, accepted = true, task = action, busy = IsBusy, status = StatusText };
    }

    private async Task ObserveControlAsync(Task run)
    {
        try { await run; }
        catch (Exception error)
        {
            StatusText = $"本机任务失败，{error.Message}";
            AppendLog(StatusText);
        }
    }
}
