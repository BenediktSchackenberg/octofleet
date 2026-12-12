using System.Text.Json;
using OctofleetAgent.Service;
using OctofleetAgent.Service.Notifications;

// Self-contained checks for the reboot job's payload, the restart comment (event 1074) and the reason codes.
var failures = 0;
void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

var now = new DateTimeOffset(2026, 11, 23, 10, 0, 0, TimeSpan.Zero);
RebootRequest? Parse(string json, out string? error) => RebootRequest.Parse(JsonDocument.Parse(json).RootElement, now, out error);

var r = Parse("""{"action":"reboot","at":"2026-11-23T10:01:00Z","message":null}""", out var e);
Assert(r is { Cancel: false, DelaySeconds: 60 } && e == null, "now: in a minute");
Assert(r!.Message == RebootRequest.DefaultMessage, "no message: the default one");
Assert(RestartComment.Build(RestartComment.Planned("admin", "j1"), r.Message) == "Octofleet: restart planned by admin (job j1)",
    "event 1074 comment: who and why; the default message adds nothing");

r = Parse("""{"action":"reboot","at":"2026-11-23T11:30:00+01:00","message":"Updates"}""", out _);
Assert(r!.DelaySeconds == 30 * 60, "a time with offset: seconds until then (30 min)");
Assert(RestartComment.Build(RestartComment.Planned(null, null), r.Message) == "Octofleet: restart planned by an administrator - Updates",
    "the admin's message after the reason");

r = Parse("""{"action":"reboot","at":"2026-11-23T09:00:00Z"}""", out _);
Assert(r!.DelaySeconds == RebootRequest.MinDelaySeconds, "a past time: in a minute, never at once");
r = Parse("""{"action":"reboot","at":"2027-11-23T09:00:00Z"}""", out _);
Assert(r!.DelaySeconds == RebootRequest.MaxDelaySeconds, "far ahead: capped");
r = Parse("""{"action":"reboot"}""", out _);
Assert(r!.DelaySeconds == 60, "no time: in a minute");

r = Parse("""{"action":"reboot","message":"Save\nyour\u0007 work  "}""", out _);
Assert(r!.Message == "Save your work", "control characters removed");
r = Parse("{\"action\":\"reboot\",\"message\":\"" + new string('x', 300) + "\"}", out _);
Assert(r!.Message.Length == 200, "message cut to 200 characters");

r = Parse("""{"action":"cancel"}""", out _);
Assert(r is { Cancel: true }, "cancel");

// --- the restart comment and the reason code (InitiateShutdownW, event 1074) ---
Assert(RestartComment.Build(RestartComment.AfterUpdates("j2")) == "Octofleet: restart after update installation (job j2)", "after updates");
Assert(RestartComment.Build(RestartComment.AfterJob(null)) == "Octofleet: restart after a job", "after a job without an id");
var longComment = RestartComment.Build(RestartComment.Planned(new string('a', 300), "j3"), new string('m', 300));
Assert(longComment.Length <= RestartComment.MaxLength && longComment.Contains(new string('a', 100) + " (job j3)") && !longComment.Contains(new string('a', 101)),
    "at most 512 characters: the name cut to 100, the message to 300");
Assert(RestartComment.Build(new string('w', 600)).Length == RestartComment.MaxLength, "a longer reason is cut to 512");
Assert(RestartComment.Build("a\nb") == "Octofleet: a b", "one line");
Assert(RestartReason.Code(RestartCause.Updates) == 0x80020012, "updates: Operating System: Security fix (Planned)");
Assert(RestartReason.Code(RestartCause.Admin) == 0x80040001, "admin: Application: Maintenance (Planned)");

// --- f6: every caller forces the restart; the shutdown.exe fallback ---
foreach (var caller in Enum.GetValues<RestartCaller>())
{
    var flags = RestartCall.FlagsFor(caller);
    Assert((flags & RestartCall.SHUTDOWN_RESTART) != 0 && (flags & RestartCall.SHUTDOWN_FORCE_OTHERS) != 0
           && (flags & RestartCall.SHUTDOWN_FORCE_SELF) != 0, $"{caller}: restart, forced for other users and the session's applications");
}
Assert(RestartCall.Flags == 0x7, "flags: SHUTDOWN_RESTART | SHUTDOWN_FORCE_OTHERS | SHUTDOWN_FORCE_SELF");
Assert(RestartCall.CoordinatorGrace(countdownSeen: true) == 0, "the card's countdown ran in front of the user: at once");
Assert(RestartCall.CoordinatorGrace(countdownSeen: false) == 60, "nobody saw a countdown: Windows' own 60 s notice");
Assert(RestartCall.FallBack(RestartCall.ERROR_SHUTDOWN_USERS_LOGGED_ON), "1191 (users signed on): shutdown.exe once");
Assert(RestartCall.FallBack(5) && RestartCall.FallBack(1190), "access denied, still scheduled: shutdown.exe once");
Assert(!RestartCall.FallBack(0) && !RestartCall.FallBack(RestartCall.ERROR_SHUTDOWN_IN_PROGRESS) && !RestartCall.FallBack(50),
    "no fallback when it worked, a shutdown is under way, or off Windows");
var exeArgs = RestartCall.ShutdownExeArguments(0, RestartCause.Admin, "Octofleet: restart planned by admin (job j1)");
Assert(string.Join(" ", exeArgs) == "/r /f /t 0 /d p:4:1 /c Octofleet: restart planned by admin (job j1)", $"shutdown.exe arguments ({string.Join(" ", exeArgs)})");
Assert(RestartReason.ShutdownExeReason(RestartCause.Updates) == "p:2:18", "updates: p:2:18 (Operating System: Security fix)");
Assert(RestartCall.ShutdownExeArguments(-5, RestartCause.Updates, new string('c', 600)) is var a2 && a2[3] == "0" && a2[^1].Length == 512,
    "negative grace as 0, the comment cut to 512");

// --- f3: the cancel job says what happened ---
Assert(RestartComment.CancelOutput(true, "j1", null, null, false) == "Planned restart (job j1) cancelled", "cancel: the plan withdrawn");
Assert(RestartComment.CancelOutput(false, null, "j1", "cancelled on the server", false) == "Planned restart (job j1) dropped: cancelled on the server",
    "cancel after the agent dropped its kept plan on start");
Assert(RestartComment.CancelOutput(false, null, null, null, true) == "Scheduled restart cancelled", "cancel: a restart Windows had scheduled");
Assert(RestartComment.CancelOutput(false, null, null, null, false) == "No restart was planned", "cancel: nothing planned");
Assert(RestartComment.CancelOutput(true, null, null, null, true) == "Planned restart cancelled", "cancel: a plan without a job");

Assert(Parse("""{"action":"format"}""", out e) == null && e!.Contains("format"), "unknown action rejected");
Assert(Parse("""{"action":"reboot","at":"soon"}""", out e) == null && e!.Contains("invalid time"), "invalid time rejected");

Console.WriteLine(failures == 0 ? "All reboot tests passed" : $"{failures} test(s) failed");
return failures == 0 ? 0 : 1;
