using System.Globalization;
using System.Text;
using System.Text.Json;
using OctofleetAgent.Service.Notifications;

// Self-contained checks for the device notification policy, the restart plan (postpone steps, deadline,
// final countdown) and the messages between the agent and the notification helper.
var failures = 0;
void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

NotificationPolicy? Policy(string json) => NotificationPolicy.FromPayload(JsonDocument.Parse(json).RootElement);

// --- policy from the job payload ---
Assert(Policy("""{"kb_ids":["KB1"]}""") == null, "no notifications in the payload (older server): null, restart as before");
var p = Policy("""
    {"notifications":{"restart":{"show":true,"text":"Please\nsave"},"update_installed":{"show":false,"text":null},
     "screen_share":{"consent":false,"show":true,"text":null},"postpone_steps":[480,15,15,7,60],"max_postpones":3,
     "deadline_hours":24,"final_countdown_minutes":15}}
    """)!;
Assert(p.Restart is { Show: true, Text: "Please save" }, "restart kind shown with its text (one line)");
Assert(!p.UpdateInstalled.Show, "update installed hidden");
Assert(p.PostponeSteps.SequenceEqual(new[] { 15, 60, 480 }), "steps: known ones, sorted, once each");
Assert(p.MaxPostpones == 3 && p.DeadlineHours == 24 && p.FinalCountdown == TimeSpan.FromMinutes(15), "numbers read");
p = Policy("""{"notifications":{"screen_share":{"consent":true,"show":false},"max_postpones":99,"final_countdown_minutes":1}}""")!;
Assert(p.ScreenShareConsent && p.ScreenShare.Show, "consent required: the popup cannot be hidden");
Assert(p.MaxPostpones == 20 && p.FinalCountdownMinutes == 5, "numbers clamped to the server's limits");
Assert(p.PostponeSteps.SequenceEqual(NotificationPolicy.KnownSteps) && p.Restart.Show, "missing fields: defaults");
Assert(NotificationPolicy.Clean(new string('x', 400))!.Length == 300 && NotificationPolicy.Clean("  ") == null, "text cut to 300, blank is null");
// the screen session poll (GET /screen/pending): an older server sends no policy, a newer one may send null
Assert(Policy("""{"pending":true,"session_id":"s1","quality":"medium"}""") == null, "screen poll without a policy: shared as before");
Assert(Policy("""{"pending":true,"notifications":null}""") == null, "screen poll with a null policy");
p = Policy("""{"pending":true,"notifications":{"screen_share":{"consent":false,"show":false,"text":"Support is looking"}}}""")!;
Assert(!p.ScreenShareConsent && !p.ScreenShare.Show && p.ScreenShare.Text == "Support is looking", "no consent, notice hidden");

// --- restart plan ---
var now = new DateTimeOffset(2026, 12, 8, 22, 0, 0, TimeSpan.Zero);
var policy = NotificationPolicy.Default;
var plan = RestartPlan.Create("11111111-2222-4333-8444-555555555555", now.AddHours(2), policy, now);
Assert(plan.RestartAt == now.AddHours(2) && plan.Deadline == now.AddHours(26), "deadline: 24 h after the first planned time");
Assert(!plan.InFinalCountdown(now), "two hours ahead: not in the final countdown");
Assert(plan.AvailableSteps(now).SequenceEqual(new[] { 15, 30, 60, 240, 480 }), "every step: each moves the planned restart later");
Assert(plan.NextWake(now) == now.AddHours(2).AddMinutes(-15), "next wake: start of the final countdown");
Assert(plan.Postpone(15, "CONTOSO\\anna", now)!.RestartAt == now.AddHours(2).AddMinutes(15), "15 min: 15 min after the planned time, not from now");
Assert(plan.Postpone(45, "CONTOSO\\anna", now) == null, "a step that is not in the policy is refused");

var soon = RestartPlan.Create(null, now.AddSeconds(5), policy, now);
Assert(soon.RestartAt == now.AddSeconds(60), "at the earliest a minute ahead");
Assert(soon.InFinalCountdown(now) && soon.AvailableSteps(now).Count == 0, "inside the final countdown: no postpone");
Assert(soon.NextWake(now) == soon.RestartAt, "in the final countdown the next wake is the restart");

var t = now.AddMinutes(100);   // 20 min before the restart, toast shown
var p1 = plan.Postpone(30, "CONTOSO\\anna", t)!;
Assert(p1.RestartAt == plan.RestartAt.AddMinutes(30) && p1.PostponesUsed == 1 && p1.PostponedBy == "CONTOSO\\anna" && p1.PostponedAt == t,
    "postpone by 30 min after the planned time, counted, user and time kept");
