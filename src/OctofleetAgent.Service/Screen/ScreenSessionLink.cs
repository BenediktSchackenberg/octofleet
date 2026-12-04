using System;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Threading.Tasks;

namespace OctofleetAgent.Service.Screen;

/// <summary>
/// The agent's side of a screen session's WebSocket besides sending frames.
/// A ClientWebSocket answers the server's pings only while a ReceiveAsync is running, so the agent
/// must keep reading for the whole session - otherwise the server closes the socket after its
/// ping timeout (40 s with uvicorn's defaults) - and reading is also how it hears the server's stop.
/// </summary>
public static class ScreenSessionLink
{
    /// <summary>Largest server message the agent reads (they are small JSON: config, stop).</summary>
    public const int MaxMessageBytes = 64 * 1024;

    /// <summary>
    /// Reads until the session ends and says why: "closed" (the server closed the socket),
    /// "stop" (the server sent {"type":"stop"}), "cancelled" or "error: ...". Never throws.
    /// Oversized or malformed messages are skipped.
    /// </summary>
    public static async Task<string> ReceiveUntilEndAsync(WebSocket ws, CancellationToken cancellationToken)
    {
        var buffer = new byte[8 * 1024];
        var message = new System.IO.MemoryStream();
        var tooLarge = false;
        try
        {
            while (!cancellationToken.IsCancellationRequested)
            {
                var result = await ws.ReceiveAsync(new ArraySegment<byte>(buffer), cancellationToken);
                if (result.MessageType == WebSocketMessageType.Close)
                    return "closed";
                if (!tooLarge)
                {
                    if (message.Length + result.Count > MaxMessageBytes)
                        tooLarge = true;
                    else
                        message.Write(buffer, 0, result.Count);
                }
                if (!result.EndOfMessage)
                    continue;
                var skip = tooLarge || result.MessageType != WebSocketMessageType.Text;
                var text = skip ? "" : Encoding.UTF8.GetString(message.GetBuffer(), 0, (int)message.Length);
                message.SetLength(0);
                tooLarge = false;
                if (!skip && IsStop(text))
                    return "stop";
            }
            return "cancelled";
        }
        catch (OperationCanceledException)
        {
            return "cancelled";
        }
        catch (Exception ex)
        {
            return "error: " + ex.Message;
        }
    }

    /// <summary>True for {"type":"stop"} and {"type":"closed"}.</summary>
    public static bool IsStop(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            return doc.RootElement.ValueKind == JsonValueKind.Object
                && doc.RootElement.TryGetProperty("type", out var type)
                && type.ValueKind == JsonValueKind.String
                && type.GetString() is "stop" or "closed";
        }
        catch (JsonException)
        {
            return false;
        }
    }

    /// <summary>
    /// Waits for a cleanup step at most <paramref name="timeout"/>; true when it finished in time.
    /// Its exception, if any, is observed and swallowed: a stop must always get to the end.
    /// </summary>
    public static async Task<bool> WithinAsync(Task step, TimeSpan timeout)
    {
        var done = await Task.WhenAny(step, Task.Delay(timeout)) == step;
        _ = step.ContinueWith(t => _ = t.Exception, TaskContinuationOptions.OnlyOnFaulted);
        return done;
    }
}
