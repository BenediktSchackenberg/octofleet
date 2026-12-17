using System.Text.Json;
using System.Text.Json.Serialization;

namespace OctofleetAgent.Service;

/// <summary>
/// Service configuration - loaded from config file
/// </summary>
public class ServiceConfig
{
    private static readonly string ConfigDir = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData),
        "Octofleet");
    
    private static readonly string ConfigPath = Path.Combine(ConfigDir, "service-config.json");

    public string? GatewayUrl { get; set; }
    public string? GatewayToken { get; set; }
    public string DisplayName { get; set; } = Environment.MachineName;
    public bool AutoStart { get; set; } = true;
    
    // Inventory Backend settings
    public string InventoryApiUrl { get; set; } = "";
    public string InventoryApiKey { get; set; } = "";
    /// <summary>
    /// The agent key as stored by the service: DPAPI-encrypted for SYSTEM (AgentKeyProtection).
    /// Installers write InventoryApiKey in plain text; the service encrypts it on its next load
    /// and empties InventoryApiKey in the file. In memory, InventoryApiKey always holds the key.
    /// </summary>
    public string? InventoryApiKeyProtected { get; set; }
    /// <summary>The node's goodbye secret, DPAPI-encrypted for SYSTEM (AgentGoodbye): the MSI's uninstall sends it</summary>
    public string? GoodbyeSecretProtected { get; set; }
    public bool AutoPushInventory { get; set; } = true;
    
    // Scheduled Inventory Push settings
    public bool ScheduledPushEnabled { get; set; } = true;
    public int ScheduledPushIntervalMinutes { get; set; } = PushSchedule.DefaultIntervalMinutes;  // spread over the interval, see PushSchedule
    
    // Pending approval workflow
    public string? PendingId { get; set; }  // Set when registered, cleared when approved
    /// <summary>The one-time secret of the registration (PendingRegistrationProtocol), DPAPI-encrypted
    /// like the agent key when running as SYSTEM. Cleared with PendingId.</summary>
    public string? PendingSecret { get; set; }
    public string? DiscoveryUrl { get; set; } = null;  // Discovery URL - must be configured
    /// <summary>One-time enrollment token, encrypted at rest by the service and cleared after registration.</summary>
    public string? EnrollmentToken { get; set; }
    public string? EnrollmentTokenProtected { get; set; }
    public string? EnrollmentPendingId { get; set; }

    // Software Repository settings (Epic #57 Issue #62)
    public string? RepoUrl { get; set; }  // e.g., "http://192.168.0.5:8080/api/v1/repo"
    public bool PreferRepo { get; set; } = true;  // Check local repo before external URLs
    public bool FallbackToSource { get; set; } = true;  // Use source URL if not in repo

    // Agent updates
    public bool UpdateFromServer { get; set; } = true;  // Check InventoryApiUrl for agent releases first
    public bool UpdateFallbackToGitHub { get; set; } = true;  // Use GitHub if the server has no release

    // Logs per component in C:\Windows\Logs\Octofleet (format, level per component, rotation); see LogSettings
    public LogSettings Logging { get; set; } = new();

    private static readonly JsonSerializerOptions LoadOptions = new()
    {
        PropertyNameCaseInsensitive = true
    };
    private static readonly JsonSerializerOptions SaveOptions = new() { WriteIndented = true };

    /// <summary>
    /// The computed properties below that agents up to 0.9.54 wrote into the file (they had no
    /// [JsonIgnore]). They are ignored when read; a file that still has them is written again once.
    /// </summary>
    internal static readonly string[] ComputedKeys =
        { nameof(IsGatewayConfigured), nameof(IsInventoryConfigured), nameof(IsConfigured), nameof(IsPendingApproval) };

    /// <summary>The file's JSON for this config (what Save writes, before the key is encrypted).</summary>
    internal static string ToJson(ServiceConfig config) => JsonSerializer.Serialize(config, SaveOptions);

    /// <summary>Reads a config file's JSON; null for "null". Throws JsonException for malformed JSON.</summary>
    internal static ServiceConfig? FromJson(string json) => JsonSerializer.Deserialize<ServiceConfig>(json, LoadOptions);

    /// <summary>True if the JSON object has one of <see cref="ComputedKeys"/> at its top level (any case).</summary>
    internal static bool HasComputedKeys(string json)
    {
        try
        {
            using var doc = JsonDocument.Parse(json);
            if (doc.RootElement.ValueKind != JsonValueKind.Object) return false;
            foreach (var property in doc.RootElement.EnumerateObject())
                if (ComputedKeys.Contains(property.Name, StringComparer.OrdinalIgnoreCase)) return true;
        }
        catch (JsonException) { }
        return false;
    }

    public static string GetConfigDir() => ConfigDir;
    public static string GetConfigPath() => ConfigPath;

    public static ServiceConfig Load()
    {
        try
        {
            if (File.Exists(ConfigPath))
            {
                var json = File.ReadAllText(ConfigPath);
                var config = FromJson(json);
                if (config != null)
                {
                    var rewritten = config.RevealKey();
                    // Remove the computed keys older agents wrote: once, by the service (SYSTEM), like the key migration
                    if (!rewritten && AgentKeyProtection.CanProtect && HasComputedKeys(json))
                    {
                        lock (MigrationLock) { config.Save(); }
                    }
                    return config;
                }
            }
        }
        catch (Exception ex)
        {
        }
        return new ServiceConfig();
    }

    private static readonly object MigrationLock = new();

    /// <summary>
    /// Fills InventoryApiKey from the encrypted value. A plain-text key in the file (new install,
    /// a support script, an older agent) wins and is encrypted right away when running as SYSTEM.
    /// Returns true if it wrote the file.
    /// </summary>
    private bool RevealKey()
    {
        var plainKey = !string.IsNullOrEmpty(InventoryApiKey);
        var plainEnrollmentToken = !string.IsNullOrEmpty(EnrollmentToken);
        if (!plainKey)
            InventoryApiKey = AgentKeyProtection.Unprotect(InventoryApiKeyProtected) ?? "";
        if (!string.IsNullOrEmpty(EnrollmentTokenProtected) && string.IsNullOrEmpty(EnrollmentToken))
            EnrollmentToken = AgentKeyProtection.Unprotect(EnrollmentTokenProtected);
        if (AgentKeyProtection.CanProtect && (plainKey || plainEnrollmentToken))
        {
            lock (MigrationLock) { Save(); }
            return true;
        }
        return false;
    }

    public void Save()
    {
        try
        {
            Directory.CreateDirectory(ConfigDir);
            var toWrite = this;
            if (AgentKeyProtection.CanProtect &&
                (!string.IsNullOrEmpty(InventoryApiKey) || !string.IsNullOrEmpty(EnrollmentToken)))
            {
                toWrite = (ServiceConfig)MemberwiseClone();
                if (!string.IsNullOrEmpty(InventoryApiKey))
                {
                    toWrite.InventoryApiKeyProtected = AgentKeyProtection.Protect(InventoryApiKey);
                    toWrite.InventoryApiKey = "";
                }
                if (!string.IsNullOrEmpty(EnrollmentToken))
                {
                    toWrite.EnrollmentTokenProtected = AgentKeyProtection.Protect(EnrollmentToken);
                    toWrite.EnrollmentToken = null;
                }
            }
            var json = ToJson(toWrite);
            File.WriteAllText(ConfigPath, json);
        }
        catch (Exception ex)
        {
        }
    }

    // Computed from the settings above: never written to the file ([JsonIgnore], see ComputedKeys)

    // Gateway is configured (optional - for Claude remote access)
    [JsonIgnore]
    public bool IsGatewayConfigured => !string.IsNullOrEmpty(GatewayUrl) && !string.IsNullOrEmpty(GatewayToken);
    
    // Inventory backend is configured (required for basic functionality)
    [JsonIgnore]
    public bool IsInventoryConfigured => 
        !string.IsNullOrEmpty(InventoryApiUrl) && 
        !string.IsNullOrEmpty(InventoryApiKey);
    
    // Legacy: keep for backwards compatibility
    [JsonIgnore]
    public bool IsConfigured => IsGatewayConfigured;
    
    // Is waiting for admin approval?
    [JsonIgnore]
    public bool IsPendingApproval => !string.IsNullOrEmpty(PendingId);

    /// <summary>
    /// Creates a RepoResolver instance from config settings.
    /// Returns null if repo is not configured.
    /// </summary>
    public RepoResolver? CreateRepoResolver(Microsoft.Extensions.Logging.ILogger<RepoResolver>? logger = null)
    {
        if (string.IsNullOrEmpty(RepoUrl))
        {
            // Default to inventory API URL + /api/v1/repo
            var defaultRepoUrl = InventoryApiUrl?.TrimEnd('/') + "/api/v1/repo";
            return new RepoResolver(defaultRepoUrl, logger, PreferRepo, FallbackToSource);
        }
        return new RepoResolver(RepoUrl, logger, PreferRepo, FallbackToSource);
    }
}
