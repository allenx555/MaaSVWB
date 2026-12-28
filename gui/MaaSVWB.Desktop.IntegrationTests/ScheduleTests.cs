using System.Text.Json;
using System.Xml.Linq;
using MaaSVWB.Desktop.Models;
using MaaSVWB.Desktop.Services;
using MaaSVWB.Desktop.ViewModels;

internal static partial class Program
{
    private static class ScheduleTests
    {
        public static void Run()
        {
            using var fixture = new Fixture("normal");
            var target = new ScheduleTarget(_source, _python, "", "current-device");
            var plan = new DailySchedule("schedule_" + Guid.NewGuid().ToString("N"), "queue", "saved-device",
                "old-adb.exe", 0, 0, [2, 7], -210, 15, Enabled: false,
                Queue: new DailyQueue(["gift_box"], "never", 2, 20, true), NotifyResult: true,
                RetryCount: 1, RetryDelayMinutes: 4, Name: "早晚领取", ExtraTimes: [1439, 545]);
            Check(plan.Valid() && (plan with { Name = new string('x', 40), ExtraTimes = Enumerable.Range(1, 11).ToArray() }).Valid(),
                "Valid schedules at the limits were rejected");
            Check(!(plan with { Name = new string('x', 41) }).Valid()
                && !(plan with { ExtraTimes = [0] }).Valid() && !(plan with { ExtraTimes = [1, 1] }).Valid()
                && !(plan with { ExtraTimes = [1440] }).Valid() && !(plan with { ExtraTimes = [-1] }).Valid()
                && !(plan with { ExtraTimes = Enumerable.Range(1, 12).ToArray() }).Valid(),
                "Invalid or duplicate times, oversized name or too many times accepted");
            XNamespace ns = "http://schemas.microsoft.com/windows/2004/02/mit/task";
            var xml = XDocument.Parse(DailyScheduler.TaskXml(plan with { Enabled = true }, target));
            var triggers = xml.Descendants(ns + "CalendarTrigger").ToList();
            Check(triggers.Count == 3 && triggers.All(t => t.Descendants(ns + "Tuesday").Count() == 1
                    && t.Descendants(ns + "Sunday").Count() == 1)
                && triggers.Select(t => t.Element(ns + "StartBoundary")!.Value.Split('T')[1])
                    .SequenceEqual(["00:00:00-03:30", "09:05:00-03:30", "23:59:00-03:30"])
                && xml.Descendants(ns + "Exec").Count() == 1
                && xml.Descendants(ns + "MultipleInstancesPolicy").Single().Value == "IgnoreNew",
                "Multi-time plans must share one Windows task with identical weekdays and one action");

            var folder = Directory.CreateDirectory(Path.Combine(fixture.Root, "schedules")).FullName;
            var path = Path.Combine(folder, plan.Id + ".json");
            File.WriteAllText(path, JsonSerializer.Serialize(plan, DailyEvent.Json));
            using var json = JsonDocument.Parse(File.ReadAllText(path));
            Check(json.RootElement.GetProperty("name").GetString() == plan.Name
                && json.RootElement.GetProperty("extra_times")[0].GetInt32() == 1439, "Schedule JSON format changed");
            var owner = new DailyViewModel(_source, _ => Task.CompletedTask, new RelayCommand(() => { }),
                fixture.Root, target: () => target);
            var schedule = owner.Schedule!;
            var row = schedule.Rows.Single();
            Check(!row.Enabled && row.Title == plan.Name && row.Summary.Contains("00:00、09:05、23:59"),
                "Scheduled times were not displayed in chronological order");
            row.Edit.Execute(null);
            Check(schedule.Editing && !schedule.Delete.CanExecute(null), "Delete must require confirmation");
            schedule.AskDelete.Execute(null);
            Check(schedule.Delete.CanExecute(null), "Delete confirmation was inaccessible");
            schedule.Keep.Execute(null);
            schedule.Workdays.Execute(null);
            schedule.Time = TimeSpan.FromMinutes(545);
            schedule.AddTime.Execute(null);
            Check(schedule.Times.Count() == 3 && schedule.Status.Contains("已经添加"), "Duplicate time created");
            schedule.Time = TimeSpan.FromHours(8);
            schedule.AddTime.Execute(null);
            schedule.Times.First().Remove.Execute(null);
            var edited = schedule.BuildPlan(target);
            Check(edited is { Enabled: false, Hour: 8, Minute: 0, NotifyResult: true, RetryCount: 1, RetryDelayMinutes: 4 }
                && edited.Id == plan.Id && edited.ExtraTimes!.SequenceEqual([545, 1439])
                && edited.Weekdays.SequenceEqual([1, 2, 3, 4, 5]) && edited.Serial == plan.Serial && edited.Adb == plan.Adb
                && edited.Queue!.Tasks.SequenceEqual(["gift_box"]) && edited.Queue.AutoStart,
                "Editing a disabled plan replaced the saved device, queue, state or options");
            schedule.Selected = plan with { Preset = "scan", Queue = null };
            Check(schedule.BuildPlan(target) is { Preset: "scan", Queue: null }, "Legacy preset was silently replaced");
            schedule.UseCurrent = true;
            Check(schedule.BuildPlan(target) is { Preset: "queue", Serial: "current-device", Queue: not null },
                "Explicit replacement did not use the current queue and device");
            schedule.New.Execute(null);
            var fresh = schedule.BuildPlan(target);
            Check(fresh is { Hour: 9, Minute: 0, ExtraTimes: null, Enabled: true, NotifyResult: false, RetryCount: 0 }
                && fresh.Id != plan.Id && fresh.Weekdays.Length == 7, "New plan inherited prior times or options");
            schedule.Daily.Execute(null);
            var rejected = false;
            try { schedule.BuildPlan(target); }
            catch (InvalidOperationException) { rejected = true; }
            Check(rejected, "Empty weekday selection was accepted");

            // Only fake task callbacks may run. Never register or change an actual Windows task.
            File.WriteAllText(path, JsonSerializer.Serialize(plan with { Enabled = true }, DailyEvent.Json));
            int removeCalls = 0;
            bool Remove(string name)
            {
                removeCalls++;
                Check(name == "MaaSVWB-" + plan.Id
                    && JsonSerializer.Deserialize<DailySchedule>(File.ReadAllText(path), DailyEvent.Json) is { Enabled: false },
                    "The wrong task was removed or the local plan remained active");
                if (removeCalls == 1) throw new UnauthorizedAccessException("denied");
                return true;
            }
            var denied = DailyScheduler.DeleteAsync(folder, plan.Id, _ => throw new IOException("busy"), Remove)
                .GetAwaiter().GetResult();
            Check(!denied.Deleted && removeCalls == 0 && File.Exists(path), "Deletion continued after disable failed");
            var failed = DailyScheduler.DeleteAsync(folder, plan.Id, _ => true, Remove).GetAwaiter().GetResult();
            Check(!failed.Deleted && failed.Plan is { Enabled: false } && File.Exists(path), "Failed delete lost local plan");
            var success = DailyScheduler.DeleteAsync(folder, plan.Id, _ => true, Remove).GetAwaiter().GetResult();
            Check(success.Deleted && !File.Exists(path) && removeCalls == 2, "Delete could not be retried");
        }
    }
}
