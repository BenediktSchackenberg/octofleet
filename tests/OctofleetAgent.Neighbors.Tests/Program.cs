using System.Text.Json;
using OctofleetAgent.Service.Discovery;

// Self-contained checks: which neighbor-table entries the agent leaves out (container and virtual bridges).
var failures = 0;
void Assert(bool condition, string description)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")}  {description}");
    if (!condition) failures++;
}

var defaults = NeighborFilter.DefaultSkipInterfaces;
foreach (var name in new[] { "docker0", "br-0123456789ab", "veth1a2b3c", "virbr0", "cni0", "flannel.1", "cali12345",
                             "vEthernet (Default Switch)", "vEthernet (WSL (Hyper-V firewall))" })
    Assert(NeighborFilter.Skip(name, defaults), $"skipped by default: {name}");
foreach (var name in new[] { "Ethernet", "Ethernet 2", "Wi-Fi", "eth0", "ens192", "bridge0", "vEthernet (External)", "VETH0", "" })
    Assert(!NeighborFilter.Skip(name, defaults), $"kept by default: '{name}'");
Assert(!NeighborFilter.Skip(null, defaults), "an entry without an interface is kept");

using (var policy = JsonDocument.Parse("""{"enabled": true, "skipInterfaces": ["LAB-*", "Ethernet ?"]}"""))
{
    var patterns = NeighborFilter.Patterns(policy.RootElement);
    Assert(patterns.Count == 2, "the server's patterns replace the defaults");
    Assert(NeighborFilter.Skip("LAB-Switch", patterns), "a pattern of the admin: LAB-* matches LAB-Switch");
    Assert(!NeighborFilter.Skip("lab-switch", patterns), "case-sensitive, like interface names");
    Assert(NeighborFilter.Skip("Ethernet 3", patterns), "? matches one character");
    Assert(!NeighborFilter.Skip("docker0", patterns), "docker0 is kept when the admin's list leaves it out");
    Assert(!NeighborFilter.Skip("Ethernet 10", patterns), "? matches exactly one character");
}
using (var policy = JsonDocument.Parse("""{"enabled": true, "skipInterfaces": []}"""))
    Assert(NeighborFilter.Patterns(policy.RootElement).Count == 0, "an empty list skips nothing");
using (var policy = JsonDocument.Parse("""{"enabled": true}"""))
    Assert(NeighborFilter.Patterns(policy.RootElement).SequenceEqual(defaults), "an older server: the defaults");
// the report interval of the policy (Settings -> Discovery -> Discovery schedule), kept within 15 min and 24 h
foreach (var (answer, minutes, what) in new[] {
    ("""{"enabled": true, "reportMinutes": 30}""", 30, "the policy's interval"),
    ("""{"enabled": true}""", 60, "an older server: one hour"),
    ("""{"enabled": true, "reportMinutes": 5}""", 15, "below 15 minutes: 15"),
    ("""{"enabled": true, "reportMinutes": 100000}""", 1440, "above a day: a day"),
    ("""{"enabled": true, "reportMinutes": "30"}""", 60, "not a number: one hour"),
    ("""{"enabled": false, "reportMinutes": 240}""", 240, "also when this node does not report (the next check)") })
    using (var policy = JsonDocument.Parse(answer))
        Assert(NeighborFilter.ReportInterval(policy.RootElement) == TimeSpan.FromMinutes(minutes), $"report interval: {what}");
using (var policy = JsonDocument.Parse("""{"enabled": true, "skipInterfaces": ["a.b", "x[1]"]}"""))
{
    var patterns = NeighborFilter.Patterns(policy.RootElement);
    Assert(!NeighborFilter.Skip("aXb", patterns), "a dot in a pattern is a dot, not any character");
    Assert(NeighborFilter.Skip("x[1]", patterns), "brackets are plain characters");
}

Console.WriteLine(failures == 0 ? "All neighbor filter checks passed." : $"{failures} check(s) failed.");
return failures == 0 ? 0 : 1;
