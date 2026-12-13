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
Assert(back == p1 with { Steps = back.Steps, MaintenanceWindows = back.MaintenanceWindows } && back.Steps.SequenceEqual(p1.Steps) && back.MaintenanceWindows.Count == 0, "the plan survives an agent restart (JSON)");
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

// --- a kept plan after an agent restart or update; the full countdown; one restart ---
var kept = plan with { RestartAt = now.AddMinutes(-65) };
Assert(kept.ResumeDecision("current", now) == (true, null), "server: still the node's restart - kept");
Assert(kept.ResumeDecision("cancelled", now) is (false, "cancelled on the server"), "server: cancelled meanwhile - dropped");
Assert(kept.ResumeDecision("superseded", now).Keep == false && kept.ResumeDecision("unknown", now).Keep == false, "superseded, unknown - dropped");
Assert(kept.ResumeDecision(null, now).Keep, "server not reachable, before the deadline: kept (the countdown rule applies)");
Assert(kept.ResumeDecision(null, kept.Deadline.AddMinutes(1)) is (false, var staleWhy) && staleWhy!.Contains("stale"),
    "server not reachable, past the deadline: a stale file - dropped");
// f1: the countdown is decided when the plan is made or resumed - a resumed overdue plan gets the full countdown from now
var overdueKept = kept.ResumedOverdue(now)!;
Assert(overdueKept.RestartAt == now.AddMinutes(15), "resumed overdue: never at once - the full 15 min countdown from now");
Assert(overdueKept.Stage(now) == RestartPlan.Stages.Countdown && !overdueKept.RestartsNow(now, false), "resumed overdue: the card in countdown mode, no restart yet");
Assert(overdueKept.RestartsNow(now.AddMinutes(15), false) && overdueKept.ResumedOverdue(now.AddMinutes(10)) == null,
    "resumed overdue: restarts after the 15 min, not moved again");
Assert(plan.ResumedOverdue(now) == null, "resumed before its time: kept as it is");
var lateDeadline = kept with { Deadline = now.AddMinutes(-1) };
Assert(lateDeadline.ResumedOverdue(now)!.Deadline == now.AddMinutes(15), "the deadline moves with it, never before the countdown ends");
// a short admin plan ("reboot in 2 minutes") counts down from its own length and restarts at its time
var made = now.AddMinutes(-2);
var shortPlan = RestartPlan.Create("j-short", made.AddMinutes(2), policy, made, "job");
Assert(shortPlan.RestartAt == now && shortPlan.Stage(made) == RestartPlan.Stages.Countdown,
    "a 2-minute plan: the card starts in countdown mode with its own 2 min");
Assert(shortPlan.RestartsNow(now, false) && shortPlan.RestartAt == now, "a 2-minute plan: restarts at its time, not moved by 15 min at 0 s");
Assert(!shortPlan.RestartsNow(now.AddSeconds(-1), false) && shortPlan.RestartsNow(made, true), "before its time only by Restart now");
var restartOnce = new RestartOnce();
Assert(restartOnce.MayStart(), "the first restart call is made");
restartOnce.Began();
Assert(!restartOnce.MayStart() && !restartOnce.MayStart(), "later triggers (the card closing, the timer) make no second call");
restartOnce.Withdrawn();
Assert(restartOnce.MayStart(), "after an abort a new restart may start");
Assert(JsonSerializer.Serialize(kept.Report("cancelled", "cancelled on the server")).Contains("\"reason\":\"cancelled on the server\""),
    "the cancelled report says why");

// --- tray and sharing texts ---
var local = new DateTimeOffset(2026, 12, 13, 11, 18, 0, TimeZoneInfo.Local.GetUtcOffset(new DateTime(2026, 12, 13, 11, 18, 0)));

