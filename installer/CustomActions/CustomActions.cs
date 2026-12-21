using System;
using System.Collections.Generic;
using System.ComponentModel;
using System.Diagnostics;
using System.IO;
using System.Management;
using System.ServiceProcess;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using System.Web.Script.Serialization;
using WixToolset.Dtf.WindowsInstaller;

namespace OctofleetAgent.Installer.CustomActions
{
    public class CustomActions
    {
        /// <summary>The properties WriteConfigFile gets (CustomActionData of the deferred action)</summary>
        public static readonly string[] PassedProperties = { "SERVER_URL", "API_KEY", "ENROLL_TOKEN", "DISPLAY_NAME", "PUSH_INTERVAL", "CONFIGDIR" };

        /// <summary>
        /// Immediate, right before WriteConfigFile is scheduled: passes the public properties to the deferred
        /// action. DTF's CustomActionData escapes ";" in a value (";;"); the former SetProperty template did not,
        /// so DISPLAY_NAME="Berlin; room 2" arrived as "Berlin". Nothing is logged (the key is among them).
        /// </summary>
        [CustomAction]
        public static ActionResult PrepareWriteConfigFile(Session session)
        {
            session["WriteConfigFile"] = BuildData(name => session[name]).ToString();
            return ActionResult.Success;
        }

        /// <summary>The CustomActionData for WriteConfigFile from a property reader (testable without a session)</summary>
        public static CustomActionData BuildData(Func<string, string> property)
        {
            var data = new CustomActionData();
            foreach (var name in PassedProperties)
                data[name] = property(name) ?? "";
            return data;
        }

        /// <summary>
        /// Deferred, as SYSTEM, before the service starts: restricts C:\ProgramData\Octofleet to
        /// SYSTEM and Administrators (as the install script and the service do) and writes the
        /// passed properties into service-config.json. Without properties the config stays as it
        /// is (upgrade, repair). The agent key is never logged.
        /// </summary>
        [CustomAction]
        public static ActionResult WriteConfigFile(Session session)
        {
            try
            {
                var data = session.CustomActionData;
                Func<string, string> get = key => data.ContainsKey(key) ? data[key] : "";

                var configDir = get("CONFIGDIR");
                if (string.IsNullOrWhiteSpace(configDir))
                    configDir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Octofleet");

                Directory.CreateDirectory(configDir);
                Directory.SetAccessControl(configDir, FolderSecurity());

                var passed = new List<string>();
                foreach (var name in new[] { "SERVER_URL", "API_KEY", "ENROLL_TOKEN", "DISPLAY_NAME", "PUSH_INTERVAL" })
                    if (!string.IsNullOrWhiteSpace(get(name))) passed.Add(name);

                var configPath = Path.Combine(configDir, ConfigFile.FileName);
                if (passed.Count == 0)
                {
                    session.Log("WriteConfigFile: no configuration properties passed; " +
                                (File.Exists(configPath) ? "keeping " + configPath : "no config written"));
                    return ActionResult.Success;
                }

                var existing = File.Exists(configPath) ? File.ReadAllText(configPath) : null;
                bool replacedInvalid;
                var json = ConfigFile.Merge(existing, get("SERVER_URL"), get("API_KEY"), get("DISPLAY_NAME"),
                    get("PUSH_INTERVAL"), get("ENROLL_TOKEN"), out replacedInvalid);
                if (replacedInvalid)
                    session.Log("WriteConfigFile: " + configPath + " was not valid JSON and is replaced");

                File.WriteAllText(configPath, json, new UTF8Encoding(false));
                // Rules from the folder only (a file from an older install may have its own)
                var inherit = new FileSecurity();
                inherit.SetAccessRuleProtection(false, false);
                File.SetAccessControl(configPath, inherit);

                session.Log("WriteConfigFile: " + (existing == null ? "created " : "updated ") + configPath +
                            " with " + string.Join(", ", passed));
                return ActionResult.Success;
            }
            catch (ArgumentException ex)
            {
                // Invalid property value: fail the installation (1603) instead of an unconfigured agent
                session.Log("WriteConfigFile ERROR: " + ex.Message);
                return ActionResult.Failure;
            }
            catch (Exception ex)
            {
                session.Log("WriteConfigFile ERROR: " + ex);
                return ActionResult.Failure;
            }
        }

