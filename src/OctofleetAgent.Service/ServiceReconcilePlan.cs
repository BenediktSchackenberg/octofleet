using System.Text.Json;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service;

/// <summary>
/// What a service_reconcile job asks of this node, read from the job the server creates
/// (POST /api/v1/services/{id}/reconcile, backend/routers/services_mgmt.py):
/// <code>
/// {"type": "service_reconcile", "role": "...", "assignmentId": "...",
///  "serviceDefinition": {"serviceId", "serviceName", "className", "serviceType", "requiredPackages": [..],
///                        "configTemplate", "configValues", "healthCheck", "desiredStateVersion"}}
/// </code>
/// The meaning follows the Linux agent (reconcile_service in linux-agent/agent.sh): configTemplate is a
/// JSON text with "files" [{path, content}] (path a string or {"windows": .., "linux": ..}) and
/// "commands" {"windows": [..]}; {{key}} and {{key|default:value}} are filled from configValues.
/// No Windows-only calls here, so the decisions are tested on any OS (tests/OctofleetAgent.ServiceReconcile.Tests).
/// </summary>
public sealed class ServiceReconcilePlan
{
    /// <summary>Time limit when neither the job nor its payload sets one (the server's default job timeout).</summary>
    public const int DefaultTimeoutSeconds = 300;
    /// <summary>The longest time limit taken from a job: one day.</summary>
    public const int MaxTimeoutSeconds = 86400;
    public const int MaxPackages = 50;
    public const int MaxFiles = 50;
    public const int MaxCommands = 20;

    /// <summary>Set when the job cannot be carried out; then nothing else is set and nothing may run.</summary>
    public string? Error { get; private init; }

    public string ServiceId { get; private init; } = "";
    public string ServiceName { get; private init; } = "";
    public string Role { get; private init; } = "";
    public int? DesiredStateVersion { get; private init; }
    public int TimeoutSeconds { get; private init; } = DefaultTimeoutSeconds;
    public IReadOnlyList<string> Packages { get; private init; } = Array.Empty<string>();
    public IReadOnlyList<ConfigFile> Files { get; private init; } = Array.Empty<ConfigFile>();
    /// <summary>Files of the template with no Windows path (Linux-only files): not written, listed in the output.</summary>
    public IReadOnlyList<string> SkippedFiles { get; private init; } = Array.Empty<string>();
    public IReadOnlyList<string> Commands { get; private init; } = Array.Empty<string>();
    public HealthCheck? Health { get; private init; }

    public sealed record ConfigFile(string Path, string Content);

    /// <summary>A health check: Type "http", "tcp" or "service" (a Windows service that must be running).</summary>
    public sealed record HealthCheck(string Type, int Port, string Path, int ExpectedStatus, string? ServiceName);

    private static ServiceReconcilePlan Fail(string error) => new() { Error = error };

