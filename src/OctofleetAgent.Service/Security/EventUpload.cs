using System.Net;
using System.Text;

namespace OctofleetAgent.Service;

/// <summary>The security collectors' upload of a batch of events (JSON body from <see cref="EventBatchUploader"/>)</summary>
public static class EventUpload
{
    public static async Task<HttpStatusCode> PostAsync(ServiceConfig config, string json)
    {
        using var client = AgentHttp.Create(TimeSpan.FromSeconds(10));
        client.DefaultRequestHeaders.Add("X-API-Key", config.InventoryApiKey);
        using var response = await client.PostAsync(
            $"{config.InventoryApiUrl.TrimEnd('/')}/api/v1/ingest/events/normalized",
            new StringContent(json, Encoding.UTF8, "application/json"));
        return response.StatusCode;
    }
}
