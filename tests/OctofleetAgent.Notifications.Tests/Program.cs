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
Assert(plan.RestartAt == now.AddHours(2) && plan.Deadline == now.AddHours(74), "deadline: 72 h (default) after the first planned time");
Assert(!plan.InFinalCountdown(now), "two hours ahead: not in the final countdown");
Assert(plan.AvailableSteps(now).SequenceEqual(new[] { 15, 30, 60, 240, 480 }), "every step: each moves the planned restart later");
Assert(plan.NextWake(now) == now.AddHours(1), "next wake: the reminder 60 min before the restart");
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
var es = new ToastText(CultureInfo.GetCultureInfo("es-ES"));
Assert(en.Step(15) == "15 minutes" && en.Step(60) == "1 hour" && en.Step(480) == "8 hours", "step labels");
Assert(de.Step(240) == "4 Stunden" && de.RestartNow == "Jetzt neu starten", "German");
Assert(fr.Later == "Later", "other languages: English");
// the countdown and the planned time: one duration format (t4, t5)
Assert(en.Duration(TimeSpan.FromSeconds(894), true) == "14 min 54 s" && de.Duration(TimeSpan.FromSeconds(894), true) == "14 Min. 54 Sek.",
    "countdown span: minutes and seconds, not 14:54");
Assert(en.Duration(TimeSpan.FromSeconds(54), true) == "54 s" && de.Duration(TimeSpan.FromSeconds(54), true) == "54 Sek.",
    "the last minute: seconds only");
Assert(en.Duration(TimeSpan.FromSeconds(-3), true) == "0 s" && en.Duration(TimeSpan.FromMinutes(15), true) == "15 min 0 s", "zero and whole minutes");
Assert(de.Duration(TimeSpan.FromMinutes(74), false) == "1 Std. 14 Min." && en.Duration(TimeSpan.FromMinutes(74), false) == "1 h 14 min",
    "planned span: hours and minutes");
Assert(en.Duration(TimeSpan.FromSeconds(30), false) == "1 min" && en.Duration(TimeSpan.FromSeconds(73 * 60 + 1), false) == "1 h 14 min",
    "planned span rounds up to the minute (never 'in 0 min')");
Assert(en.Duration(TimeSpan.FromHours(2), false) == "2 h" && de.Duration(TimeSpan.FromHours(51), false) == "2 Tage 3 Std."
       && es.Duration(TimeSpan.FromHours(24), false) == "1 día", "hours, days");
var at1344 = new DateTimeOffset(2026, 12, 12, 13, 44, 0, TimeZoneInfo.Local.GetUtcOffset(new DateTime(2026, 12, 12, 13, 44, 0)));
Assert(de.RestartingIn(at1344, at1344.AddSeconds(-894)) == "Neustart in 14 Min. 54 Sek. (um 13:44)", $"countdown, German ({de.RestartingIn(at1344, at1344.AddSeconds(-894))})");
Assert(es.RestartingIn(at1344, at1344.AddSeconds(-54)) == "Reinicio en 54 s (a las 13:44)", "countdown, Spanish, last minute");
Assert(en.RestartingIn(at1344, at1344.AddSeconds(5)).StartsWith("Restart in 0 s (at "), "countdown past the time: 0 s");
Assert(de.PlannedFor(at1344, at1344.AddMinutes(-74)) == "Neustart geplant für 13:44 (in 1 Std. 14 Min.)",
    $"planned time with the span, German ({de.PlannedFor(at1344, at1344.AddMinutes(-74))})");
Assert(en.PlannedFor(at1344, at1344.AddMinutes(-74)).EndsWith(" (in 1 h 14 min)") && es.PlannedFor(at1344, at1344.AddMinutes(-5)) == "Reinicio previsto para las 13:44 (en 5 min)",
    "planned time with the span, en/es");
Assert(de.ScreenShareNotice == "Ihr Bildschirm wird geteilt." && en.ScreenShareNotice == "Your screen is being shared.",
    "sharing card text without the viewer (the line below names who)");
Assert(en.PostponeInfo(2, 3, now).StartsWith("2 of 3 postpones used, deadline "), "postpone info");

