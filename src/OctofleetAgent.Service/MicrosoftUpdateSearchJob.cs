using System.Runtime.InteropServices;

namespace OctofleetAgent.Service;

/// <summary>The time limit of one Microsoft Update search: <see cref="TimeLimit"/> fires when it is reached (or
/// the agent stops); the search is then cancelled (ISearchJob.RequestAbort) and given <see cref="Grace"/> to
/// stop</summary>
public sealed record SearchControl(CancellationToken TimeLimit, TimeSpan Limit, TimeSpan Grace, TimeSpan Poll)
{
    /// <summary>How long a cancelled search may take to stop before it is left to end in the background</summary>
    public static readonly TimeSpan DefaultGrace = TimeSpan.FromSeconds(30);
    /// <summary>How often ISearchJob.IsCompleted is read</summary>
    public static readonly TimeSpan DefaultPoll = TimeSpan.FromMilliseconds(250);

    /// <summary>No time limit (the search runs until it ends)</summary>
    public static SearchControl None { get; } = new(CancellationToken.None, Timeout.InfiniteTimeSpan, DefaultGrace, DefaultPoll);
}

/// <summary>How a Microsoft Update search ended</summary>
public sealed class SearchRun
{
    /// <summary>ISearchResult (EndSearch), null when it was cancelled or EndSearch threw after the abort</summary>
    public object? Result { get; set; }
    /// <summary>The time limit was reached: RequestAbort was called</summary>
    public bool Aborted { get; set; }
    /// <summary>When RequestAbort was called, seconds after the search started</summary>
    public double AbortedAfterSeconds { get; set; }
    /// <summary>The cancelled search stopped within the grace period (false: it ended later, in the background)</summary>
    public bool StoppedInGrace { get; set; } = true;
    /// <summary>The search ran synchronously (BeginSearch not usable): it could not be cancelled</summary>
    public bool Synchronous { get; set; }
    public double DurationSeconds { get; set; }

    /// <summary>The job output's text for a cancelled search</summary>
    public string CancelledText(TimeSpan limit) =>
        $"The Microsoft Update search did not finish within {Math.Round(limit.TotalSeconds)} s (the job's time limit) and was cancelled after {Math.Round(AbortedAfterSeconds)} s"
        + (StoppedInGrace ? "" : $"; it did not stop within the grace period and ended after {Math.Round(DurationSeconds)} s");
}

/// <summary>
/// A Microsoft Update search that its time limit can cancel: IUpdateSearcher.BeginSearch, then ISearchJob.IsCompleted
/// is read every <see cref="SearchControl.Poll"/> (the completion callback only wakes the wait early); at the time
/// limit ISearchJob.RequestAbort, then up to <see cref="SearchControl.Grace"/> for it to stop. EndSearch and
/// ISearchJob.CleanUp only once the job is completed (CleanUp waits for the operation otherwise). A search whose
/// abort does not complete within the grace period is waited for until it ends - the caller keeps
/// <see cref="MicrosoftUpdateGuard"/> and removes a service it registered only then.
/// When BeginSearch refuses the callback argument, it is tried without one; when that is refused too, the search
/// runs synchronously (IUpdateSearcher.Search, not cancellable - the round-5 behaviour).
/// COM objects as <c>dynamic</c> (plain .NET fakes in the tests), so this file is Windows-free.
/// </summary>
public static class MicrosoftUpdateSearchJob
{
    /// <summary>OperationResultCode orcAborted</summary>
    public const int OrcAborted = 5;