        /// <summary>
        /// Deferred, as SYSTEM, at the end of a real uninstall (not the old version's uninstall during an
        /// upgrade, not with KEEP_CONFIG=1): deletes C:\ProgramData\Octofleet - config, encrypted key and
        /// unpacked files - so Remove leaves no agent configuration behind and a new install asks for the
        /// server again. The node stays the same node: the server knows it by the computer name. Never fails
        /// the uninstall; what was not deleted is logged.
        /// </summary>
        [CustomAction]
        public static ActionResult DeleteConfigFolder(Session session)
        {
            var programData = Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData);
            session.Log("DeleteConfigFolder: " + DeleteConfigFolderAt(session["CustomActionData"], programData));
            return ActionResult.Success;
        }

        /// <summary>Deletes <paramref name="dir"/> only when it is exactly &lt;programData&gt;\Octofleet, so an
        /// empty or wrong CONFIGDIR deletes nothing. Returns what happened, for the log (testable without a session).</summary>
        public static string DeleteConfigFolderAt(string dir, string programData)
        {
            if (string.IsNullOrWhiteSpace(dir) || string.IsNullOrWhiteSpace(programData))
                return "no folder passed, nothing deleted";
            string full, expected;
            try
            {
                full = Path.GetFullPath(dir.Trim()).TrimEnd(Path.DirectorySeparatorChar);
                expected = Path.Combine(Path.GetFullPath(programData).TrimEnd(Path.DirectorySeparatorChar), "Octofleet");
            }
            catch (Exception ex) { return "folder \"" + dir + "\" not usable (" + ex.Message + "), nothing deleted"; }
            if (!string.Equals(full, expected, StringComparison.OrdinalIgnoreCase))
                return full + " is not " + expected + ", nothing deleted";
            if (!Directory.Exists(full))
                return full + " does not exist";
            try
            {
                // Read-only files would stop Directory.Delete
                foreach (var file in new DirectoryInfo(full).EnumerateFiles("*", SearchOption.AllDirectories))
                    if ((file.Attributes & System.IO.FileAttributes.ReadOnly) != 0) file.Attributes = System.IO.FileAttributes.Normal;
                Directory.Delete(full, true);
                return "deleted " + full;
            }
            catch (Exception ex)
            {
                return full + " not fully deleted: " + ex.Message;
            }
        }

        /// <summary>
        /// Deferred, as SYSTEM, on a real uninstall only (REMOVE="ALL" and not the old version's removal during an
        /// upgrade: UPGRADINGPRODUCTCODE), before DeleteConfigFolder: tells the server "agent removed on the device"
        /// with the node's own goodbye secret (backend agent_presence.py). Best effort: one call, 5 s at most, never
        /// fails or holds the uninstall; without a secret (an older agent, an older server) nothing is sent. Logs
        /// what happened, never the key or the secret.
        /// </summary>
        [CustomAction]
        public static ActionResult SayGoodbye(Session session)
        {
            try { session.Log("SayGoodbye: " + Goodbye(session["CustomActionData"], GoodbyeTimeout)); }
            catch (Exception ex) { session.Log("SayGoodbye: nothing sent (" + ex.GetType().Name + ")"); }
            return ActionResult.Success;
        }

        public static readonly TimeSpan GoodbyeTimeout = TimeSpan.FromSeconds(5);
        private static readonly byte[] KeyEntropy = Encoding.UTF8.GetBytes("Octofleet agent key v1");
        private const string ProtectedPrefix = "dpapi:";

        /// <summary>The goodbye call service-config.json describes: URL and the two values to decrypt; or why none</summary>
        public sealed class GoodbyeCall
        {
            public string Url;
            public string Key;            // plain, or "dpapi:..." (AgentKeyProtection)
            public string SecretProtected;