// --- the deadline: mode, active hours, maintenance windows, grace after an absence (DeadlinePlanner) ---
var utc = TimeZoneInfo.Utc;
var berlin = TimeZoneInfo.FindSystemTimeZoneById("Europe/Berlin");
var hours = new ActiveHours(8, 17);
var mon10 = new DateTimeOffset(2026, 12, 14, 10, 0, 0, TimeSpan.Zero);   // a Monday
Assert(DeadlinePlanner.Effective(mon10, DeadlineMode.AtDeadline, hours, null, utc) == new DeadlineChoice(mon10, "deadline"), "(a) at the deadline");
Assert(DeadlinePlanner.Effective(mon10, DeadlineMode.OutsideActiveHours, hours, null, utc) == new DeadlineChoice(mon10.AddHours(7), "active_hours"),
    "(b) inside the active hours 8-17: at 17:00");
Assert(DeadlinePlanner.Effective(mon10.AddHours(9), DeadlineMode.OutsideActiveHours, hours, null, utc).At == mon10.AddHours(9), "(b) outside them: unchanged");
var night = new ActiveHours(22, 6);
Assert(DeadlinePlanner.OutsideActiveHours(mon10.AddHours(13), night, utc) == mon10.AddHours(20), "active hours past midnight (22-6): 23:00 -> 06:00");
Assert(DeadlinePlanner.OutsideActiveHours(mon10.AddHours(-7), night, utc) == mon10.AddHours(-4), "past midnight, after midnight: 03:00 -> 06:00");
Assert(!new ActiveHours(5, 5).Contains(mon10.DateTime), "start = end: no active hours");
var weeknights = new MaintenanceWindow(new[] { 1, 2, 3, 4, 5 }, TimeSpan.FromHours(22), TimeSpan.FromHours(4), "Europe/Berlin");
var w = DeadlinePlanner.Effective(mon10, DeadlineMode.MaintenanceWindow, null, new[] { weeknights }, utc);
Assert(w == new DeadlineChoice(new DateTimeOffset(2026, 12, 14, 21, 0, 0, TimeSpan.Zero), "maintenance_window"),
    $"(c) the first window after it: Monday 22:00 Berlin = 21:00 UTC ({w.At:u})");
Assert(DeadlinePlanner.NextWindow(new DateTimeOffset(2026, 12, 15, 1, 0, 0, TimeSpan.Zero), new[] { weeknights })
       == new DateTimeOffset(2026, 12, 15, 1, 0, 0, TimeSpan.Zero), "inside a window past midnight (Mon 22:00 - Tue 04:00): now");
var fri = new DateTimeOffset(2026, 12, 18, 23, 30, 0, TimeSpan.Zero);   // Saturday 00:30 Berlin, inside Friday's window
Assert(DeadlinePlanner.NextWindow(fri.AddHours(4), new[] { weeknights }) == new DateTimeOffset(2026, 12, 21, 21, 0, 0, TimeSpan.Zero),
    "after Friday's window: Monday's (weekend left out)");
Assert(DeadlinePlanner.Effective(mon10, DeadlineMode.MaintenanceWindow, null, Array.Empty<MaintenanceWindow>(), utc) == new DeadlineChoice(mon10, "no_window"),
    "(c) no window for the node: at the deadline, said as no_window");
var summer = new MaintenanceWindow(new[] { 7 }, TimeSpan.FromHours(2), TimeSpan.FromHours(3), "Europe/Berlin");
Assert(DeadlinePlanner.NextWindow(new DateTimeOffset(2027, 3, 27, 12, 0, 0, TimeSpan.Zero), new[] { summer })
       == new DateTimeOffset(2027, 3, 28, 1, 0, 0, TimeSpan.Zero), "a window start the clock change skips (02:00 on 28.03.): 03:00 CEST");
