using OctofleetAgent.Service.Screen;

// Remote -> Screen: the screen helper runs in the signed-in user's session. It crashed at its start because
// it inherited the machine-wide DOTNET_BUNDLE_EXTRACT_BASE_DIR (a folder only SYSTEM and administrators may
// write), and a helper in another session (session 0 from the old scheduled-task fallback) blocked it.

var failures = 0;

// the user's environment loses the extraction folder, keeps everything else (names are not case-sensitive)
var user = new[]
{
    "ALLUSERSPROFILE=C:\\ProgramData",
    "dotnet_bundle_extract_base_dir=C:\\ProgramData\\Octofleet\\extract",
    "DOTNET_BUNDLE_EXTRACT_BASE_DIR=C:\\ProgramData\\Octofleet\\extract",
    "TEMP=C:\\Users\\testuser\\AppData\\Local\\Temp",
    "=C:=C:\\Windows\\system32",
    "DOTNET_BUNDLE_EXTRACT_BASE_DIR_OTHER=x",
};
var cleaned = HelperEnvironment.ForUserSession(user);
Assert(!cleaned.Any(v => v.StartsWith("DOTNET_BUNDLE_EXTRACT_BASE_DIR=", StringComparison.OrdinalIgnoreCase)), "the extraction folder is removed, any case");
Assert(cleaned.Contains("TEMP=C:\\Users\\testuser\\AppData\\Local\\Temp") && cleaned.Contains("=C:=C:\\Windows\\system32"), "the user's TEMP and drive variables stay");
Assert(cleaned.Contains("DOTNET_BUNDLE_EXTRACT_BASE_DIR_OTHER=x"), "a variable with a longer name stays");
Assert(cleaned.Count == 4, $"four variables stay ({cleaned.Count})");
// with the user's LOCALAPPDATA the helper unpacks there (its own folder, not cleaned up like %TEMP%)
var withLocal = HelperEnvironment.ForUserSession(user.Append("LOCALAPPDATA=C:\\Users\\testuser\\AppData\\Local\\"));
Assert(withLocal.Count(v => v.StartsWith("DOTNET_BUNDLE_EXTRACT_BASE_DIR=", StringComparison.OrdinalIgnoreCase)) == 1
    && withLocal.Contains("DOTNET_BUNDLE_EXTRACT_BASE_DIR=C:\\Users\\testuser\\AppData\\Local\\Octofleet\\extract"),
    "with LOCALAPPDATA the extraction folder is the user's own, set once");
Assert(!HelperEnvironment.ForUserSession(new[] { "LOCALAPPDATA=" }).Any(v => v.StartsWith("DOTNET_BUNDLE_EXTRACT_BASE_DIR=")),
    "an empty LOCALAPPDATA: no extraction folder set");

// the environment block: parsed and built like Windows does ("A=1\0B=2\0\0")
var block = HelperEnvironment.ToBlock(new[] { "A=1", "", "B=äöü ß" });
Assert(block == "A=1\0B=äöü ß\0\0", "the block: each variable ends with \\0, the block with another; empty ones left out");
Assert(HelperEnvironment.Parse(block).SequenceEqual(new[] { "A=1", "B=äöü ß" }), "parsing gives the variables back");
Assert(HelperEnvironment.Parse("\0").Count == 0 && HelperEnvironment.Parse("").Count == 0, "an empty block has no variables");
Assert(HelperEnvironment.Parse("A=1\0\0B=2\0\0").SequenceEqual(new[] { "A=1" }), "the first empty entry ends the block");
Assert(HelperEnvironment.ToBlock(HelperEnvironment.ForUserSession(Array.Empty<string>())) == "\0\0", "no variables: a valid empty block");
Assert(HelperEnvironment.ToBlock(new[] { "Z=1", "A=2" }) == "A=2\0Z=1\0\0", "variables are sorted for CreateProcessAsUser");

// the running helper: reuse the one in the active session, stop the others
var (reuse, stop) = HelperEnvironment.ChooseHelper(2, new (int, int?)[] { (100, 0), (200, 2), (300, 3) });
Assert(reuse == 200 && stop.SequenceEqual(new[] { 100, 300 }), "the active session's helper is used; session 0 and another user's are stopped");
(reuse, stop) = HelperEnvironment.ChooseHelper(2, new (int, int?)[] { (100, 0) });
Assert(reuse == null && stop.SequenceEqual(new[] { 100 }), "only a session-0 helper (old scheduled task): stopped, a new one is started");
(reuse, stop) = HelperEnvironment.ChooseHelper(2, Array.Empty<(int, int?)>());
Assert(reuse == null && stop.Count == 0, "no helper: start one");
(reuse, stop) = HelperEnvironment.ChooseHelper(2, new (int, int?)[] { (100, 2), (101, 2), (102, null) });
Assert(reuse == 100 && stop.SequenceEqual(new[] { 101, 102 }), "a second helper in the session and one whose session is unknown are stopped");

// the sessions to try: console first, then active remote sessions; never session 0
Assert(HelperEnvironment.CandidateSessions(1, new[] { (0, false), (1, true), (2, true), (3, false) }).SequenceEqual(new[] { 1, 2 }), "console, then active RDP sessions");
Assert(HelperEnvironment.CandidateSessions(0xFFFFFFFF, new[] { (0, false), (2, true) }).SequenceEqual(new[] { 2 }), "no console session: the active RDP session");
Assert(HelperEnvironment.CandidateSessions(0xFFFFFFFF, new[] { (0, true) }).Count == 0, "session 0 is never a candidate (nobody signed in)");
Assert(HelperEnvironment.CandidateSessions(0, Array.Empty<(int, bool)>()).Count == 0, "a console session 0 is not used");

// the sessions that get the restart card: active with a user, the console first; a disconnected one waits for its user
Assert(HelperEnvironment.SignedOnSessions(1, new[] { (0, false, false), (1, true, true), (3, true, true), (2, false, true) }).SequenceEqual(new[] { 1, 3 }),
    "signed on: the console, then the second (RDP) user; not the disconnected session");
Assert(HelperEnvironment.SignedOnSessions(1, new[] { (1, true, false), (2, false, true) }).Count == 0,
    "the console at the sign-in screen and a disconnected session: nobody signed on");
Assert(HelperEnvironment.SignedOnSessions(1, new[] { (1, true, false), (4, true, true) }).SequenceEqual(new[] { 4 }),
    "nobody at the console: the RDP user");
Assert(HelperEnvironment.SignedOnSessions(0xFFFFFFFF, new[] { (0, true, true) }).Count == 0, "session 0 never");

Console.WriteLine(failures == 0 ? "All screen helper tests passed" : $"{failures} screen helper test(s) failed");
return failures == 0 ? 0 : 1;

void Assert(bool ok, string what)
{
    Console.WriteLine($"{(ok ? "ok  " : "FAIL")} {what}");
    if (!ok) failures++;
}