// --- user cancel bounded by the deadline ---
Assert(Policy("""{"notifications":{}}""")!.UserCancel, "user_cancel missing (older server): allowed, the server's default");
Assert(!Policy("""{"notifications":{"user_cancel":false}}""")!.UserCancel, "user_cancel off");
Assert(plan.UserCancel && plan.CanLeaveToUser(now), "the plan takes user_cancel from the policy");
var left = plan.LeaveToUser("CONTOSO\\anna", now.AddMinutes(10))!;
Assert(left.LeftToUser && left.RestartAt == plan.Deadline && left.Deadline == plan.Deadline && left.PlannedAt == plan.PlannedAt,
    "Restart later myself: the planned time is dropped, the restart moves to the deadline (never later)");
Assert(left.PostponedBy == "CONTOSO\\anna" && left.PostponesUsed == 0, "who chose it is kept; no postpone counted");
Assert(left.AvailableSteps(now.AddMinutes(10)).Count == 0, "after it no postpone step fits: all would pass the deadline");
Assert(!left.CanLeaveToUser(now.AddMinutes(11)) && left.LeaveToUser(null, now.AddMinutes(11)) == null, "chosen once");
Assert(left.Postpone(15, null, now.AddMinutes(11)) == null, "a postpone cannot move it past the deadline");
Assert(left.InFinalCountdown(plan.Deadline.AddMinutes(-15)) && left.Due(plan.Deadline), "the final countdown before the deadline as usual");
Assert(plan with { UserCancel = false } is var noCancel && !noCancel.CanLeaveToUser(now) && noCancel.LeaveToUser("x", now) == null,
    "user_cancel off: not offered, refused");
Assert(!soon.CanLeaveToUser(now), "in the final countdown: not offered");
var leftReport = JsonDocument.Parse(JsonSerializer.Serialize(left.Report("postponed"))).RootElement;
Assert(leftReport.GetProperty("left_to_user").GetBoolean() && leftReport.GetProperty("state").GetString() == "postponed"
       && DateTimeOffset.Parse(leftReport.GetProperty("restart_at").GetString()!) == plan.Deadline,
    "report: postponed, left_to_user, restart_at = deadline");
Assert(JsonSerializer.Serialize(left.Report("restarted")).Contains("\"left_to_user\":false"), "the flag belongs to postponed only");
Assert(RestartPlan.FromJson(left.ToJson())!.LeftToUser, "left to the user survives an agent restart");
var leftCmd = ToastMessages.ParseCommand(ToastMessages.Serialize(ToastMessages.Restart(left, now.AddMinutes(10))))!;
Assert(leftCmd.LeftToUser && !leftCmd.UserCancel && leftCmd.Deadline == plan.Deadline && leftCmd.Steps!.Length == 0,
    "the card after the choice: left to the user, no third choice, no steps, the deadline");
Assert(ToastMessages.Restart(plan, now).UserCancel, "the card before: Restart later myself offered");
Assert(ToastMessages.Restart(plan, now, card: false).Cmd == "plan", "a plan change without the card: the tray icon only");

// --- reminders: 60 min before and the final countdown ---
Assert(plan.Stage(now) == RestartPlan.Stages.Notice, "two hours ahead: the notice");
Assert(plan.Stage(now.AddMinutes(60)) == RestartPlan.Stages.Reminder && plan.NextWake(now.AddMinutes(60)) == plan.RestartAt.AddMinutes(-15),
    "60 min before: the reminder; next the final countdown");
Assert(plan.Stage(now.AddMinutes(105)) == RestartPlan.Stages.Countdown && plan.NextWake(now.AddMinutes(105)) == plan.RestartAt,
    "15 min before: the final countdown; next the restart");
var longCountdown = plan with { FinalCountdownMinutes = 60 };
Assert(longCountdown.Stage(now.AddMinutes(50)) == RestartPlan.Stages.Notice && longCountdown.Stage(now.AddMinutes(61)) == RestartPlan.Stages.Countdown && longCountdown.NextWake(now) == plan.RestartAt.AddMinutes(-60),
    "a final countdown of 60 min: no separate reminder");
