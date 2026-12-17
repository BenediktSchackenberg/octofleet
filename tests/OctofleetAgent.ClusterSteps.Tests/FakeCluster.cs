using OctofleetAgent.Service.Cluster;
using OctofleetAgent.Service.Cluster.Run;
using OctofleetAgent.Service.Cluster.Steps;

namespace OctofleetAgent.ClusterSteps.Tests;

/// <summary>A failover cluster in memory (invented names) that the fake actions change the way Windows would: a drain
/// pauses the node and moves its roles to their next preferred owner, storage maintenance takes a few reads to reach
/// all disks, a resume takes a read, a repair job finishes after some reads. Knobs make a step misbehave.</summary>
public sealed class FakeCluster : IClusterReader, IClusterActions
{
    public const string S2dId = "6f1c2a10-1111-4b2b-9c3d-0a1b2c3d4e5f";
    public const string FsId = "7a2d3b20-2222-4c3c-8d4e-1b2c3d4e5f60";

    public sealed class N { public string Name = ""; public int State; public int Drain; public int Disks = 6; public int Maintenance; }
    public sealed class R { public string Name = ""; public string Owner = ""; public List<string>? Preferred; public int Type = 111; public bool Core; public bool Stuck; }

    public string Id = S2dId;
    public string Name = "S2DCLU";
    public bool? S2d = true;
    public List<N> Nodes = new();
    public List<R> Roles = new();
    public int StorageJobs;           // unfinished repair jobs
    public int JobsFinishAfterReads;  // a repair runs this many reads after maintenance off / resume
    public int MaintenanceReads = 2;  // reads until all disks of a scale unit are in maintenance
    public bool MaintenanceStuck;     // some disks never reach maintenance
    public int ExitCode;              // the next command's exit code
    public string Local = "S2N2";
    public bool ReadFails;
    public readonly List<string> Commands = new();
    public int Reads;
    private int _pendingMaintenanceOn = -1;
    private string? _maintenanceNode;
    private int _jobsLeft = -1;

    public static FakeCluster ThreeNodeS2d() => new()
    {
        Nodes = { new N { Name = "S2N1" }, new N { Name = "S2N2" }, new N { Name = "S2N3" } },
        Roles =
        {
            new R { Name = "Cluster Group", Owner = "S2N1", Type = 1, Core = true },
            new R { Name = "VM1", Owner = "S2N2", Preferred = new() { "S2N2", "S2N3" } },
            new R { Name = "VM2", Owner = "S2N1", Preferred = new() { "S2N1", "S2N2" } },
            new R { Name = "VM3", Owner = "S2N3", Preferred = new() { "S2N1", "S2N3" } },
        },
    };

    /// <summary>2 nodes, no S2D; the file server role prefers node 1 (backups run there)</summary>
    public static FakeCluster FileServer() => new()
    {
        Id = FsId, Name = "FSCLU", S2d = false, Local = "FSN1",
        Nodes = { new N { Name = "FSN1", Disks = 0 }, new N { Name = "FSN2", Disks = 0 } },
        Roles =
        {
            new R { Name = "Cluster Group", Owner = "FSN2", Type = 1, Core = true },
            new R { Name = "FS-DATA", Owner = "FSN1", Preferred = new() { "FSN1", "FSN2" }, Type = 100 },
        },
    };

    public N Node(string name) => Nodes.Single(n => n.Name == name);

    /// <summary>A storage repair that runs for this many more reads</summary>
    public void StartRepair(int reads)
    {
        StorageJobs = 1;
        _jobsLeft = reads;
    }

