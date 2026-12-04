using System.Reflection;
using System.Text.Json;
using System.Text.Json.Serialization;
using OctofleetAgent.Service;

// service-config.json as the agent writes and reads it - in memory only, never the real file.
var failures = 0;
void Check(bool condition, string name)
{
    Console.WriteLine($"{(condition ? "PASS" : "FAIL")} {name}");
    if (!condition) failures++;
}

static HashSet<string> Keys(string json)
{
    using var doc = JsonDocument.Parse(json);
    return doc.RootElement.EnumerateObject().Select(p => p.Name).ToHashSet(StringComparer.OrdinalIgnoreCase);
}

var computed = new[] { "IsGatewayConfigured", "IsInventoryConfigured", "IsConfigured", "IsPendingApproval" };

// 1. A config with every computed property true is written without them
var config = new ServiceConfig
{
    GatewayUrl = "https://gateway.example.test", GatewayToken = "synthetic-token",
    InventoryApiUrl = "https://octofleet.example.test", InventoryApiKey = "synthetic-key",
    PendingId = "pending-1", DisplayName = "TEST-PC-01",
};
Check(config.IsGatewayConfigured && config.IsInventoryConfigured && config.IsConfigured && config.IsPendingApproval,
    "the computed properties are true for this config");
var written = Keys(ServiceConfig.ToJson(config));
Check(!computed.Any(written.Contains), "the written JSON has no computed key (" + string.Join(", ", computed.Where(written.Contains)) + ")");
Check(new[] { "GatewayUrl", "InventoryApiUrl", "PendingId", "DisplayName", "Logging", "ScheduledPushIntervalMinutes" }.All(written.Contains),
    "the settings are still written");

// 2. Guard: every public property without a setter is [JsonIgnore], so the next computed one cannot slip in
var getOnly = typeof(ServiceConfig).GetProperties(BindingFlags.Public | BindingFlags.Instance)
    .Where(p => p.SetMethod is null || !p.SetMethod.IsPublic).ToArray();
var notIgnored = getOnly.Where(p => p.GetCustomAttribute<JsonIgnoreAttribute>() is null).Select(p => p.Name).ToArray();
Check(getOnly.Length >= 4 && notIgnored.Length == 0, "every get-only property is [JsonIgnore] (" + string.Join(", ", notIgnored) + ")");
Check(ServiceConfig.ComputedKeys.ToHashSet().SetEquals(getOnly.Select(p => p.Name)), "ComputedKeys names exactly the get-only properties");

// 3. A file written by agent 0.9.54 (computed keys included, some contradicting the settings) still loads
var old = """
{
  "GatewayUrl": null,
  "GatewayToken": null,
  "DisplayName": "TEST-PC-01",
  "InventoryApiUrl": "https://octofleet.example.test",
  "InventoryApiKey": "",
  "InventoryApiKeyProtected": "dpapi:AAAA",
  "PendingId": null,
  "ScheduledPushIntervalMinutes": 45,
  "Logging": { "Format": "Text", "Level": "Debug", "Levels": { "Updates": "Verbose" }, "MaxFileSizeMB": 5, "MaxOldFiles": 2 },
  "IsGatewayConfigured": true,
  "IsInventoryConfigured": true,
  "IsConfigured": true,
  "IsPendingApproval": true
}
""";
ServiceConfig? loaded = null;
try { loaded = ServiceConfig.FromJson(old); } catch (Exception ex) { Console.WriteLine("  " + ex.GetType().Name + ": " + ex.Message); }
Check(loaded is not null, "a file with the computed keys loads");
Check(loaded?.DisplayName == "TEST-PC-01" && loaded.InventoryApiUrl == "https://octofleet.example.test"
    && loaded.InventoryApiKeyProtected == "dpapi:AAAA" && loaded.ScheduledPushIntervalMinutes == 45
    && loaded.Logging.Format == "Text" && loaded.Logging.Levels["Updates"] == "Verbose",
    "its settings are read");
Check(loaded is { IsGatewayConfigured: false, IsConfigured: false, IsPendingApproval: false },
    "the computed values follow the settings, not the stale keys in the file");
Check(ServiceConfig.HasComputedKeys(old), "a file with the computed keys is recognized (it is written again once)");
Check(ServiceConfig.HasComputedKeys("{\"ispendingapproval\": false}"), "the keys are recognized in any case, like the loader reads them");
Check(!ServiceConfig.HasComputedKeys(ServiceConfig.ToJson(config)), "a file written now is not written again");
Check(new[] { "", "not json", "[]", "null", "{\"Logging\": {\"IsConfigured\": true}}" }.All(j => !ServiceConfig.HasComputedKeys(j)),
    "malformed JSON, no object, a nested key: not recognized, no exception");

// 4. Round trip: what is written loads to the same settings
var again = ServiceConfig.FromJson(ServiceConfig.ToJson(config));
Check(again is not null && again.GatewayUrl == config.GatewayUrl && again.PendingId == config.PendingId
    && again.InventoryApiKey == config.InventoryApiKey && again.IsPendingApproval, "a written config loads back unchanged");

return failures == 0 ? 0 : 1;
