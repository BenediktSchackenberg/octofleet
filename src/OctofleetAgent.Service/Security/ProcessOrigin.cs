namespace OctofleetAgent.Service.Security;

/// <summary>Where a process event came from, as the metadata the server keeps with it - no Windows API here,
/// so the rules can be tested anywhere.
/// - A start taken from the Windows Security log carries its event ID (4688) and the log, so the Events
///   page shows it in the Event ID column and can filter by it.
/// - A process the agent started (its inventory runs about 20 short PowerShell processes within a second),
///   or one started by such a process, says so ("started_by"), so it is not taken for someone's activity.</summary>
public static class ProcessOrigin
{
    public const string Agent = "Octofleet agent";
    public const int ProcessCreationEventId = 4688;

    /// <summary>True when the parent is the agent itself or a process the agent started (and still runs)</summary>
    public static bool StartedByAgent(int parentPid, int agentPid, Func<int, bool> parentStartedByAgent) =>
        parentPid > 0 && (parentPid == agentPid || parentStartedByAgent(parentPid));

    /// <summary>The event's metadata: the Security log's event ID when it came from there, and who started it</summary>
    public static Dictionary<string, object?> Metadata(int? eventId, bool byAgent)
    {
        var metadata = new Dictionary<string, object?>();
        if (eventId is { } id)
        {
            metadata["event_id"] = id;
            metadata["log"] = "Security";
        }
        if (byAgent) metadata["started_by"] = Agent;
        return metadata;
    }
}
