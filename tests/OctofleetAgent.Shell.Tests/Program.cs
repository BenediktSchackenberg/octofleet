using System.Diagnostics;
using System.Text;
using OctofleetAgent.Service.Shell;

// Remote -> Shell: the shell runs in a pseudo console (ConPTY) where Windows has one, else with redirected
// streams as before. What runs on any platform: the messages from the page, the console size, the choice of
// the mode, UTF-8 output split between reads, long messages in several frames, and that ending the fallback
// shell ends every process it started.

var failures = 0;

// the mode
Assert(ShellProtocol.ChooseMode(true, 26100, "powershell") == ShellMode.PseudoConsole, "Windows 11 24H2, PowerShell: pseudo console");
Assert(ShellProtocol.ChooseMode(true, 17763, "cmd") == ShellMode.PseudoConsole, "Server 2019 / 1809 (17763), cmd: pseudo console");
Assert(ShellProtocol.ChooseMode(true, 17134, "powershell") == ShellMode.Redirected, "Windows 10 1803 (17134): redirected, no ConPTY there");
Assert(ShellProtocol.ChooseMode(true, 14393, null) == ShellMode.Redirected, "Server 2016: redirected");
Assert(ShellProtocol.ChooseMode(false, 0, "bash") == ShellMode.Redirected, "not Windows: redirected");
Assert(ShellProtocol.ChooseMode(true, 26100, "bash") == ShellMode.Redirected, "bash on Windows: redirected");
Assert(ShellProtocol.ChooseMode(true, 26100, "PowerShell ") == ShellMode.PseudoConsole, "the shell type is not case-sensitive");
Assert(ShellProtocol.CommandLine("nonsense") == ("powershell.exe", "-NoLogo -NoProfile -ExecutionPolicy Bypass"), "an unknown shell type gets PowerShell");
Assert(ShellProtocol.CommandLine("cmd") == ("cmd.exe", "/Q"), "cmd");

// messages from the page (through the server)
var input = ShellProtocol.Parse("{\"type\":\"input\",\"data\":\"'äöü ß'\\r\"}");
Assert(input is { Type: "input", Data: "'äöü ß'\r" }, "input with umlauts");
var resize = ShellProtocol.Parse("{\"type\":\"resize\",\"cols\":132,\"rows\":43}");
Assert(resize != null && ShellProtocol.ResizeTo(resize) == ((short)132, (short)43), "resize 132x43");
Assert(ShellProtocol.ResizeTo(ShellProtocol.Parse("{\"type\":\"resize\",\"cols\":100000,\"rows\":99999}")!) == ((short)500, (short)200), "a huge size is bounded (500x200)");
Assert(ShellProtocol.ResizeTo(ShellProtocol.Parse("{\"type\":\"resize\",\"cols\":0,\"rows\":40}")!) == null, "zero columns: ignored");
Assert(ShellProtocol.ResizeTo(ShellProtocol.Parse("{\"type\":\"resize\",\"cols\":-5,\"rows\":40}")!) == null, "negative: ignored");
Assert(ShellProtocol.ResizeTo(ShellProtocol.Parse("{\"type\":\"resize\",\"cols\":\"80\",\"rows\":24}")!) == null, "cols as text: ignored");
Assert(ShellProtocol.ResizeTo(ShellProtocol.Parse("{\"type\":\"resize\"}")!) == null, "no size: ignored");
Assert(ShellProtocol.ResizeTo(ShellProtocol.Parse("{\"type\":\"resize\",\"cols\":80.7,\"rows\":24}")!) == ((short)80, (short)24), "a fractional size is cut");
Assert(ShellProtocol.Parse("not json") == null, "not JSON: skipped");
Assert(ShellProtocol.Parse("[1,2]") == null, "not an object: skipped");
Assert(ShellProtocol.Parse("{\"data\":\"x\"}") == null, "no type: skipped");
Assert(ShellProtocol.Parse("{\"type\":5}") == null, "type not a string: skipped");
Assert(ShellProtocol.Parse("{\"type\":\"input\",\"data\":5}") is { Type: "input", Data: null }, "input data not a string: no input");
Assert(ShellProtocol.Parse("{\"type\":\"stop\"}") is { Type: "stop" }, "stop");

