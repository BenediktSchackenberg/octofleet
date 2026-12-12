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

Assert(Parse("""{"action":"format"}""", out e) == null && e!.Contains("format"), "unknown action rejected");
Assert(Parse("""{"action":"reboot","at":"soon"}""", out e) == null && e!.Contains("invalid time"), "invalid time rejected");

Console.WriteLine(failures == 0 ? "All reboot tests passed" : $"{failures} test(s) failed");
return failures == 0 ? 0 : 1;