            /// <summary>Reads the configuration (testable without a session or a server); null with the reason</summary>
            public static GoodbyeCall From(string configJson, string machineName, out string reason)
            {
                Dictionary<string, object> config;
                try { config = new JavaScriptSerializer().DeserializeObject(configJson ?? "") as Dictionary<string, object>; }
                catch (ArgumentException) { config = null; }
                if (config == null) { reason = "configuration not readable, nothing sent"; return null; }
                var url = Text(config, "InventoryApiUrl");
                var secret = Text(config, "GoodbyeSecretProtected");
                var key = Text(config, "InventoryApiKey");
                if (string.IsNullOrEmpty(key)) key = Text(config, "InventoryApiKeyProtected");
                if (string.IsNullOrEmpty(url)) { reason = "no server configured, nothing sent"; return null; }
                if (string.IsNullOrEmpty(secret)) { reason = "no goodbye secret (older agent or server), nothing sent"; return null; }
                if (string.IsNullOrEmpty(key)) { reason = "no agent key, nothing sent"; return null; }
                reason = null;
                return new GoodbyeCall
                {
                    Url = url.TrimEnd('/') + "/api/v1/agent/removed/" + Uri.EscapeDataString("win-" + (machineName ?? "").ToLowerInvariant()),
                    Key = key,
                    SecretProtected = secret,
                };
            }

            private static string Text(Dictionary<string, object> config, string name)
            {
                object value;
                return config.TryGetValue(name, out value) ? value as string : null;
            }
        }

        /// <summary>DPAPI-decrypts a "dpapi:" value as the agent's service stored it (SYSTEM's user scope); a plain value
        /// as it is; null when it cannot</summary>
        public static string Reveal(string value)
        {
            if (string.IsNullOrEmpty(value) || !value.StartsWith(ProtectedPrefix, StringComparison.Ordinal)) return value;
            try
            {
                var data = System.Security.Cryptography.ProtectedData.Unprotect(Convert.FromBase64String(value.Substring(ProtectedPrefix.Length)),
                    KeyEntropy, System.Security.Cryptography.DataProtectionScope.CurrentUser);
                return Encoding.UTF8.GetString(data);
            }
            catch (Exception) { return null; }
        }

        public static string Goodbye(string configDir, TimeSpan timeout)
        {
            if (string.IsNullOrWhiteSpace(configDir)) return "no configuration folder, nothing sent";
            var path = Path.Combine(configDir.Trim(), "service-config.json");
            if (!File.Exists(path)) return "no configuration, nothing sent";
            string reason;
            var call = GoodbyeCall.From(File.ReadAllText(path), Environment.MachineName, out reason);
            if (call == null) return reason;
            var key = Reveal(call.Key);
            var secret = Reveal(call.SecretProtected);
            if (string.IsNullOrEmpty(key) || string.IsNullOrEmpty(secret)) return "key or secret not readable, nothing sent";
            try
            {
                System.Net.ServicePointManager.SecurityProtocol |= System.Net.SecurityProtocolType.Tls12;
                var request = System.Net.WebRequest.CreateHttp(call.Url);
                request.Method = "POST";
                request.Timeout = request.ReadWriteTimeout = (int)timeout.TotalMilliseconds;
                request.ContentLength = 0;
                request.Headers["X-API-Key"] = key;
                request.Headers["X-Octofleet-Goodbye"] = secret;
                using (var response = (System.Net.HttpWebResponse)request.GetResponse())
                    return "sent, HTTP " + (int)response.StatusCode;
            }
            catch (System.Net.WebException ex)
            {
                var response = ex.Response as System.Net.HttpWebResponse;
                return "not sent: " + (response != null ? "HTTP " + (int)response.StatusCode : ex.Status.ToString());
            }
        }

        public const string AgentServiceName = "OctofleetNodeAgent";
        public const string AgentProcessName = "OctofleetAgent.Service";

        /// <summary>
        /// Rollback only, as SYSTEM, scheduled right after StartServices: when an install or upgrade fails after
        /// the new agent was started, stops it before the rest of the rollback runs. The service starts with
        /// Wait="no", so Windows Installer's own rollback stop does not wait either: the rollback of
        /// InstallServices then tried to delete the still running service (a 4-minute hang, Info 1922) and
        /// the new agent's process kept running. Stops the service, waits for its process to end, and ends
        /// the process if it is still running after the wait. Never fails the rollback; every step is logged.
        /// </summary>
        [CustomAction]
        public static ActionResult StopAgentOnRollback(Session session)
        {
            foreach (var line in StopAgent(StopWait, KillWait))
                session.Log("StopAgentOnRollback: " + line);
            return ActionResult.Success;
        }