// a message in several websocket frames (a paste longer than one frame)
var paste = "{\"type\":\"input\",\"data\":\"" + new string('x', 50_000) + "\"}";
var bytes = Encoding.UTF8.GetBytes(paste);
var assembler = new MessageAssembler();
string? whole = null; var complete = false; var frames = 0;
for (var i = 0; i < bytes.Length; i += 16384)
{
    var n = Math.Min(16384, bytes.Length - i);
    whole = assembler.Add(bytes.AsSpan(i, n), i + n >= bytes.Length, out complete);
    frames++;
    Assert(complete == (i + n >= bytes.Length), $"frame {frames}: complete only at the end");
}
Assert(whole == paste && ShellProtocol.Parse(whole!)?.Data?.Length == 50_000, $"a 50 KB paste in {frames} frames is one message");
var small = new MessageAssembler(maxBytes: 100);
Assert(small.Add(new byte[80], false, out _) == null && small.Add(new byte[80], true, out complete) == null && complete, "a message over the limit is dropped");
Assert(small.Add(Encoding.UTF8.GetBytes("{\"type\":\"stop\"}"), true, out _) == "{\"type\":\"stop\"}", "... and the next one comes normally");

// UTF-8 output: a read can end in the middle of a character
var utf8 = Encoding.UTF8.GetBytes("'äöü ß' \u001b[32mgrün\u001b[0m");
var decoder = new Utf8Output();
var text = new StringBuilder();
foreach (var b in utf8)
    text.Append(decoder.Decode(new[] { b }, 1));   // one byte per read: every umlaut split
Assert(text.ToString() == "'äöü ß' \u001b[32mgrün\u001b[0m", "umlauts split between reads and ANSI colours come through unchanged");
Assert(!text.ToString().Contains('\uFFFD'), "no replacement characters");

// the fallback shell: output, input, and Dispose ends the shell and the processes it started
if (!OperatingSystem.IsWindows() && File.Exists("/bin/sh"))
{
    using (var shell = RedirectedShell.Start("/bin/sh", "", "/tmp"))
    {
        var output = new StringBuilder();
        var cts = new CancellationTokenSource(TimeSpan.FromSeconds(20));
        var pump = shell.PumpOutputAsync(s => { lock (output) output.Append(s); return Task.CompletedTask; }, cts.Token);
        await shell.WriteInputAsync("echo hello-$((40+2))\n", cts.Token);
        await shell.WriteInputAsync("sleep 300 & echo child=$!\n", cts.Token);
        int child = 0;
        for (var i = 0; i < 100 && child == 0; i++)
        {
            await Task.Delay(100);
            lock (output)
            {
                var m = System.Text.RegularExpressions.Regex.Match(output.ToString(), @"child=(\d+)");
                if (m.Success) child = int.Parse(m.Groups[1].Value);
            }
        }
        Assert(output.ToString().Contains("hello-42"), "the fallback shell runs input and returns output");
        Assert(child > 0 && Alive(child), $"the shell started a child process ({child})");
        var pid = shell.ProcessId;
        var sw = Stopwatch.StartNew();
        shell.Dispose();
        Assert(!Alive(pid), "Stop ends the shell");
        for (var i = 0; i < 50 && Alive(child); i++) await Task.Delay(100);
        Assert(!Alive(child), $"... and the process it started ({sw.ElapsedMilliseconds} ms) - nothing is left behind");
        shell.Dispose();   // twice is fine
        Assert(true, "Dispose twice does not throw");
    }

    // a stress note in code: 20 sessions started and stopped leave no process behind
    var before = Process.GetProcesses().Length;
    for (var i = 0; i < 20; i++)
    {
        var s = RedirectedShell.Start("/bin/sh", "", "/tmp");
        await s.WriteInputAsync("sleep 300 &\n", CancellationToken.None);
        await Task.Delay(20);
        s.Dispose();
    }
    await Task.Delay(300);
    var after = Process.GetProcesses().Length;
    Assert(after <= before + 1, $"20 start/stop cycles: {before} processes before, {after} after");
}

Console.WriteLine(failures == 0 ? "All shell tests passed" : $"{failures} shell test(s) failed");
return failures == 0 ? 0 : 1;

static bool Alive(int pid)
{
    try
    {
        using var p = Process.GetProcessById(pid);
        if (p.HasExited) return false;
        // a zombie (exited, not reaped) counts as gone
        var stat = File.Exists($"/proc/{pid}/stat") ? File.ReadAllText($"/proc/{pid}/stat") : "";
        return !stat.Contains(") Z ");
    }
    catch (ArgumentException) { return false; }
    catch (InvalidOperationException) { return false; }
}

void Assert(bool ok, string what)
{
    Console.WriteLine($"{(ok ? "ok  " : "FAIL")} {what}");
    if (!ok) failures++;
}