var parsedWindows = DeadlinePlanner.ParseWindows(JsonDocument.Parse("""[{"days":[1,2,9],"start":"22:00","end":"04:00","timezone":"Europe/Berlin"},{"days":[],"start":"1","end":"2"}]""").RootElement);
Assert(parsedWindows.Count == 1 && parsedWindows[0].Days.SequenceEqual(new[] { 1, 2 }) && parsedWindows[0].Start == TimeSpan.FromHours(22), "windows parsed, invalid ones left out");
var windowPolicy = Policy("""{"notifications":{"deadline_mode":"maintenance_window","grace_hours":0,"away_hours":48,"maintenance_windows":[{"days":[1],"start":"22:00","end":"23:00","timezone":"UTC"}]}}""")!;
Assert(windowPolicy is { DeadlineMode: DeadlineMode.MaintenanceWindow, GraceHours: 0, AwayHours: 48 } && windowPolicy.MaintenanceWindows.Count == 1, "policy: mode, grace, away, windows");
Assert(Policy("""{"notifications":{}}""")! is { DeadlineMode: DeadlineMode.AtDeadline, GraceHours: 24, AwayHours: 24 }, "an older server: at the deadline, 24 h / 24 h");
// the plan: the effective deadline bounds the postpone steps
var activePolicy = Policy("""{"notifications":{"deadline_mode":"active_hours","deadline_hours":24}}""")!;
var activePlan = RestartPlan.Create("j", mon10.AddHours(-24), activePolicy, mon10.AddHours(-25), "job", hours, utc);
Assert(activePlan.Deadline == mon10.AddHours(7) && activePlan.DeadlineReason == "active_hours", "plan: deadline 10:00 inside active hours -> 17:00");
Assert(ToastMessages.Restart(activePlan, mon10.AddHours(-25)).DeadlineReason == "active_hours", "the card gets why");
var nearActive = activePlan with { RestartAt = mon10.AddHours(5) };
Assert(nearActive.AvailableSteps(mon10.AddHours(4)).SequenceEqual(new[] { 15, 30, 60, 240 }) == false
       && nearActive.AvailableSteps(mon10.AddHours(4)).All(m => nearActive.RestartAt.AddMinutes(m) <= activePlan.Deadline),
    "postpone steps bounded by the effective deadline");
// away at the deadline: grace or as soon as back
var away = TimeSpan.FromHours(24);
var grace = TimeSpan.FromHours(24);
var deadlineFri = new DateTimeOffset(2026, 12, 18, 18, 0, 0, TimeSpan.Zero);
var backMon = new DateTimeOffset(2026, 12, 21, 9, 0, 0, TimeSpan.Zero);
var g = DeadlinePlanner.AfterReturn(deadlineFri, deadlineFri.AddHours(-48), backMon, away, grace, DeadlineMode.OutsideActiveHours, hours, null, utc);
Assert(g == new DeadlineChoice(backMon.AddHours(8), "grace"), $"away 48 h at the deadline: grace, the restart after the active hours within it ({g.At:u})");
g = DeadlinePlanner.AfterReturn(deadlineFri, deadlineFri.AddHours(-48), backMon, away, grace, DeadlineMode.AtDeadline, hours, null, utc);
Assert(g == new DeadlineChoice(backMon.AddHours(24), "grace"), "mode (a): at the end of the grace period");
g = DeadlinePlanner.AfterReturn(deadlineFri, deadlineFri.AddHours(-48), backMon, away, TimeSpan.FromHours(2), DeadlineMode.MaintenanceWindow, null, new[] { weeknights }, utc);
Assert(g == new DeadlineChoice(backMon.AddHours(2), "grace"), "the next window lies after the grace period: at its end");
g = DeadlinePlanner.AfterReturn(deadlineFri, deadlineFri.AddHours(-3), backMon, away, grace, DeadlineMode.OutsideActiveHours, hours, null, utc);
Assert(g == new DeadlineChoice(backMon, "back_online"), "online 3 h before the deadline: no grace - as soon as it is back, in active hours too");
g = DeadlinePlanner.AfterReturn(deadlineFri, deadlineFri.AddHours(-48), backMon, away, TimeSpan.Zero, DeadlineMode.AtDeadline, null, null, utc);
Assert(g.Reason == "back_online" && g.At == backMon, "grace 0: none");
// the plan after an absence; the heartbeat knows when the agent last ran
AgentHeartbeat.Reset();
AgentHeartbeat.Touch(deadlineFri.AddHours(-48));
AgentHeartbeat.Touch(backMon);
Assert(AgentHeartbeat.OfflineSince(deadlineFri) == deadlineFri.AddHours(-48) && AgentHeartbeat.OfflineSince(backMon.AddHours(1)) == null,
    "heartbeat: the absence that covers the deadline");
