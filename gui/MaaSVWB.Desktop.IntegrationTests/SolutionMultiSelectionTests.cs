using System.Diagnostics;
using System.Text.Json;
using Avalonia.Threading;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static Task SolutionMultiSelection()
    {
        using var fixture = new Fixture("normal");
        var catalog = Directory.CreateDirectory(Path.Combine(fixture.Root, "catalog"));
        foreach (var file in new[] { "automation_tasks.json", "puzzle_catalog.json", "tutorial_catalog.json" })
            File.Copy(Path.Combine(_source, "assets", "catalog", file), Path.Combine(catalog.FullName, file));
        // Leave some rows without a script, including one between two playable tutorials.
        string[] puzzles = ["puzzle_001", "spec_basic_1_02", "puzzle_047"];
        string[] tutorials = ["tutorial_basic_battle_basics_play_card", "tutorial_basic_battle_basics_play_spell",
            "tutorial_spec_08_buff_elf"];
        var scripts = Directory.CreateDirectory(Path.Combine(fixture.Root, "resource", "solutions"));
        foreach (var id in puzzles.Concat(tutorials))
            File.Copy(Path.Combine(_source, "assets", "resource", "solutions", id + ".json"),
                Path.Combine(scripts.FullName, id + ".json"));

        var previous = SettingsStore.SettingsPath;
        var context = SynchronizationContext.Current;
        try
        {
            SettingsStore.SettingsPath = Path.Combine(fixture.Root, "profile", "settings.json");
            SettingsStore.Save(new FrontendSettings
            {
                ProjectRoot = fixture.Root, PythonPath = _python, DeviceSerial = "fixture-serial"
            });
            SynchronizationContext.SetSynchronizationContext(new AvaloniaSynchronizationContext());
            using var model = new MainWindowViewModel(launchOnOpen: true);
            Check(model.ProjectRoot == fixture.Root && model.PythonPath == _python, "Expected fixture Runner");
            Check(model.SaveDraw, "Desktop tasks must save recognition images by default");
            JsonElement Selection(string key) => JsonSerializer.SerializeToElement(
                model.HandleControl(new("status"), false), ControlRequest.Json).GetProperty("selection").GetProperty(key);
            void RunSelection(TaskTabViewModel tab, string[] ids, bool scan = false,
                int retries = 0, bool skip = false, string status = "执行完成")
            {
                var run = tab.RunCommand.ExecuteAsync(null);
                Check(model.IsBusy && !tab.ClearSelectionCommand.CanExecute(null)
                    && !tab.SelectGroupCommand.CanExecute(null), "Selection commands active during execution");
                var timer = Stopwatch.StartNew();
                while (!run.IsCompleted)
                {
                    if (timer.ElapsedMilliseconds > 10000) throw new TimeoutException(model.StatusText);
                    Dispatcher.UIThread.RunJobs();
                    Thread.Sleep(10);
                }
                run.GetAwaiter().GetResult();
                using var args = fixture.Arguments();
                var parsed = args.RootElement;
                var single = tab.IsCatalogSolutionSelectorVisible;
                Check(model.StatusText == status && parsed.GetProperty("task").GetString() == tab.Category
                    && parsed.GetProperty("save_draw").GetBoolean() == model.SaveDraw
                    && parsed.GetProperty("batch").GetString() == (single ? null : string.Join(",", ids))
                    && parsed.GetProperty("puzzle_list_order").GetBoolean() == scan
                    && parsed.GetProperty("puzzle_retries").GetInt32() == retries
                    && parsed.GetProperty("skip_failed_puzzles").GetBoolean() == skip
                    && parsed.GetProperty("solution").GetString() == (single ? ids.Single() : null),
                    $"{model.StatusText} · {parsed}");
            }

            var puzzle = model.Puzzle;
            var tutorial = model.Tutorial;
            Check(puzzle.IsPuzzle && !tutorial.IsPuzzle && !puzzle.ShowSkipFailedPuzzles &&
                !puzzle.SkipFailedPuzzles && puzzle.PuzzleRetries == 0, "Unexpected puzzle failure defaults");
            foreach (var tab in new[] { puzzle, tutorial })
            {
                Check(Selection(tab.Category).GetString() == tab.SelectedSolution!.Id, "Single ID missing");
                tab.SelectedRunMode = tab.RunModes.Single(mode => mode.Id == "multiple");
                Check(!tab.RunCommand.CanExecute(null) && Selection(tab.Category).GetArrayLength() == 0,
                    "Multi-select inherited the default single solution");
            }
            puzzle.SelectedSolutionGroup = puzzle.Solutions.Single(s => s.Id == puzzles[2]).GroupName;
            puzzle.SelectGroupCommand.Execute(null);
            puzzle.SelectedSolutionGroup = puzzle.SolutionGroups.First();
            puzzle.VisibleChoices.First().IsChecked = true;
            Check(puzzle.ShowSkipFailedPuzzles && !tutorial.ShowSkipFailedPuzzles, "Wrong failure switch visibility");
            puzzle.SkipFailedPuzzles = true;
            puzzle.PuzzleRetries = 3;
            model.TutorialSelected = true;
            tutorial.SelectGroupCommand.Execute(null);
            Check(tutorial.CheckedChoices.Length == 2 && !tutorial.SelectGroupCommand.CanExecute(null),
                "Group selection included unavailable scripts or other groups");
            tutorial.SelectedSolutionGroup = tutorial.Solutions.Single(s => s.Id == tutorials[2]).GroupName;
            tutorial.VisibleChoices.Single(c => c.Solution.Id == tutorials[2]).IsChecked = true;
            tutorial.CheckedChoices[1].IsChecked = false;
            Check(Selection("tutorial").Deserialize<string[]>()!.SequenceEqual([tutorials[0], tutorials[2]]),
                "Local control lost a group or included an unchecked tutorial");
            RunSelection(tutorial, [tutorials[0], tutorials[2]]);
            File.WriteAllText(Path.Combine(fixture.Root, "mode.txt"), "batch-failure");
            const string failure = "执行失败 · 未执行 2 · ADB 连接中断";
            RunSelection(tutorial, [tutorials[0], tutorials[2]], status: failure);
            Dispatcher.UIThread.RunJobs();
            Check(model.LogText.Contains(failure) && model.Activity.LastRequest == ("tutorial", "failed"),
                "Lost batch connection error in the task log");
            File.WriteAllText(Path.Combine(fixture.Root, "mode.txt"), "batch-mismatch");
            RunSelection(tutorial, [tutorials[0], tutorials[2]], status: "执行失败（退出码 3）");
            File.WriteAllText(Path.Combine(fixture.Root, "mode.txt"), "normal");
            tutorial.ClearSelectionCommand.Execute(null);
            Check(!tutorial.RunCommand.CanExecute(null) && !tutorial.ClearSelectionCommand.CanExecute(null),
                "Clearing the selection left the task runnable");
            model.TutorialSelected = false;
            model.SaveDraw = false;
            RunSelection(puzzle, [puzzles[0], puzzles[2]], retries: 3, skip: true);
            using (var restored = new MainWindowViewModel(launchOnOpen: true))
                Check(!restored.SaveDraw && restored.Puzzle is { PuzzleRetries: 3, SkipFailedPuzzles: true },
                    "Drawing, puzzle retry or skip preferences were not restored");
            puzzle.SelectedRunMode = puzzle.RunModes.Single(mode => mode.Id == "all_incomplete");
            Check(Selection("puzzle").GetString() == "all_incomplete" && puzzle.ShowSkipFailedPuzzles,
                "Automatic mode leaked a manual selection or lost the skip option");
            puzzle.PuzzleRetries = 0;
            File.WriteAllText(Path.Combine(fixture.Root, "mode.txt"), "puzzle-partial");
            RunSelection(puzzle, puzzles, scan: true, skip: true, status: "执行结束，已跳过 1 个失败关卡");
            Check(model.Activity.LastRequest == ("puzzle", "partial"), "Failed puzzle reported as a clear");
            File.WriteAllText(Path.Combine(fixture.Root, "mode.txt"), "normal");
            puzzle.SelectedRunMode = puzzle.RunModes.Single(mode => mode.Id == "specific");
            Check(!puzzle.ShowSkipFailedPuzzles, "A single puzzle cannot skip ahead");
            puzzle.PuzzleRetries = 1;
            RunSelection(puzzle, [puzzle.SelectedSolution!.Id], retries: 1);
        }
        finally
        {
            SynchronizationContext.SetSynchronizationContext(context);
            SettingsStore.SettingsPath = previous;
        }
        return Task.CompletedTask;
    }
}
