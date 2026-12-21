using System.Runtime.Versioning;
using System.Text.Json;

namespace OctofleetAgent.Service;

/// <summary>
/// The node's own secret for its goodbye (backend agent_presence.py). After the first inventory push the agent
/// claims it once (POST /api/v1/agent/goodbye-secret/{node}) and keeps it DPAPI-encrypted for SYSTEM in
/// service-config.json (GoodbyeSecretProtected). The MSI's uninstall reads it and says goodbye once
/// (installer/CustomActions: SayGoodbye) - "Agent removed on the device" in the console. An older server answers
/// 404 and a claimed secret 409: then nothing is stored and the uninstall sends nothing.
/// </summary>
[SupportedOSPlatform("windows")]
public static class AgentGoodbye
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(AgentGoodbye));
    private static readonly HttpClient Http = new() { Timeout = TimeSpan.FromSeconds(10) };
    private static int claiming;

    public static string NodeId => $"win-{Environment.MachineName.ToLowerInvariant()}";

    /// <summary>Best effort, once per installation; never throws.</summary>
    public static async Task ClaimAsync(ServiceConfig config)
    {
        if (!string.IsNullOrEmpty(config.GoodbyeSecretProtected) || !AgentKeyProtection.CanProtect
            || string.IsNullOrEmpty(config.InventoryApiUrl) || Interlocked.Exchange(ref claiming, 1) == 1)
            return;
        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Post,
                $"{config.InventoryApiUrl.TrimEnd('/')}/api/v1/agent/goodbye-secret/{Uri.EscapeDataString(NodeId)}");
            request.Headers.Add("X-API-Key", config.InventoryApiKey);
            using var response = await Http.SendAsync(request);
            if (!response.IsSuccessStatusCode)
            {
                Log.Debug("Goodbye secret not claimed: HTTP {Status}", (int)response.StatusCode);
                return;
            }
            using var body = JsonDocument.Parse(await response.Content.ReadAsStringAsync());
            var secret = body.RootElement.TryGetProperty("secret", out var value) ? value.GetString() : null;
            if (string.IsNullOrEmpty(secret)) return;
            var fresh = ServiceConfig.Load();
            fresh.GoodbyeSecretProtected = AgentKeyProtection.Protect(secret);
            fresh.Save();
            config.GoodbyeSecretProtected = fresh.GoodbyeSecretProtected;
            Log.Information("Goodbye secret stored: an uninstall tells the server");
        }
        catch (Exception ex)
        {
            Log.Debug("Goodbye secret not claimed: {Error}", ex.Message);
        }
        finally
        {
            Interlocked.Exchange(ref claiming, 0);
        }
    }
}