AgentHeartbeat.Reset();
AgentHeartbeat.Touch(backMon);
AgentHeartbeat.Touch(backMon.AddMinutes(15));
Assert(AgentHeartbeat.OfflineSince(backMon.AddMinutes(5)) == null, "a back-off of 15 min is no absence");
var friPlan = RestartPlan.Create("j", deadlineFri.AddHours(-24), Policy("""{"notifications":{"deadline_hours":24}}""")!, deadlineFri.AddHours(-25), "job", null, utc)
    with { RestartAt = deadlineFri };
var after = friPlan.AfterAbsence(backMon, deadlineFri.AddHours(-48), null, utc)!;
Assert(after.RestartAt == backMon.AddHours(24) && after.Deadline == after.RestartAt && after.DeadlineReason == "grace" && after.Returned,
    "plan after a vacation: the grace period, the deadline moves with it");
var shortAway = friPlan.AfterAbsence(backMon, deadlineFri.AddHours(-2), null, utc)!;
Assert(shortAway.RestartAt == backMon.AddMinutes(15) && shortAway.DeadlineReason == "back_online", "short absence: as soon as back, after the final countdown");
Assert(after.AfterAbsence(backMon.AddDays(2), null, null, utc) == null && friPlan.AfterAbsence(deadlineFri.AddMinutes(1), null, null, utc) == null,
    "once only; not late: unchanged");
Assert(JsonSerializer.Serialize(after.Report("planned")).Contains("\"deadline_reason\":\"grace\""), "report: deadline_reason");
Assert(RestartPlan.FromJson(after.ToJson()) is { DeadlineReason: "grace", Returned: true } roundTrip && roundTrip.MaintenanceWindows.Count == 0,
    "the plan file keeps the deadline's reason");
var windowPlan = RestartPlan.Create("j", mon10, windowPolicy, mon10.AddHours(-1), "job", null, utc);
Assert(RestartPlan.FromJson(windowPlan.ToJson())!.MaintenanceWindows.Single().Start == TimeSpan.FromHours(22), "the plan file keeps the windows");
// the card names the forced time and why
Assert(de.AtTheLatest(local, "active_hours") == "Ihr PC startet spätestens am 13. Dezember um 11:18 (nach Ihrer Arbeitszeit) neu.",
    $"card: after the active hours, German ({de.AtTheLatest(local, "active_hours")})");
Assert(en.AtTheLatest(local, "maintenance_window").EndsWith(" (in the maintenance window) at the latest.") && es.DeadlineWhy("grace") == "(plazo tras su regreso)"
       && en.DeadlineWhy("no_window") == null && en.DeadlineWhy("deadline") == null, "card: window, grace; nothing at the plain deadline");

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

// --- f6: a restart Windows refused stays planned and failed; f2: every change reaches the card ---
var due = RestartPlan.Create("11111111-2222-4333-8444-555555555555", now.AddMinutes(10), policy, now, "job");
var failedPlan = due.WithFailure(now.AddMinutes(10), 1191, "The system shutdown cannot be initiated because there are other users logged on\r\n");
Assert(failedPlan.Failed && failedPlan.FailedCode == 1191 && failedPlan.FailedError == "The system shutdown cannot be initiated because there are other users logged on",
    "failure: when, the code, the text in one line");
Assert(failedPlan.RestartAt == due.RestartAt && !failedPlan.RestartsNow(now.AddMinutes(11), false) && !failedPlan.RestartsNow(now, true),
    "failure: the plan stays, not tried again by itself (nor by Restart now)");
Assert(failedPlan.AvailableSteps(now).Count == 0 && !failedPlan.CanLeaveToUser(now) && failedPlan.ResumedOverdue(now.AddHours(1)) == null,
    "failure: no postpone, no Restart later myself, not re-armed on resume");
Assert(due.WithFailure(now, 5, new string('x', 400)).FailedError!.Length == 300, "failure text cut to 300 characters");
var failedReport = JsonDocument.Parse(JsonSerializer.Serialize(failedPlan.Report("failed"))).RootElement;
Assert(failedReport.GetProperty("state").GetString() == "failed" && failedReport.GetProperty("error_code").GetInt32() == 1191
       && failedReport.GetProperty("error").GetString()!.Contains("other users") && failedReport.GetProperty("failed_at").GetString() != null
       && failedReport.GetProperty("restart_at").GetString() != null,
    "report failed: error, error_code, failed_at and the planned restart");