Assert(p1.PlannedAt == plan.PlannedAt && p1.Deadline == plan.Deadline, "postpone keeps the first planned time and the deadline");
var p2 = p1.Postpone(480, "CONTOSO\\anna", t.AddMinutes(14))!;
var p3 = p2.Postpone(480, "CONTOSO\\anna", p2.RestartAt.AddMinutes(-16))!;
Assert(p3.PostponesUsed == 3 && p3.PostponesLeft == 0, "three postpones used");
Assert(p3.AvailableSteps(p3.RestartAt.AddMinutes(-60)).Count == 0, "no postpones left: no steps");
var nearDeadline = plan with { RestartAt = plan.Deadline.AddMinutes(-10) };
Assert(nearDeadline.AvailableSteps(nearDeadline.RestartAt.AddMinutes(-16)).SequenceEqual(Array.Empty<int>()),
    "close to the deadline: no step fits (10 min left, the smallest step is 15 min)");
var overdue = plan with { RestartAt = now };
Assert(overdue.PostponeBase(now.AddMinutes(5)) == now.AddMinutes(5), "a restart time that has passed: steps count from now");
var beforeDeadline = plan with { RestartAt = plan.Deadline.AddHours(-2) };
Assert(beforeDeadline.AvailableSteps(beforeDeadline.RestartAt.AddMinutes(-30)).SequenceEqual(new[] { 15, 30, 60 }),
    "steps past the deadline are left out");
var none = plan with { MaxPostpones = 0 };
Assert(none.AvailableSteps(now).Count == 0, "no postpones allowed: Later is not offered");
Assert(plan.Due(plan.RestartAt) && !plan.Due(plan.RestartAt.AddSeconds(-1)), "due at the restart time");

var hidden = RestartPlan.Create(null, now.AddHours(1), policy with { Restart = new NotificationKind(false, null) }, now);
Assert(!hidden.ShowToast && hidden.RestartAt == now.AddHours(1), "hidden toast: the restart is still planned on time");

Assert(plan.RestartedBy(now.AddMinutes(1)) && !plan.RestartedBy(now.AddMinutes(-1)), "a boot after the plan means restarted");
var back = RestartPlan.FromJson(p1.ToJson())!;
Assert(back == p1 with { Steps = back.Steps } && back.Steps.SequenceEqual(p1.Steps), "the plan survives an agent restart (JSON)");
Assert(RestartPlan.FromJson("{not json") == null, "a broken plan file is ignored");

var report = JsonSerializer.Serialize(p1.Report("postponed"));
Assert(report.Contains("\"state\":\"postponed\"") && report.Contains("\"postpones_used\":1") && report.Contains("\"postpones_max\":3")
       && report.Contains("\"job_id\":\"11111111-2222-4333-8444-555555555555\""), "report for the server");
Assert(JsonSerializer.Serialize(soon.Report("planned")).Contains("\"job_id\":null"), "no job ID: null");

// --- messages ---
var cmd = ToastMessages.Restart(plan, now);
var parsed = ToastMessages.ParseCommand(ToastMessages.Serialize(cmd))!;
Assert(parsed.Cmd == "restart" && parsed.RestartAt == plan.RestartAt && parsed.Steps!.SequenceEqual(new[] { 15, 30, 60, 240, 480 }) && !parsed.Countdown,
    "restart command round trip");
Assert(ToastMessages.Restart(soon, now).Countdown, "final countdown flag");
var answer = ToastMessages.ParseAnswer(Encoding.UTF8.GetBytes("""{"type":"postpone","minutes":60,"user":"CONTOSO\\anna"}"""))!;
Assert(answer is { Type: "postpone", Minutes: 60, User: "CONTOSO\\anna" }, "answer parsed (camelCase)");
Assert(ToastMessages.ParseAnswer(Encoding.UTF8.GetBytes("garbage")) == null, "garbage answer is ignored");
Assert(!Encoding.UTF8.GetString(ToastMessages.Serialize(new ToastCommand { Cmd = "close" })).Contains("text"), "nulls left out");

// --- texts ---
var en = new ToastText(CultureInfo.GetCultureInfo("en-US"));
var de = new ToastText(CultureInfo.GetCultureInfo("de-DE"));
var fr = new ToastText(CultureInfo.GetCultureInfo("fr-FR"));
Assert(en.Step(15) == "15 minutes" && en.Step(60) == "1 hour" && en.Step(480) == "8 hours", "step labels");
Assert(de.Step(240) == "4 Stunden" && de.RestartNow == "Jetzt neu starten", "German");
Assert(fr.Later == "Later", "other languages: English");
Assert(en.RestartingIn(TimeSpan.FromSeconds(899)) == "Restarting in 14:59" && en.RestartingIn(TimeSpan.FromSeconds(-3)) == "Restarting in 0:00",
    "countdown text");
Assert(en.PostponeInfo(2, 3, now).StartsWith("2 of 3 postpones used, deadline "), "postpone info");

Console.WriteLine(failures == 0 ? "All notification tests passed" : $"{failures} test(s) failed");
return failures == 0 ? 0 : 1;