    /// <summary>
    /// The plan for a job's payload. <paramref name="jobTimeoutSeconds"/> is the job's timeoutSeconds
    /// (from the pending-jobs answer); a "timeout" in the payload wins, as for the Linux agent's jobs.
    /// </summary>
    public static ServiceReconcilePlan Read(JsonElement payload, int jobTimeoutSeconds)
    {
        if (payload.ValueKind != JsonValueKind.Object)
            return Fail("The job has no service definition: its payload is not a JSON object");
        if (!payload.TryGetProperty("serviceDefinition", out var def) || def.ValueKind != JsonValueKind.Object)
            return Fail("The job has no service definition (serviceDefinition missing or not an object): nothing was done. " +
                        "Start the reconcile from POST /api/v1/services/{id}/reconcile.");

        var serviceId = Text(def, "serviceId");
        var serviceName = Text(def, "serviceName");
        if (string.IsNullOrEmpty(serviceId))
            return Fail("The service definition has no serviceId: nothing was done");

        // Packages: missing, null or empty is fine (a service with nothing to install).
        var packages = new List<string>();
        if (def.TryGetProperty("requiredPackages", out var pk) && pk.ValueKind != JsonValueKind.Null)
        {
            if (pk.ValueKind != JsonValueKind.Array)
                return Fail("requiredPackages is not a list: nothing was done");
            foreach (var p in pk.EnumerateArray())
            {
                if (p.ValueKind != JsonValueKind.String)
                    return Fail("requiredPackages holds an entry that is not a text: nothing was done");
                var id = p.GetString()!;
                if (string.IsNullOrWhiteSpace(id)) continue; // blank entries: nothing to install; " 7zip" is refused below
                if (!IsPlainPackageId(id))
                    return Fail($"Refused package name {Quote(id)}: only a plain package id (letters, digits, . _ - +) is installed. Nothing was done.");
                if (!packages.Contains(id, StringComparer.OrdinalIgnoreCase)) packages.Add(id);
            }
            if (packages.Count > MaxPackages)
                return Fail($"{packages.Count} required packages, at most {MaxPackages} are installed by one job: nothing was done");
        }

        var values = def.TryGetProperty("configValues", out var cv) && cv.ValueKind == JsonValueKind.Object ? cv : default;

        // configTemplate: a JSON text (the database column is text) or, from other callers, an object.
        var files = new List<ConfigFile>();
        var skipped = new List<string>();
        var commands = new List<string>();
        if (def.TryGetProperty("configTemplate", out var ct) && ct.ValueKind != JsonValueKind.Null)
        {
            JsonElement template;
            if (ct.ValueKind == JsonValueKind.String)
            {
                var text = ct.GetString()!;
                if (string.IsNullOrWhiteSpace(text)) template = default;
                else
                {
                    try { template = JsonDocument.Parse(text).RootElement; }
                    catch (JsonException) { return Fail("configTemplate is not JSON: nothing was done"); }
                }
            }
            else template = ct;

            if (template.ValueKind != JsonValueKind.Undefined)
            {
                if (template.ValueKind != JsonValueKind.Object)
                    return Fail("configTemplate is not a JSON object: nothing was done");
                if (template.TryGetProperty("files", out var fs) && fs.ValueKind == JsonValueKind.Array)
                {
                    foreach (var f in fs.EnumerateArray())
                    {
                        if (f.ValueKind != JsonValueKind.Object) return Fail("configTemplate.files holds an entry that is not an object: nothing was done");
                        string? path = null;
                        if (f.TryGetProperty("path", out var pa))
                        {
                            if (pa.ValueKind == JsonValueKind.String) path = pa.GetString();
                            else if (pa.ValueKind == JsonValueKind.Object)
                            {
                                path = Text(pa, "windows");
                                if (string.IsNullOrEmpty(path))
                                {
                                    skipped.Add(Text(pa, "linux") ?? "(no path)");
                                    continue;
                                }
                            }
                        }
                        if (string.IsNullOrEmpty(path)) return Fail("configTemplate.files holds an entry without a path: nothing was done");
                        path = Render(path, values);
                        if (!IsWindowsFullPath(path))
                        {
                            // A plain "/etc/..." path is meant for Linux nodes (the Linux agent reads "path.linux // path").
                            if (path.StartsWith('/')) { skipped.Add(path); continue; }
                            return Fail($"Config file path {Quote(path)} is not a full Windows path (C:\\... or \\\\server\\share\\...): nothing was done");
                        }
                        files.Add(new ConfigFile(path, Render(Text(f, "content") ?? "", values)));
                    }
                }
                if (template.TryGetProperty("commands", out var cmds) && cmds.ValueKind == JsonValueKind.Object
                    && cmds.TryGetProperty("windows", out var wc) && wc.ValueKind == JsonValueKind.Array)
                {
                    foreach (var c in wc.EnumerateArray())
                        if (c.ValueKind == JsonValueKind.String && !string.IsNullOrWhiteSpace(c.GetString()))
                            commands.Add(Render(c.GetString()!, values));
                }
                if (files.Count > MaxFiles) return Fail($"{files.Count} config files, at most {MaxFiles} are written by one job: nothing was done");
                if (commands.Count > MaxCommands) return Fail($"{commands.Count} config commands, at most {MaxCommands} are run by one job: nothing was done");
            }
        }

        HealthCheck? health = null;
        if (def.TryGetProperty("healthCheck", out var hc) && hc.ValueKind == JsonValueKind.Object && hc.EnumerateObject().Any())
        {
            var type = (Text(hc, "type") ?? "tcp").ToLowerInvariant();
            if (type is not ("http" or "tcp" or "service"))
                return Fail($"Unknown health check type {Quote(type)} (http, tcp or service): nothing was done");
            string? svc = null;
            if (type == "service")
            {
                svc = Render(Text(hc, "serviceName") ?? "", values);
                if (!IsPlainServiceName(svc))
                    return Fail($"Health check service name {Quote(svc)} is not a Windows service name: nothing was done");
            }
            var portText = Render(Number(hc, "port") ?? "80", values);
            if (!int.TryParse(portText, out var port) || port < 1 || port > 65535)
            {
                if (type != "service") return Fail($"Health check port {Quote(portText)} is not a port number: nothing was done");
                port = 0;
            }
            var path = Text(hc, "path") ?? "/";
            if (!path.StartsWith('/')) path = "/" + path;
            var expected = int.TryParse(Number(hc, "expectedStatus") ?? "200", out var e) ? e : 200;
            health = new HealthCheck(type, port, path, expected, svc);
        }

        int? desired = def.TryGetProperty("desiredStateVersion", out var dv) && dv.ValueKind == JsonValueKind.Number && dv.TryGetInt32(out var d) ? d : null;

        return new ServiceReconcilePlan
        {
            ServiceId = serviceId,
            ServiceName = string.IsNullOrEmpty(serviceName) ? serviceId : serviceName,
            Role = Text(payload, "role") ?? "primary",
            DesiredStateVersion = desired,
            TimeoutSeconds = TimeLimit(payload, jobTimeoutSeconds),
            Packages = packages,
            Files = files,
            SkippedFiles = skipped,
            Commands = commands,
            Health = health,
        };
    }