var plannedReport = JsonDocument.Parse(JsonSerializer.Serialize(due.Report("planned"))).RootElement;
Assert(plannedReport.GetProperty("error").ValueKind == JsonValueKind.Null && plannedReport.GetProperty("error_code").ValueKind == JsonValueKind.Null,
    "other reports carry no error");
var failedCard = ToastMessages.Restart(failedPlan, now.AddMinutes(10));
Assert(failedCard is { Cmd: "restart", Failed: true, Countdown: false, UserCancel: false } && failedCard.Steps!.Length == 0,
    "failure card: no countdown, no choices - the close button only");
var failedTray = ToastMessages.ParseCommand(ToastMessages.Serialize(ToastMessages.Restart(failedPlan, now, card: false)))!;
Assert(failedTray is { Cmd: "plan", Failed: true }, "failure as plan: the tray (and an open card) redraw from it");
Assert(de.RestartFailedHeading == "Neustart fehlgeschlagen" && de.RestartFailedBody.EndsWith("Wenden Sie sich an Ihren Administrator."),
    "failure card, German");
Assert(de.TrayFailed == "Octofleet: Neustart fehlgeschlagen - wenden Sie sich an Ihren Administrator", $"failure tray text, German ({de.TrayFailed})");
Assert(en.RestartFailedHeading == "Restart failed" && es.RestartFailedHeading == "Error al reiniciar" && en.TrayFailed.Length <= 127
       && es.TrayFailed.Length <= 127, "failure texts en/es within the tray's 127 characters");
// a moved plan (the PC was not running) goes to the helper as it stands: the open card's countdown follows the new time
var moved = due.AfterAbsence(now.AddMinutes(30), null, null)!;
var movedMessage = ToastMessages.Restart(moved, now.AddMinutes(30), card: false);
Assert(movedMessage.Cmd == "plan" && movedMessage.RestartAt == moved.RestartAt && movedMessage.Countdown,
    "a moved plan: the card redraws in countdown mode with the new time, not the first notice's");

// The card for users who sign on later (CardDelivery): each signed-on session gets each stage's card once
const int Notice = (int)RestartPlan.Stages.Notice, Reminder = (int)RestartPlan.Stages.Reminder, Countdown = (int)RestartPlan.Stages.Countdown;
var cards = new CardDelivery();
Assert(cards.Due(Notice, Array.Empty<int>()).Count == 0 && cards.FirstNobody(Notice) && !cards.FirstNobody(Notice),
    "nobody signed on (the user's session is disconnected): no card, logged once");
Assert(cards.Due(Notice, new[] { 2 }).SequenceEqual(new[] { 2 }), "the user reconnects 2 min later: the first card is due in that session now, not at the reminder");
cards.Delivered(2, Notice);
Assert(cards.Due(Notice, new[] { 2 }).Count == 0, "delivered: not again at the same stage");
Assert(cards.Due(Notice, new[] { 2, 3 }).SequenceEqual(new[] { 3 }), "a second (RDP) user signs on: only that session gets the card");
cards.Delivered(3, Notice);
Assert(cards.Due(Reminder, new[] { 2, 3 }).SequenceEqual(new[] { 2, 3 }), "the reminder: both sessions");
cards.Delivered(2, Reminder);
cards.NotDelivered(3, Reminder);
Assert(cards.Due(Reminder, new[] { 2, 3 }).Count == 0, "not delivered (no helper): not tried again in a loop");
cards.SessionBack(2);
Assert(cards.Due(Reminder, new[] { 2, 3 }).Count == 0, "unlock of a session that has the card: nothing again");
cards.SessionBack(3);
Assert(cards.Due(Reminder, new[] { 2, 3 }).SequenceEqual(new[] { 3 }), "the session that missed it signs on / reconnects / unlocks: tried again");
cards.Delivered(3, Reminder);
cards.Forget(3);
Assert(cards.Due(Reminder, new[] { 2, 3 }).SequenceEqual(new[] { 3 }), "signed off, a new user in that session: the card again");
cards.Delivered(3, Reminder);
cards.AllAt(Notice);
Assert(cards.Due(Notice, new[] { 2, 3 }).Count == 0 && cards.Due(Notice, new[] { 2, 3, 5 }).SequenceEqual(new[] { 5 }),
    "a postpone in one session: the cards closed everywhere; a user who signs on later gets the new plan's card");
