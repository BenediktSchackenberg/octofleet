namespace OctofleetAgent.Service.Notifications;

/// <summary>
/// Which signed-on session got which card of the planned restart (RestartPlan.Stages: the first card, the reminder,
/// the final countdown). Each session gets each stage's card once - also a user who signs on, reconnects to a
/// disconnected session or unlocks after the card went out: the card comes then, not only at the next stage
/// (ConfigMgr <i>Computer restart</i>: the notification is shown at logon). A second user (another Remote Desktop
/// session) gets the card too. A card that could not be delivered to a signed-on session (no helper, the pipe
/// failed) is tried again at the next session event of that session or at the next stage - never in a loop.
/// Postpones count per plan, not per session (RestartPlan). Pure logic, tested off Windows; RestartCoordinator
/// holds one per plan under its lock.
/// </summary>
public sealed class CardDelivery
{
    // session -> the stage whose card it got (or that was tried there)
    private readonly Dictionary<int, int> _shown = new();
    // tried at that stage, not delivered: again after a session event (signed on, reconnected, unlocked)
    private readonly HashSet<int> _failed = new();
    // the stage "nobody signed on" was logged for
    private int _nobodyLogged = -1;
    // the highest stage whose card reached a user (-1: none yet); a user signing off later does not undo it
    private int _deliveredStage = -1;
    // the notice state last reported to the server (NoticeChanged)
    private string? _reported;

    /// <summary>A new plan (or none): no session has seen a card of it</summary>
    public void Reset()
    {
        _shown.Clear();
        _failed.Clear();
        _nobodyLogged = -1;
        _deliveredStage = -1;
        _reported = null;
    }

    /// <summary>The signed-on sessions that still need the card of this stage, in the given order</summary>
    public IReadOnlyList<int> Due(int stage, IEnumerable<int> signedOn) =>
        signedOn.Distinct().Where(s => !_shown.TryGetValue(s, out var shown) || shown < stage).ToList();

    public void Delivered(int session, int stage)
    {
        _shown[session] = stage;
        _failed.Remove(session);
        _deliveredStage = Math.Max(_deliveredStage, stage);
    }

    public void NotDelivered(int session, int stage)
    {
        _shown[session] = stage;
        _failed.Add(session);
    }

    /// <summary>The session's user signed on, reconnected or unlocked: a card it did not get comes now</summary>
    public void SessionBack(int session)
    {
        if (_failed.Remove(session))
            _shown.Remove(session);
    }

    /// <summary>The user signed off (the next user of this session ID is someone else), or the card of this session
    /// was taken for another question (screen sharing consent): it gets the card again</summary>
    public void Forget(int session)
    {
        _shown.Remove(session);
        _failed.Remove(session);
    }

    /// <summary>The plan changed by an answer (postpone, restart later myself): the cards closed or show the new plan;
    /// each session that had one gets the next card at the next stage</summary>
    public void AllAt(int stage)
    {
        var anyDelivered = _shown.Keys.Any(s => !_failed.Contains(s));
        foreach (var session in _shown.Keys.ToList())
            _shown[session] = stage;
        // the answer came from a user who saw the card: the new plan counts as shown
        _deliveredStage = anyDelivered ? stage : -1;
    }

    /// <summary>
    /// Whether this stage's card reached a user, for the server's node page: shown, or why not yet - nobody signed on,
    /// only disconnected sessions (their user gets it on reconnecting), or the helper failed in the signed-on sessions.
    /// </summary>
    public string NoticeState(int stage, int signedOn, bool disconnectedUser) =>
        _deliveredStage >= stage ? "shown"
        : signedOn == 0 ? (disconnectedUser ? "disconnected_only" : "nobody_signed_on")
        : "helper_failed";

    /// <summary>True when the state differs from the one last reported (a new stage shown counts as a change; a stage
    /// that still reaches nobody does not): the agent reports only changes, never per wake</summary>
    public bool NoticeChanged(string state, int stage)
    {
        var key = state == "shown" ? $"shown:{stage}" : state;
        if (key == _reported)
            return false;
        _reported = key;
        return true;
    }

    /// <summary>True once per stage: "nobody signed on" is logged once, not at each wake</summary>
    public bool FirstNobody(int stage)
    {
        if (_nobodyLogged == stage)
            return false;
        _nobodyLogged = stage;
        return true;
    }
}
