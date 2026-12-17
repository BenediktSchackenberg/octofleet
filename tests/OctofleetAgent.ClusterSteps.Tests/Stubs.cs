namespace OctofleetAgent.Service;

/// <summary>The callers ClusterMembership.cs names (its restart guard); the restart code itself stays out of this project</summary>
public enum RestartCaller
{
    Coordinator,
    RebootJob,
    AfterJob,
    AfterInstallation,
    ClusterRun,
}