Assert(cards.Due(Countdown, new[] { 2, 3 }).SequenceEqual(new[] { 2, 3 }), "after a postpone: the next stage's card in each session");
cards.Reset();
Assert(cards.Due(Notice, new[] { 2 }).SequenceEqual(new[] { 2 }) && cards.FirstNobody(Notice), "a new plan: every session again");

// The notice's delivery for the node page (CardDelivery.NoticeState): reported only on a change
var notice = new CardDelivery();
Assert(notice.NoticeState(Notice, 0, false) == "nobody_signed_on" && notice.NoticeChanged("nobody_signed_on", Notice),
    "in 60 min, the user's session disconnected or nobody there: not delivered yet - nobody signed on (reported)");
Assert(notice.NoticeState(Notice, 0, true) == "disconnected_only", "only a disconnected session: its user gets it on reconnecting");
Assert(!notice.NoticeChanged("nobody_signed_on", Notice) && !notice.NoticeChanged("nobody_signed_on", Reminder),
    "still nobody - also at the next stage: not reported again (never per wake)");
notice.NotDelivered(4, Notice);
Assert(notice.NoticeState(Notice, 1, false) == "helper_failed", "a user signed on, the helper did not start: helper failed");
notice.Delivered(2, Notice);
Assert(notice.NoticeState(Notice, 1, false) == "shown" && notice.NoticeChanged("shown", Notice), "the user reconnected and got it: shown (reported)");
notice.Forget(2);
Assert(notice.NoticeState(Notice, 0, false) == "shown", "the user signed off after seeing it: still shown");
Assert(!notice.NoticeChanged("shown", Notice) && notice.NoticeChanged("shown", Reminder), "the reminder shown: reported again (a new time)");
notice.AllAt(Notice);
Assert(notice.NoticeState(Notice, 0, false) == "nobody_signed_on", "a postpone by nobody who saw a card (none delivered): not shown");
notice.Reset();
Assert(notice.NoticeChanged("nobody_signed_on", Notice), "a new plan: its state is reported again");
var shownPlan = new CardDelivery();
shownPlan.Delivered(2, Reminder);
shownPlan.AllAt(Notice);
Assert(shownPlan.NoticeState(Notice, 1, false) == "shown", "a postpone by the user who saw it: the new plan counts as shown");

// Why no session got the card (the log line): "nobody signed on" only when no user has a session at all
Assert(CardDelivery.NoCardReason(Array.Empty<int>()) == "nobody signed on; it is shown when a user signs on", "no user at all: nobody signed on");
Assert(CardDelivery.NoCardReason(new[] { 1 }) == "the signed-on user's session is disconnected (session 1); it is shown when the user reconnects or signs on",
    "a disconnected Remote Desktop session: says so, with the session");
Assert(CardDelivery.NoCardReason(new[] { 1, 3 }).StartsWith("the signed-on users' sessions are disconnected (sessions 1, 3)"), "several disconnected sessions");
Assert(!CardDelivery.NoCardReason(new[] { 1 }).Contains("nobody"), "a disconnected user is not 'nobody'");
Assert(CardDelivery.StageName(Notice) == "notice" && CardDelivery.StageName(Reminder) == "reminder"
    && CardDelivery.StageName((int)RestartPlan.Stages.Countdown) == "countdown", "stage names in the log");