    /// <summary>
    /// The job's time limit in seconds: the payload's "timeout" (or "timeoutSeconds"), else the job's
    /// timeoutSeconds, else <see cref="DefaultTimeoutSeconds"/>. Values outside 1..86400 are not used.
    /// The whole reconcile (every install, file and command) must finish within it.
    /// </summary>
    public static int TimeLimit(JsonElement payload, int jobTimeoutSeconds)
    {
        if (payload.ValueKind == JsonValueKind.Object)
            foreach (var name in new[] { "timeout", "timeoutSeconds" })
                if (payload.TryGetProperty(name, out var t) && t.ValueKind == JsonValueKind.Number
                    && t.TryGetInt32(out var s) && s > 0 && s <= MaxTimeoutSeconds)
                    return s;
        return jobTimeoutSeconds > 0 && jobTimeoutSeconds <= MaxTimeoutSeconds ? jobTimeoutSeconds : DefaultTimeoutSeconds;
    }

    // Chocolatey and winget package ids: "7zip", "notepadplusplus.install", "Git.Git", "Microsoft.PowerShell",
    // "python3", "dotnet-8.0-runtime", "vcredist140", "Notepad++.Notepad++". Must start with a letter or digit,
    // so it can never be read as an option ("-..."); no spaces, quotes, &, ;, |, <, >, %, ^, slashes or anything
    // else a command line or a shell gives a meaning to.
    private static readonly Regex PlainPackageId = new(@"^[A-Za-z0-9][A-Za-z0-9._+\-]{0,127}\z", RegexOptions.CultureInvariant);

    /// <summary>True for a plain package id that may be handed to choco or winget.</summary>
    public static bool IsPlainPackageId(string? id) => id != null && PlainPackageId.IsMatch(id);

    private static readonly Regex PlainServiceName = new(@"^[A-Za-z0-9][A-Za-z0-9._$\-]{0,255}\z", RegexOptions.CultureInvariant);

    /// <summary>True for a Windows service short name ("W3SVC", "nginx", "MSSQL$SQLEXPRESS").</summary>
    public static bool IsPlainServiceName(string? name) => name != null && PlainServiceName.IsMatch(name);

