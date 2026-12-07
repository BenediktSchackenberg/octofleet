using System.Text.Json;

namespace OctofleetAgent.Service;

/// <summary>
/// The server's answer to <c>POST /api/v1/jobs/instances/{id}/start</c>: the run's stored state. A server
/// that keeps a cancel answers <c>{"status": "cancelled"}</c> for a run that was cancelled after the agent
/// fetched it - the agent then skips the job and sends no result, so the run stays cancelled. Older
/// servers always answer <c>"running"</c>; an empty, failed or unreadable answer means: run the job.
/// </summary>
public static class JobStartAnswer
{
    public static bool IsCancelled(string? body)
    {
        if (string.IsNullOrWhiteSpace(body)) return false;
        try
        {
            using var doc = JsonDocument.Parse(body);
            return doc.RootElement.ValueKind == JsonValueKind.Object
                && doc.RootElement.TryGetProperty("status", out var status)
                && status.ValueKind == JsonValueKind.String
                && status.GetString() == "cancelled";
        }
        catch (JsonException)
        {
            return false;
        }
    }
}
