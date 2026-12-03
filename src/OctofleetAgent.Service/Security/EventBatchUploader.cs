using System.Net;
using System.Net.Sockets;
using System.Text.Json;
using System.Text.Json.Serialization;
using Microsoft.Extensions.Logging;

namespace OctofleetAgent.Service;

/// <summary>
/// Sends a security collector's events to the server in batches and decides what happens to a batch the
/// server does not take. Before, a batch answered with 5xx stayed at the head of the queue and was sent
/// again every 5 s, forever - one event the server could not store blocked all events behind it.
///
/// - Transport errors (no connection, timeout) and "busy" answers (429, 502, 503, 504, 408): the batch is
///   kept and sent again without limit, with a growing pause (5 s doubling up to 5 min).
/// - Any other refusal (500, 400, 413, 422, ...): the same batch is sent again at most
///   <see cref="MaxRetries"/> times (after 5, 10, 20 s), then split into halves, each half is sent once
///   and split again when refused, and a single event the server still refuses is dropped - counted in
///   <see cref="Dropped"/> (the health report's drop count) and logged once (then at most hourly).
/// - Strings are sent without NUL characters (PostgreSQL text cannot store them).
/// The order of the events is kept. Not thread-safe: one flush loop per collector calls it.
/// </summary>
public sealed class EventBatchUploader
{
    public const int MaxRetries = 3;
    private static readonly TimeSpan RetryDelay = TimeSpan.FromSeconds(5);
    private static readonly TimeSpan MaxTransportDelay = TimeSpan.FromMinutes(5);
    /// <summary>Requests per flush while a refused batch is being split</summary>
    private const int MaxSendsPerFlush = 16;

    private readonly ILogger _logger;
    private readonly string _what;
    private readonly int _maxBatch;
    private readonly Func<DateTime> _now;
    private readonly Action<Exception>? _onTransportProblem;
    private readonly Action? _onSuccess;
    private readonly LinkedList<Batch> _pending = new();
    private DateTime _notBefore = DateTime.MinValue;
    private int _transportFailures;
    private long _dropped;
    private long _droppedSinceLog;
    private DateTime? _lastDropLog;

    private sealed class Batch
    {
        public Batch(List<object> items, bool part) { Items = items; Part = part; }
        public List<object> Items { get; }
        /// <summary>A half of a refused batch: sent once, split again when refused</summary>
        public bool Part { get; }
        public int Refusals { get; set; }
    }

    /// <summary>JSON options of the uploads: strings without NUL characters</summary>
    public static readonly JsonSerializerOptions JsonOptions = new() { Converters = { new NoNulStringConverter() } };

    public EventBatchUploader(ILogger logger, string what, int maxBatch,
        Action<Exception>? onTransportProblem = null, Action? onSuccess = null, Func<DateTime>? now = null)
    {
        _logger = logger;
        _what = what;
        _maxBatch = Math.Max(1, maxBatch);
        _onTransportProblem = onTransportProblem;
        _onSuccess = onSuccess;
        _now = now ?? (() => DateTime.UtcNow);
    }

    /// <summary>Events waiting to be sent again (a kept batch or the parts of a split one)</summary>
    public bool HasPending => _pending.Count > 0;

    /// <summary>Events in kept batches</summary>
    public int PendingCount => _pending.Sum(b => b.Items.Count);

    /// <summary>Events dropped because the server refused them even one by one (since the start)</summary>
    public long Dropped => Interlocked.Read(ref _dropped);

    /// <summary>When the next request may go out (after a refusal or a transport error)</summary>
    public DateTime NotBefore => _notBefore;

    public static string Serialize(IReadOnlyList<object> events) =>
        JsonSerializer.Serialize(new { events }, JsonOptions);

