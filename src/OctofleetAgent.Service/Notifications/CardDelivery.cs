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
    // session -> the change that woke the coordinator for it (signed on, reconnected, unlocked) and when: the card it
    // brings is logged with it (TakeTrigger), a change that brings nothing is dropped unlogged (DropTriggers)
    private readonly Dictionary<int, (SessionEvents.Kind Kind, DateTimeOffset At)> _triggers = new();

    /// <summary>How long a session change waits for its session to be seen signed on (logon: Windows needs a few
    /// seconds to give the session its desktop)</summary>
    public static readonly TimeSpan TriggerMaxAge = TimeSpan.FromMinutes(2);

    /// <summary>A new plan (or none): no session has seen a card of it</summary>
    public void Reset()
    {
        _shown.Clear();
        _failed.Clear();
        _nobodyLogged = -1;
        _deliveredStage = -1;
        _reported = null;
        _triggers.Clear();
    }

    /// <summary>A signed-on, reconnected or unlocked session woke the coordinator: if its card goes out now, the log
    /// says why (TakeTrigger). The first change counts: a Remote Desktop reconnect raises connect and then unlock, and
    /// the connect is what brings the card</summary>
    public void Woke(int session, SessionEvents.Kind kind, DateTimeOffset at)
    {
        if (!_triggers.TryGetValue(session, out var first) || at - first.At > TriggerMaxAge)
            _triggers[session] = (kind, at);
    }

    /// <summary>The change that brought this session's card (and forgets it), null when none did or it is too old.
    /// Taken before the card is sent: the line comes before the helper starts, and a change during the send (the
    /// unlock after a reconnect) finds the card delivered and is dropped unlogged</summary>
    public SessionEvents.Kind? TakeTrigger(int session, DateTimeOffset now)
    {
        if (!_triggers.Remove(session, out var trigger))
            return null;
        return now - trigger.At <= TriggerMaxAge ? trigger.Kind : null;
    }

    /// <summary>After a pass that sent no card to these signed-on sessions (they had it): their change brought
    /// nothing and is forgotten unlogged, like one too old; a session not seen signed on yet keeps it a while</summary>
    public void DropTriggers(IEnumerable<int> signedOnWithoutCard, DateTimeOffset now)
    {
        foreach (var session in signedOnWithoutCard)
            _triggers.Remove(session);
        foreach (var (session, trigger) in _triggers.ToList())
            if (now - trigger.At > TriggerMaxAge)
                _triggers.Remove(session);
    }

    /// <summary>
    /// Why no session got the card, for the log: "nobody signed on" only when no user has a session at all; a user
    /// whose Remote Desktop session is disconnected gets it on reconnecting.
    /// </summary>
    public static string NoCardReason(IReadOnlyList<int> disconnectedUserSessions) => disconnectedUserSessions.Count switch
    {
        0 => "nobody signed on; it is shown when a user signs on",
        1 => $"the signed-on user's session is disconnected (session {disconnectedUserSessions[0]}); it is shown when the user reconnects or signs on",
        _ => $"the signed-on users' sessions are disconnected (sessions {string.Join(", ", disconnectedUserSessions)}); it is shown when a user reconnects or signs on",
    };

    /// <summary>The stage's name in the log: notice, reminder, countdown</summary>
    public static string StageName(int stage) => ((RestartPlan.Stages)stage).ToString().ToLowerInvariant();

    /// <summary>
    /// Which card a session change brings, for its log line: "first shown, restart in 59 min" when this session has
    /// not seen a card of this restart yet (the stage's name would mislead: the user never saw the earlier one),
    /// "stage reminder" when it got an earlier card. Call before Delivered.
    /// </summary>
    public string CardLabel(int session, int stage, DateTimeOffset now, DateTimeOffset restartAt) =>
        _shown.ContainsKey(session) && !_failed.Contains(session)
            ? $"stage {StageName(stage)}"
            : $"first shown, restart in {MinutesLeft(restartAt - now)}";

    /// <summary>"59 min", "1 h 14 min", "2 days 3 h" (like the Linux agent's line), "under 1 min" in the last one</summary>
    private static string MinutesLeft(TimeSpan left)
    {
        var minutes = (int)Math.Floor(left.TotalMinutes);
        if (minutes < 1)
            return "under 1 min";
        int d = minutes / 1440, h = minutes % 1440 / 60, m = minutes % 60;
        var days = d == 1 ? "1 day" : $"{d} days";
        return d > 0 ? (h > 0 ? $"{days} {h} h" : days)
            : h > 0 ? (m > 0 ? $"{h} h {m} min" : $"{h} h")
            : $"{m} min";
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
