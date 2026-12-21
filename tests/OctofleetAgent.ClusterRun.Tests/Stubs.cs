namespace OctofleetAgent.Service;

/// <summary>Only the name ClusterMembership.cs uses (ClusterRestartGuard.Decide's parameter); RestartReason.cs and every
/// restart helper stay out of this project on purpose</summary>
public enum RestartCaller
{
    Coordinator,
    ClusterRun,
}
