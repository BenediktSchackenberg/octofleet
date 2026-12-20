using System.Net.Http.Json;

namespace OctofleetAgent.Service.AdDiscovery;

/// <summary>The server calls of AD discovery, with the agent key (as the neighbor policy does)</summary>
public sealed class AdDiscoveryHttp : IAdScanServer, IAdPreviewServer
{
    private readonly HttpClient _client;
    private readonly string _baseUrl;
    private readonly string _apiKey;

    public AdDiscoveryHttp(HttpClient client, string baseUrl, string apiKey)
    {
        _client = client;
        _baseUrl = baseUrl.TrimEnd('/');
        _apiKey = apiKey;
    }

    /// <summary>The policy for this node; null when the server has none to give (older server, error page)</summary>
    public async Task<AdPolicy?> PolicyAsync(string nodeId, CancellationToken ct)
    {
        using var request = new HttpRequestMessage(HttpMethod.Get,
            $"{_baseUrl}/api/v1/agent/ad-discovery/policy/{Uri.EscapeDataString(nodeId)}");
        request.Headers.Add("X-API-Key", _apiKey);
        using var response = await _client.SendAsync(request, ct);
        if (!response.IsSuccessStatusCode) return null;
        return AdPolicy.Parse(await response.Content.ReadAsStringAsync(ct));
    }

    public void Send(AdBatch batch, CancellationToken ct) => Post("batches", batch, ct);

    public void Fail(AdFailure failure, CancellationToken ct) => Post("failure", failure, ct);

    public void Answer(AdPreviewResult result, CancellationToken ct) => Post("preview-result", result, ct);

    private void Post<T>(string path, T body, CancellationToken ct)
    {
        using var request = new HttpRequestMessage(HttpMethod.Post, $"{_baseUrl}/api/v1/agent/ad-discovery/{path}")
        {
            Content = JsonContent.Create(body, options: AdPolicy.Json),
        };
        request.Headers.Add("X-API-Key", _apiKey);
        HttpResponseMessage response;
        try
        {
            response = _client.Send(request, ct);
        }
        catch (Exception ex) when (AgentHttp.IsTransient(ex, ct))
        {
            throw new AdUploadException(AgentHttp.Reason(ex), transient: true);
        }
        using (response)
        {
            if (response.IsSuccessStatusCode) return;
            var status = (int)response.StatusCode;
            throw new AdUploadException($"The server answered HTTP {status} to {path}",
                AgentHttp.IsRetryable(response.StatusCode), status);
        }
    }
}