// The session change that brought a card is logged with it - only when it brought one
{
    var tw = new DateTimeOffset(2026, 12, 13, 13, 28, 4, TimeSpan.Zero);
    var woke = new CardDelivery();
    woke.Woke(1, SessionEvents.Kind.Reconnected, tw);
    Assert(woke.TakeTrigger(1, tw.AddSeconds(1)) == SessionEvents.Kind.Reconnected, "the reconnect that brought the card is named");
    Assert(woke.TakeTrigger(1, tw.AddSeconds(2)) == null, "once: the next card of that session has no trigger");
    woke.Woke(2, SessionEvents.Kind.Unlocked, tw);
    woke.DropTriggers(new[] { 2 }, tw.AddSeconds(1));
    Assert(woke.TakeTrigger(2, tw.AddSeconds(2)) == null, "an unlock in a session that had the card brings nothing: no line, also not later");
    woke.Woke(3, SessionEvents.Kind.SignedOn, tw);
    woke.DropTriggers(Array.Empty<int>(), tw.AddSeconds(1));
    Assert(woke.TakeTrigger(3, tw.AddSeconds(5)) == SessionEvents.Kind.SignedOn, "a logon not seen signed on yet keeps its trigger (the card comes 5 s later)");
    woke.Woke(4, SessionEvents.Kind.SignedOn, tw);
    Assert(woke.TakeTrigger(4, tw + CardDelivery.TriggerMaxAge + TimeSpan.FromSeconds(1)) == null, "too old: the card is not put down to it");
    woke.Woke(5, SessionEvents.Kind.SignedOn, tw);
    woke.DropTriggers(Array.Empty<int>(), tw + CardDelivery.TriggerMaxAge + TimeSpan.FromSeconds(1));
    woke.Woke(6, SessionEvents.Kind.Reconnected, tw);
    woke.Reset();
    Assert(woke.TakeTrigger(5, tw) == null && woke.TakeTrigger(6, tw) == null, "old triggers are dropped; a new plan drops them all");
}

// A Remote Desktop reconnect raises connect and then unlock: one line, "reconnected", before the helper starts
{
    var tr = new DateTimeOffset(2026, 12, 13, 17, 14, 24, TimeSpan.Zero);
    var restartAt = tr.AddMinutes(59).AddSeconds(34);
    var rdp = new CardDelivery();
    var lines = new List<string>();
    // the coordinator's pass for one signed-on session (RestartCoordinator: trigger and label, line, send, Delivered)
    void Pass(int session, int stage, DateTimeOffset now, Action? duringSend = null)
    {
        var due = rdp.Due(stage, new[] { session });
        rdp.DropTriggers(new[] { session }.Except(due), now);
        foreach (var s in due)
        {
            var trigger = rdp.TakeTrigger(s, now);
            var label = rdp.CardLabel(s, stage, now, restartAt);
            if (trigger is { } woke)
                lines.Add($"{SessionEvents.Describe(woke)} (session {s}, CONTOSO\\user) - showing the restart card ({label})");
            lines.Add($"Starting the notification helper in session {s}");
            duringSend?.Invoke();
            rdp.Delivered(s, stage);
        }
    }
    rdp.Woke(1, SessionEvents.Kind.Reconnected, tr);
    Pass(1, Reminder, tr, () => rdp.Woke(1, SessionEvents.Kind.Unlocked, tr.AddSeconds(1)));
    Pass(1, Reminder, tr.AddSeconds(2));
    Assert(lines.Count(l => l.Contains("showing the restart card")) == 1, $"reconnect, then unlock during the send: one line ({string.Join(" | ", lines)})");
    Assert(lines[0] == "User reconnected (session 1, CONTOSO\\user) - showing the restart card (first shown, restart in 59 min)",
        $"the line names the reconnect and says it is the first card ({lines[0]})");
    Assert(lines[1].StartsWith("Starting the notification helper"), "the line comes before the helper starts");

    lines.Clear();
    rdp.Reset();
    rdp.Woke(1, SessionEvents.Kind.Reconnected, tr);
    rdp.Woke(1, SessionEvents.Kind.Unlocked, tr.AddSeconds(1));
    Pass(1, Reminder, tr.AddSeconds(2));
    Assert(lines.Count == 2 && lines[0].StartsWith("User reconnected (session 1"), "connect and unlock both before the pass: the first one, the connect, is named");
    rdp.Woke(1, SessionEvents.Kind.Unlocked, tr.AddMinutes(5));
    Pass(1, Reminder, tr.AddMinutes(5));
    Assert(lines.Count == 2, "a later unlock that brings no card: no line");
    // an unlock whose first change is long gone counts as new
    rdp.Woke(2, SessionEvents.Kind.SignedOn, tr);
    rdp.Woke(2, SessionEvents.Kind.Unlocked, tr + CardDelivery.TriggerMaxAge + TimeSpan.FromSeconds(1));
    Assert(rdp.TakeTrigger(2, tr + CardDelivery.TriggerMaxAge + TimeSpan.FromSeconds(2)) == SessionEvents.Kind.Unlocked, "a stale first change does not hide a new one");

    // the label: the stage only when the session saw an earlier card of this restart
    var labels = new CardDelivery();
    Assert(labels.CardLabel(1, Reminder, tr, restartAt) == "first shown, restart in 59 min", "no card seen yet: first shown, with the time left");
    labels.Delivered(1, Notice);
    Assert(labels.CardLabel(1, Reminder, tr, restartAt) == "stage reminder", "an earlier card seen in this session: the stage");
    labels.NotDelivered(3, Notice);
    Assert(labels.CardLabel(3, Notice, tr, restartAt).StartsWith("first shown"), "a card that never reached the session does not count");
    Assert(labels.CardLabel(4, Notice, tr, tr.AddMinutes(150)) == "first shown, restart in 2 h 30 min", "hours when it is far");
    Assert(labels.CardLabel(4, Notice, tr, tr.AddHours(2)) == "first shown, restart in 2 h", "full hours");
    Assert(labels.CardLabel(4, Notice, tr, tr.AddDays(2).AddHours(3).AddMinutes(5)) == "first shown, restart in 2 days 3 h", "days");
    Assert(labels.CardLabel(4, Notice, tr, tr.AddSeconds(30)) == "first shown, restart in under 1 min", "under a minute");
}