    /// <summary>
    /// Sends the kept batch, or a new one from <paramref name="take"/> (called with the batch size).
    /// <paramref name="post"/> sends the JSON body and returns the answer's status code; it throws on a
    /// transport error.
    /// </summary>
    public async Task FlushAsync(Func<int, List<object>> take, Func<string, Task<HttpStatusCode>> post)
    {
        if (_now() < _notBefore) return;
        if (_pending.Count == 0)
        {
            var items = take(_maxBatch);
            if (items.Count == 0) return;
            _pending.AddFirst(new Batch(items, part: false));
        }

        for (var sends = 0; sends < MaxSendsPerFlush && _pending.First is { } head; sends++)
        {
            var batch = head.Value;
            HttpStatusCode status;
            try
            {
                status = await post(Serialize(batch.Items)).ConfigureAwait(false);
            }
            catch (Exception ex) when (IsTransport(ex))
            {
                TransportProblem(ex);
                return;
            }
            catch (Exception ex)
            {
                // e.g. an event that cannot be serialised: the agent's own problem, handled like a refusal
                _logger.LogDebug("{What}: batch of {Count} not sent: {Error}", _what, batch.Items.Count, ex.Message);
                status = 0;
            }

            if ((int)status >= 200 && (int)status < 300)
            {
                _pending.RemoveFirst();
                _transportFailures = 0;
                _notBefore = DateTime.MinValue;
                _onSuccess?.Invoke();
                if (!batch.Part) return;   // a whole batch per flush, as before
                continue;                  // the next part of a split batch at once
            }
            if (IsBusy(status))
            {
                TransportProblem(new HttpRequestException($"HTTP {(int)status} {status}", null, status));
                return;
            }

            // Refused
            batch.Refusals++;
            if (!batch.Part && batch.Refusals <= MaxRetries)
            {
                _notBefore = _now() + TimeSpan.FromTicks(RetryDelay.Ticks << (batch.Refusals - 1));
                _logger.LogDebug("{What}: batch of {Count} refused (HTTP {Status}), attempt {Attempt} of {Max}",
                    _what, batch.Items.Count, (int)status, batch.Refusals, MaxRetries + 1);
                return;
            }
            _pending.RemoveFirst();
            if (batch.Items.Count > 1)
            {
                var half = batch.Items.Count / 2;
                _pending.AddFirst(new Batch(batch.Items.GetRange(half, batch.Items.Count - half), part: true));
                _pending.AddFirst(new Batch(batch.Items.GetRange(0, half), part: true));
            }
            else
            {
                Drop(batch.Items.Count, status);
            }
        }
    }

    private void Drop(int count, HttpStatusCode status)
    {
        Interlocked.Add(ref _dropped, count);
        _droppedSinceLog += count;
        var now = _now();
        if (_lastDropLog is null || now - _lastDropLog.Value >= TimeSpan.FromHours(1))
        {
            _logger.LogWarning(_lastDropLog is null
                    ? "{What}: the server refused {Count} event(s) even when sent alone (HTTP {Status}) - dropped and counted in the health report; further drops are logged at most once an hour"
                    : "{What}: {Count} more event(s) refused by the server and dropped (last HTTP {Status})",
                _what, _droppedSinceLog, (int)status);
            _lastDropLog = now;
            _droppedSinceLog = 0;
        }
    }

    private void TransportProblem(Exception ex)
    {
        _transportFailures++;
        var factor = Math.Pow(2, Math.Min(_transportFailures - 1, 10));
        _notBefore = _now() + TimeSpan.FromMilliseconds(Math.Min(RetryDelay.TotalMilliseconds * factor, MaxTransportDelay.TotalMilliseconds));
        _onTransportProblem?.Invoke(ex);
    }

    /// <summary>The server is busy or not reachable behind a proxy: try again later, without limit</summary>
    public static bool IsBusy(HttpStatusCode status) => status is HttpStatusCode.TooManyRequests or HttpStatusCode.ServiceUnavailable
        or HttpStatusCode.BadGateway or HttpStatusCode.GatewayTimeout or HttpStatusCode.RequestTimeout;

    /// <summary>No answer from the server (connection, timeout)</summary>
    public static bool IsTransport(Exception ex) => ex switch
    {
        TaskCanceledException => true,
        HttpRequestException h => h.StatusCode is null || IsBusy(h.StatusCode.Value),
        IOException or SocketException => true,
        _ => false,
    };

    /// <summary>Writes strings without NUL characters</summary>
    private sealed class NoNulStringConverter : JsonConverter<string>
    {
        public override string? Read(ref Utf8JsonReader reader, Type typeToConvert, JsonSerializerOptions options) => reader.GetString();

        public override void Write(Utf8JsonWriter writer, string value, JsonSerializerOptions options) =>
            writer.WriteStringValue(value.Contains('\0') ? value.Replace("\0", "") : value);
    }
}
