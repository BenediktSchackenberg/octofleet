using System;
using System.Collections.Generic;
using System.IO;
using System.Security.AccessControl;
using System.Security.Principal;
using System.Text;
using WixToolset.Dtf.WindowsInstaller;

namespace OctofleetAgent.Installer.CustomActions
{
    public class CustomActions
    {
        /// <summary>The properties WriteConfigFile gets (CustomActionData of the deferred action)</summary>
        public static readonly string[] PassedProperties = { "SERVER_URL", "API_KEY", "DISPLAY_NAME", "PUSH_INTERVAL", "CONFIGDIR" };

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
                foreach (var name in new[] { "SERVER_URL", "API_KEY", "DISPLAY_NAME", "PUSH_INTERVAL" })
                    if (!string.IsNullOrWhiteSpace(get(name))) passed.Add(name);

                var configPath = Path.Combine(configDir, ConfigFile.FileName);
                if (passed.Count == 0)
                {
                    session.Log("WriteConfigFile: no SERVER_URL, API_KEY, DISPLAY_NAME or PUSH_INTERVAL passed; " +
                                (File.Exists(configPath) ? "keeping " + configPath : "no config written"));
                    return ActionResult.Success;
                }

                var existing = File.Exists(configPath) ? File.ReadAllText(configPath) : null;
                bool replacedInvalid;
                var json = ConfigFile.Merge(existing, get("SERVER_URL"), get("API_KEY"), get("DISPLAY_NAME"),
                    get("PUSH_INTERVAL"), out replacedInvalid);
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