        public static readonly TimeSpan StopWait = TimeSpan.FromSeconds(60);
        public static readonly TimeSpan KillWait = TimeSpan.FromSeconds(30);

        /// <summary>What StopAgent does with the service in this state (testable without a service).</summary>
        public enum StopStep { Nothing, Stop, Kill }

        /// <summary>
        /// Stop: the service takes a stop control (running or paused). Kill: its process runs but cannot take one
        /// (start pending - the new exe's first start can take long - or stop pending already). Nothing: no
        /// process. Only a process of the agent's own exe is ever ended.
        /// </summary>
        public static StopStep Plan(ServiceControllerStatus? status, int processId, string processName)
        {
            if (status == null || processId <= 0 || !string.Equals(processName, AgentProcessName, StringComparison.OrdinalIgnoreCase))
                return StopStep.Nothing;
            return status == ServiceControllerStatus.Running || status == ServiceControllerStatus.Paused
                ? StopStep.Stop
                : StopStep.Kill;
        }

        private static List<string> StopAgent(TimeSpan stopWait, TimeSpan killWait)
        {
            var log = new List<string>();
            try
            {
                ServiceControllerStatus? status = null;
                using (var service = new ServiceController(AgentServiceName))
                {
                    try { status = service.Status; }
                    catch (InvalidOperationException) { log.Add("service " + AgentServiceName + " is not installed"); return log; }

                    var pid = ServiceProcessId();
                    Process process = null;
                    try { if (pid > 0) process = Process.GetProcessById(pid); }
                    catch (ArgumentException) { pid = 0; }
                    using (process)
                    {
                        var step = Plan(status, pid, process?.ProcessName);
                        log.Add("service " + status + ", process " + (pid > 0 ? pid + " " + process?.ProcessName : "none") + ": " + step);
                        if (step == StopStep.Nothing)
                            return log;
                        var watch = Stopwatch.StartNew();
                        if (step == StopStep.Stop)
                        {
                            try { service.Stop(); }
                            catch (Exception ex) when (ex is InvalidOperationException || ex is Win32Exception) { log.Add("stop not sent: " + ex.Message); }
                            if (process.WaitForExit((int)stopWait.TotalMilliseconds))
                            {
                                log.Add("process ended " + watch.ElapsedMilliseconds + " ms after the stop");
                                return log;
                            }
                            log.Add("process still running " + (int)stopWait.TotalSeconds + " s after the stop");
                        }
                        try { process.Kill(); }
                        catch (Exception ex) when (ex is InvalidOperationException || ex is Win32Exception) { log.Add("not ended: " + ex.Message); }
                        log.Add(process.WaitForExit((int)killWait.TotalMilliseconds)
                            ? "process ended (killed) after " + watch.ElapsedMilliseconds + " ms"
                            : "process still running " + (int)killWait.TotalSeconds + " s after it was ended");
                    }
                }
            }
            catch (Exception ex)
            {
                log.Add("failed: " + ex.GetType().Name + ": " + ex.Message);
            }
            return log;
        }

        /// <summary>The process id of the agent service (0 when it has none), from Win32_Service.</summary>
        private static int ServiceProcessId()
        {
            using (var searcher = new ManagementObjectSearcher("SELECT ProcessId FROM Win32_Service WHERE Name='" + AgentServiceName + "'"))
            using (var results = searcher.Get())
                foreach (ManagementObject service in results)
                    using (service)
                        return Convert.ToInt32(service["ProcessId"]);
            return 0;
        }

        /// <summary>Same rules as ConfigProtection.FolderSecurity in the service.</summary>
        private static DirectorySecurity FolderSecurity()
        {
            const InheritanceFlags all = InheritanceFlags.ContainerInherit | InheritanceFlags.ObjectInherit;
            var security = new DirectorySecurity();
            security.SetAccessRuleProtection(true, false);
            foreach (var sid in new[] { WellKnownSidType.LocalSystemSid, WellKnownSidType.BuiltinAdministratorsSid })
                security.AddAccessRule(new FileSystemAccessRule(new SecurityIdentifier(sid, null),
                    FileSystemRights.FullControl, all, PropagationFlags.None, AccessControlType.Allow));
            return security;
        }
    }
}
