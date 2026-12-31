using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;
using static MaaSVWB.Desktop.Services.AutomationRequest;

internal static partial class Program
{
    private static async Task LiquefySelection()
    {
        LiquefyOptions? submitted = null;
        var available = true;
        var model = new LiquefyViewModel(request => { submitted = request; return Task.CompletedTask; }, () => available);
        Check(model.KeepThreeNormal && model.Preview && model.Start.CanExecute(null), "Unsafe defaults");
        await model.Start.ExecuteAsync(null);
        Check(submitted == new LiquefyOptions(true, false, 40, 40, 1), "Default preview changed");
        model.Automatic = true;
        Check(!model.Start.CanExecute(null), "An irreversible action needs acknowledgement");
        model.Acknowledged = true;
        model.KeepThreeTotal = true;
        Check(!model.Acknowledged && !model.KeepThreeNormal, "Changing retention must disarm");
        model.KeepThreeNormal = true;
        model.MaxKinds = 1;
        model.MaxCopies = 1;
        model.Acknowledged = true;
        model.MaxBatches = 2;
        Check(!model.Start.CanExecute(null) && model.Warning.Contains("2 张"), "Changed batch limit not reflected");
        model.Acknowledged = true;
        await model.Start.ExecuteAsync(null);
        Check(submitted == new LiquefyOptions(true, true, 1, 1, 2) && !model.Start.CanExecute(null), "Consent reused");
        model.Update(new("submitting", "提交"));
        model.End("任务已停止");
        Check(model.Detail.Contains("核实"), "Missing pending receipt warning");
        model.MaxCopies = null;
        model.Acknowledged = true;
        Check(!model.Start.CanExecute(null), "Empty limits accepted");
        model.Preview = true;
        model.MaxCopies = 1;
        available = false;
        Check(!model.Start.CanExecute(null), "Busy or unavailable command");
    }

    private static async Task LiquefyRouting()
    {
        using var fixture = new Fixture("liquefy");
        var model = new LiquefyViewModel(_ => Task.CompletedTask, () => true);
        var hd = new RunnerTarget(Platform: RunnerPlatform.Windows, Window: new GameWindow(123, 456));
        var execute = new Execute("liquefy", Liquefy: new(true, true, 1, 1, 2));
        Check(execute.UsesForeground(hd), "HD must use the foreground guard");
        var code = await fixture.Service.RunAsync((fixture.Root, _python), hd, execute, fixture.Output.Enqueue,
            onLiquefy: model.Update);
        Check(code == 0 && model.Credited.Contains("2 批 · 2 张 · 30 乙太") && model.Pages.Contains("1 / 3"), "HD round trip");
        model.Reset();
        var preview = new Execute("liquefy", Liquefy: new(true, false, 1, 1, 1));
        code = await fixture.Service.RunAsync((fixture.Root, _python), new(Serial: "offline"), preview, fixture.Output.Enqueue,
            onLiquefy: model.Update);
        Check(code == 0 && model.Selected.Contains("1 张") && model.Credited.Contains("0 批"), "Android preview");
        foreach (var (task, target) in new (Execute, RunnerTarget)[]
        {
            (execute, hd with { Platform = RunnerPlatform.Steam }),
            (execute with { Liquefy = null }, hd),
            (execute with { Category = "tracker" }, hd),
            (execute with { Liquefy = new(true, false, 1, 1, 2) }, hd),
            (execute with { Liquefy = new(true, true, 41, 1, 1) }, hd),
        })
        {
            try { task.BuildArguments(target, "stop"); throw new Exception("Invalid request reached the Runner"); }
            catch (ArgumentException) { }
        }
    }
}