    /// <summary>The choco arguments for installing <paramref name="id"/> (passed as an argument list, never one string).</summary>
    public static IReadOnlyList<string> ChocoInstallArguments(string id) =>
        IsPlainPackageId(id) ? new[] { "install", id, "-y", "--no-progress" } : throw new ArgumentException("not a plain package id", nameof(id));

    /// <summary>The winget arguments for installing <paramref name="id"/> (an exact id match, no prompts).</summary>
    public static IReadOnlyList<string> WingetInstallArguments(string id) =>
        IsPlainPackageId(id)
            ? new[] { "install", "--id", id, "--exact", "--silent", "--accept-package-agreements", "--accept-source-agreements" }
            : throw new ArgumentException("not a plain package id", nameof(id));

    /// <summary>
    /// A full Windows path: drive letter (C:\...) or UNC (\\server\share\...), no ".." parts.
    /// Relative paths would land in the agent's working folder.
    /// </summary>
    public static bool IsWindowsFullPath(string? path)
    {
        if (string.IsNullOrEmpty(path) || path.IndexOfAny(new[] { '\0', '"', '<', '>', '|', '?', '*' }) >= 0) return false;
        var drive = path.Length >= 3 && char.IsAsciiLetter(path[0]) && path[1] == ':' && (path[2] == '\\' || path[2] == '/');
        var unc = path.StartsWith(@"\\") && path.Length > 2 && path[2] != '\\' && path[2] != '?' && path[2] != '.';
        if (!drive && !unc) return false;
        if (drive && path.IndexOf(':', 2) >= 0) return false; // alternate data streams
        return !path.Split('\\', '/').Any(part => part == "..");
    }

    /// <summary>{{key}}, {{ key }} and {{key|default:value}} filled from configValues, as the Linux agent does;
    /// a {{key|default:value}} without a value becomes the default.</summary>
    public static string Render(string template, JsonElement values)
    {
        if (string.IsNullOrEmpty(template) || !template.Contains("{{")) return template;
        return Regex.Replace(template, @"\{\{\s*([A-Za-z0-9_.\-]+)\s*(?:\|\s*default:([^}]*))?\}\}", m =>
        {
            var key = m.Groups[1].Value;
            if (values.ValueKind == JsonValueKind.Object && values.TryGetProperty(key, out var v) && v.ValueKind != JsonValueKind.Null)
                return v.ValueKind == JsonValueKind.String ? v.GetString()! : v.GetRawText();
            return m.Groups[2].Success ? m.Groups[2].Value : m.Value;
        });
    }

    /// <summary>
    /// What the node reports to POST /api/v1/services/{id}/nodes/{node}/status. The assignment status must be one
    /// the server stores (pending, provisioning, active, draining, removed): a failed reconcile stays
    /// "provisioning" with health "unhealthy". The desired state version is reported only when the node reached it
    /// (healthy, or no health check), so a failed or unhealthy node is reconciled again. Health is healthy,
    /// unhealthy or unknown, the log result success or failed (what the server's tables accept; the Linux
    /// agent's "failed" status and "warning" result are refused there).
    /// </summary>
    public static (string Status, string HealthStatus, int? StateVersion, string Result) StatusReport(
        bool succeeded, string healthStatus, int? desiredVersion)
    {
        if (!succeeded) return ("provisioning", "unhealthy", null, "failed");
        return healthStatus switch
        {
            "healthy" => ("active", "healthy", desiredVersion, "success"),
            "unknown" => ("active", "unknown", desiredVersion, "success"),
            _ => ("active", "unhealthy", null, "failed"),
        };
    }

    private static string? Text(JsonElement o, string name) =>
        o.ValueKind == JsonValueKind.Object && o.TryGetProperty(name, out var v) && v.ValueKind == JsonValueKind.String ? v.GetString() : null;

    private static string? Number(JsonElement o, string name) =>
        o.ValueKind == JsonValueKind.Object && o.TryGetProperty(name, out var v)
            ? v.ValueKind switch { JsonValueKind.Number => v.GetRawText(), JsonValueKind.String => v.GetString(), _ => null }
            : null;

    private static string Quote(string s) => "\"" + (s.Length > 80 ? s[..80] + "..." : s) + "\"";
}