    /// <summary>Runs the search of <paramref name="searcher"/> with <paramref name="criteria"/> under
    /// <paramref name="control"/>. Throws what EndSearch / Search throw, unless the search was cancelled (then
    /// <see cref="SearchRun.Aborted"/> and no result).</summary>
    public static SearchRun Run(object searcher, string criteria, SearchControl control, Action<string>? log = null)
    {
        var clock = System.Diagnostics.Stopwatch.StartNew();
        var run = new SearchRun();
        dynamic s = searcher;
        var completed = new SearchCompletedCallback();
        object? job = Begin(s, criteria, completed, log);
        if (job == null)
        {
            run.Synchronous = true;
            run.Result = (object)s.Search(criteria);
            run.DurationSeconds = Math.Round(clock.Elapsed.TotalSeconds, 1);
            return run;
        }
        dynamic j = job;
        try
        {
            TimeSpan? abortedAt = null;
            bool lateLogged = false;
            while (!IsCompleted(j))
            {
                if (abortedAt == null && control.TimeLimit.IsCancellationRequested)
                {
                    abortedAt = clock.Elapsed;
                    run.Aborted = true;
                    run.AbortedAfterSeconds = Math.Round(abortedAt.Value.TotalSeconds, 1);
                    log?.Invoke($"Microsoft Update search: time limit reached after {run.AbortedAfterSeconds} s, cancelling it (RequestAbort)");
                    try { j.RequestAbort(); }
                    catch (Exception ex) { log?.Invoke($"Microsoft Update search: RequestAbort failed: {ex.Message}"); }
                }
                if (abortedAt != null && !lateLogged && clock.Elapsed - abortedAt.Value > control.Grace)
                {
                    lateLogged = true;
                    run.StoppedInGrace = false;
                    log?.Invoke($"Microsoft Update search: did not stop within {Math.Round(control.Grace.TotalSeconds)} s of the cancellation; waiting for it to end");
                }
                completed.Wait(control.Poll);
            }
            run.DurationSeconds = Math.Round(clock.Elapsed.TotalSeconds, 1);
            try
            {
                object result = s.EndSearch(job);
                if (run.Aborted && ResultCode(result) is int code && code != 2 && code != 3) return run; // orcAborted or another failure
                run.Result = result;
                if (run.Aborted) log?.Invoke("Microsoft Update search: finished although it was cancelled");
            }
            catch (Exception ex) when (run.Aborted)
            {
                log?.Invoke($"Microsoft Update search cancelled: EndSearch 0x{ex.HResult:X8}: {ex.Message}");
            }
            return run;
        }
        finally
        {
            // only a completed job: CleanUp waits for one that still runs
            try { if (IsCompleted(j)) j.CleanUp(); }
            catch (Exception ex) { log?.Invoke($"Microsoft Update search: CleanUp failed: {ex.Message}"); }
            if (Marshal.IsComObject(job)) try { Marshal.ReleaseComObject(job); } catch { /* released with the thread */ }
        }
    }

    /// <summary>BeginSearch with the callback, else without one; null when neither is accepted (search synchronously)</summary>
    private static object? Begin(dynamic searcher, string criteria, SearchCompletedCallback completed, Action<string>? log)
    {
        try { return (object)searcher.BeginSearch(criteria, completed, null); }
        catch (Exception ex) when (ArgumentRefused(ex))
        {
            log?.Invoke($"Microsoft Update search: BeginSearch refused the completion callback (0x{ex.HResult:X8}), trying without one");
        }
        try { return (object)searcher.BeginSearch(criteria, null, null); }
        catch (Exception ex) when (ArgumentRefused(ex))
        {
            log?.Invoke($"Microsoft Update search: BeginSearch not usable (0x{ex.HResult:X8}): searching synchronously, the time limit cannot cancel it");
            return null;
        }
    }

    /// <summary>The call's arguments were refused (not a Windows Update error): E_INVALIDARG, E_POINTER,
    /// E_NOINTERFACE, DISP_E_TYPEMISMATCH, or a marshalling error</summary>
    public static bool ArgumentRefused(Exception ex) =>
        ex is InvalidCastException or ArgumentException or NotSupportedException
        || unchecked((uint)ex.HResult) is 0x80070057 or 0x80004003 or 0x80004002 or 0x80020005;

    private static bool IsCompleted(dynamic job) => (bool)job.IsCompleted;

    private static int? ResultCode(object result)
    {
        try { return (int)((dynamic)result).ResultCode; }
        catch { return null; }
    }
}

/// <summary>ISearchCompletedCallback (wuapi.h): WUA calls it when an asynchronous search is complete</summary>
[ComImport, Guid("88AEE058-D4B0-4725-A2F1-814A67AE964C"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface ISearchCompletedCallback
{
    void Invoke([MarshalAs(UnmanagedType.IUnknown)] object searchJob, [MarshalAs(UnmanagedType.IUnknown)] object callbackArgs);
}

/// <summary>The completion callback passed to BeginSearch: it only wakes the wait (completion is read from
/// ISearchJob.IsCompleted)</summary>
[ComVisible(true), ClassInterface(ClassInterfaceType.None)]
public sealed class SearchCompletedCallback : ISearchCompletedCallback
{
    private readonly ManualResetEventSlim _done = new(false);
    public void Invoke(object searchJob, object callbackArgs) => _done.Set();
    /// <summary>Waits until the callback came or <paramref name="timeout"/> passed (after the callback: the
    /// poll interval, until IsCompleted says so too)</summary>
    public void Wait(TimeSpan timeout)
    {
        if (_done.IsSet) Thread.Sleep(timeout);
        else _done.Wait(timeout);
    }
}