// Log times: local with the offset, like the lines line's own time stamp - never "Z"
var logged = OctofleetAgent.Service.LogTime.Local(new DateTimeOffset(2026, 12, 13, 13, 23, 42, TimeSpan.Zero));
Assert(System.Text.RegularExpressions.Regex.IsMatch(logged, @"^2026-12-1[34] \d\d:\d\d:42 [+-]\d\d:\d\d$") && !logged.Contains('Z'),
    $"a lines time is local with its offset ({logged})");
Assert(OctofleetAgent.Service.LogTime.Local((DateTimeOffset?)null) == "-", "no time: -");

// The service's session change notifications (WTS_* reasons)
Assert(SessionEvents.FromReason(5) == SessionEvents.Kind.SignedOn, "WTS_SESSION_LOGON: signed on");
Assert(SessionEvents.FromReason(3) == SessionEvents.Kind.Reconnected && SessionEvents.FromReason(1) == SessionEvents.Kind.Reconnected,
    "remote/console connect: reconnected");
Assert(SessionEvents.FromReason(8) == SessionEvents.Kind.Unlocked, "unlock: unlocked");
Assert(SessionEvents.IsBack(SessionEvents.Kind.Reconnected) && SessionEvents.IsBack(SessionEvents.Kind.Unlocked)
    && !SessionEvents.IsBack(SessionEvents.Kind.SignedOn) && !SessionEvents.IsBack(SessionEvents.Kind.Left), "reconnected and unlocked: back");
Assert(SessionEvents.Describe(SessionEvents.Kind.SignedOn) == "User signed on"
    && SessionEvents.Describe(SessionEvents.Kind.Reconnected) == "User reconnected"
    && SessionEvents.Describe(SessionEvents.Kind.Unlocked) == "User unlocked the session", "the log names logon, reconnect and unlock");
Assert(SessionEvents.FromReason(4) == SessionEvents.Kind.Left && SessionEvents.FromReason(6) == SessionEvents.Kind.SignedOff,
    "disconnect: left; logoff: signed off");
Assert(SessionEvents.FromReason(7) == null && SessionEvents.FromReason(9) == null, "lock and remote control change nothing");
Assert(ToastMessages.PipeName(2) != ToastMessages.PipeName(3), "one helper pipe per session");

Console.WriteLine(failures == 0 ? "All notification tests passed" : $"{failures} test(s) failed");
return failures == 0 ? 0 : 1;