var soonPlan = RestartPlan.Create(null, now.AddMinutes(30), policy, now);
Assert(soonPlan.Stage(now) == RestartPlan.Stages.Reminder, "planned 30 min ahead: the first card is the reminder stage (shown once)");

// --- the restart comment (event 1074, the agent's own event) ---
var jobPolicy = Policy("""{"requested_by":"admin","notifications":{"deadline_hours":24}}""")!;
Assert(jobPolicy.RequestedBy == "admin", "requested_by read from the payload");
var jobPlan = RestartPlan.Create("j1", now.AddHours(2), jobPolicy, now, "job");
Assert(jobPlan.Comment(now) == "Octofleet: restart planned by admin (job j1)", $"admin restart ({jobPlan.Comment(now)})");
var once = jobPlan.Postpone(15, "CONTOSO\\anna", now)!;
Assert(once.Comment(now) == "Octofleet: restart planned by admin (job j1), postponed 1 time", "postponed once");
Assert(once.Postpone(15, null, now)!.Comment(now).EndsWith(", postponed 2 times"), "postponed twice");
var leftJob = jobPlan.LeaveToUser("CONTOSO\\anna", now)!;
Assert(leftJob.Comment(leftJob.Deadline) == "Octofleet: deadline reached - restart planned by admin (job j1), left to CONTOSO\\anna",
    $"left to the user, at the deadline ({leftJob.Comment(leftJob.Deadline)})");
Assert(plan.Comment(now) == "Octofleet: restart after update installation (job 11111111-2222-4333-8444-555555555555)",
    $"after updates ({plan.Comment(now)})");
Assert(jobPlan.Comment(now, "CONTOSO\\anna") == "Octofleet: Restart now chosen by CONTOSO\\anna - restart planned by admin (job j1)", "Restart now");
Assert((jobPlan with { Text = "Save your work" }).Comment(now).EndsWith(" - Save your work"), "the admin's text after the reason");

// --- tray and sharing texts ---
var local = new DateTimeOffset(2026, 12, 13, 11, 18, 0, TimeZoneInfo.Local.GetUtcOffset(new DateTime(2026, 12, 13, 11, 18, 0)));
var deText = de.TrayText(local.AddHours(-23).AddMinutes(34), local, false, local.AddHours(-23).AddMinutes(30));
Assert(deText == "Octofleet: Neustart um 12:52 - spätestens 13. Dezember, 11:18", $"tray text, same day: time only ({deText})");
var enText = en.TrayText(local, local, true, local.AddDays(-1));
// (English times end in AM/PM, with a narrow space in newer ICU: compared up to the time)
Assert(enText.StartsWith("Octofleet: Restart yourself - at the latest December 13, 11:18"), $"tray text left to the user ({enText})");
Assert(en.TrayText(local, local, false, local.AddDays(-2)).Length <= 127, "tray text within Windows' 127 characters");
Assert(de.AtTheLatest(local) == "Ihr PC startet spätestens am 13. Dezember um 11:18 neu.", $"deadline line, German ({de.AtTheLatest(local)})");
Assert(en.AtTheLatest(local).StartsWith("Your PC restarts on December 13 at 11:18") && en.AtTheLatest(local).EndsWith(" at the latest."),
    "deadline line, English");
Assert(es.RestartLaterMyself == "Reiniciar más tarde yo mismo" && de.RestartLaterMyself == "Selbst später neu starten", "third choice, de/es");
Assert(de.SharedBy("admin", local) == "Angesehen von admin seit 11:18" && en.SharedBy(null, local).StartsWith("Shared since 11:18"),
    "sharing card: who views, since when");
Assert(es.StopSharing == "Dejar de compartir" && de.StopSharing == "Freigabe beenden", "Stop sharing, de/es");
Assert(en.PostponesUsed(1, 3) == "1 of 3 postpones used", "postpones used");
var sharing = ToastMessages.ParseCommand(ToastMessages.Serialize(new ToastCommand { Cmd = "sharing", Viewer = "admin", Since = local }))!;
Assert(sharing is { Cmd: "sharing", Viewer: "admin" } && sharing.Since == local, "sharing command round trip");

Console.WriteLine(failures == 0 ? "All notification tests passed" : $"{failures} test(s) failed");
return failures == 0 ? 0 : 1;