    public ClusterReadResult Read()
    {
        Reads++;
        if (ReadFails)
            return new ClusterReadResult(null, Local, "WMI timed out", 5, 1);
        // time passes with each read
        if (_pendingMaintenanceOn > 0 && --_pendingMaintenanceOn == 0 && _maintenanceNode != null)
        {
            var n = Node(_maintenanceNode);
            n.Maintenance = MaintenanceStuck ? n.Disks - 1 : n.Disks;
        }
        if (_jobsLeft > 0 && --_jobsLeft == 0)
            StorageJobs = 0;
        var states = new Dictionary<int, string> { [0] = "Up", [1] = "Down", [2] = "Paused", [3] = "Joining" };
        var drains = new Dictionary<int, string> { [0] = "Not initiated", [1] = "In progress", [2] = "Completed", [3] = "Failed" };
        var snapshot = new ClusterSnapshot(Id, Name, S2d,
            SnapshotPart<ClusterNodeItem>.Of(Nodes.Select(n => new ClusterNodeItem(n.Name, null, n.State, states[n.State], n.Drain, drains[n.Drain], null)).ToArray()),
            SnapshotPart<ClusterRoleItem>.Of(Roles.Select(r => new ClusterRoleItem(r.Name, null, r.Type, r.Type == 111 ? "Virtual machine" : "Other",
                r.Core, 0, "Online", r.Owner, r.Preferred?.ToList(), true, null, null, 2000, new(), new())).ToArray()),
            S2d == true ? SnapshotPart<VirtualDiskItem>.Of(new VirtualDiskItem("Volume1", StorageJobs > 0 ? 1 : 0, StorageJobs > 0 ? "Warning" : "Healthy",
                new() { StorageJobs > 0 ? "Degraded" : "OK" }, "Mirror", null, null)) : null,
            S2d == true ? SnapshotPart<StoragePoolItem>.Of(new StoragePoolItem("pool", 0, "Healthy", new() { "OK" }, false, null, null)) : null,
            S2d == true ? SnapshotPart<StorageNodeDisks>.Of(Nodes.Select(n => new StorageNodeDisks(n.Name, n.Disks, n.Disks - n.Maintenance, n.Maintenance, 0, 0, n.Maintenance, new())).ToArray()) : null,
            S2d == true ? SnapshotPart<StorageJobItem>.Of(Enumerable.Range(0, StorageJobs).Select(i => new StorageJobItem($"Repair{i}", 2, "Running", true, 40, null, null)).ToArray()) : null);
        return new ClusterReadResult(snapshot, Local, null, 640, 20, "2026-12-17T08:00:00Z");
    }

    public ActionResult Run(string command, TimeSpan timeout, CancellationToken ct)
    {
        Commands.Add(command);
        if (ExitCode != 0)
            return new ActionResult(ExitCode, "", "Suspend-ClusterNode : The cluster node is not in a state to do this", 30);
        string Arg(string name) => command.Split($"-{name} '")[1].Split('\'')[0];
        if (command.StartsWith("Suspend-ClusterNode"))
        {
            var node = Node(Arg("Name"));
            node.State = 2;
            node.Drain = 2;
            foreach (var role in Roles.Where(r => r.Owner == node.Name && !r.Stuck))
                role.Owner = role.Preferred?.FirstOrDefault(p => p != node.Name && Node(p).State == 0)
                             ?? Nodes.First(n => n.Name != node.Name && n.State == 0).Name;
            if (Roles.Any(r => r.Owner == node.Name && r.Stuck && !r.Core))
                node.Drain = 3;
        }
        else if (command.Contains("Enable-StorageMaintenanceMode"))
        {
            _maintenanceNode = command.Split("-eq '")[1].Split('\'')[0];
            _pendingMaintenanceOn = MaintenanceReads;
        }
        else if (command.Contains("Disable-StorageMaintenanceMode"))
        {
            Node(command.Split("-eq '")[1].Split('\'')[0]).Maintenance = 0;
            if (JobsFinishAfterReads > 0)
            {
                StorageJobs = 1;
                _jobsLeft = JobsFinishAfterReads;
            }
        }
        else if (command.StartsWith("Resume-ClusterNode"))
        {
            var node = Node(Arg("Name"));
            node.State = 0;
            node.Drain = 0;
            if (command.Contains("-Failback Immediate"))
                foreach (var role in Roles.Where(r => !r.Core && r.Preferred?.FirstOrDefault() == node.Name))
                    role.Owner = node.Name;
        }
        else
            foreach (var line in command.Split('\n'))
                Roles.Single(r => r.Name == line.Split("-Name '")[1].Split('\'')[0]).Owner = line.Split("-Node '")[1].Split('\'')[0];
        return new ActionResult(0, "", null, 50);
    }
}
