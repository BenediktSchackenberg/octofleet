using System.ServiceProcess;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Inventory;

/// <summary>Reads the Windows Update client configuration on the node (UpdateClientConfig has the rules):
/// HKLM registry, the Group Policy registry files, the Windows Update Agent COM objects and the service
/// control manager. No PowerShell, no WMI, nothing written.</summary>
public static class UpdateClientCollector
{
    private static readonly Serilog.ILogger Log = Serilog.Log.ForContext(typeof(UpdateClientCollector));

    public static UpdateClientInfo Collect()
    {
        try
        {
            var info = UpdateClientConfig.Build(new WindowsSource());
            if (info.Errors.Count > 0) Log.Debug("Update client configuration: parts not readable: {Errors}", string.Join("; ", info.Errors));
            return info;
        }
        catch (Exception ex)
        {
            Log.Debug("Update client configuration not readable: {Error}", ex.Message);
            return new UpdateClientInfo { Errors = { UpdateClientConfig.Clip(ex.Message) ?? "error" } };
        }
    }

    private sealed class WindowsSource : IUpdateClientSource
    {
        // Registry.pol files larger than this are not read (a normal one has a few KB)
        private const long MaxPolicyFile = 4 * 1024 * 1024;
        private const int MaxCachedGpos = 200;

        public IReadOnlyDictionary<string, object?>? RegistryValues(string path)
        {
            using var key = Registry.LocalMachine.OpenSubKey(path);
            if (key == null) return null;
            var values = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
            foreach (var name in key.GetValueNames())
            {
                // one unreadable value does not lose the key
                try { values[name] = key.GetValue(name, null, RegistryValueOptions.DoNotExpandEnvironmentNames); }
                catch { values[name] = null; }
            }
            return values;
        }

        public IReadOnlyList<string> RegistrySubKeys(string path)
        {
            using var key = Registry.LocalMachine.OpenSubKey(path);
            return key?.GetSubKeyNames() ?? Array.Empty<string>();
        }

        public bool RegistryKeyExists(string path)
        {
            using var key = Registry.LocalMachine.OpenSubKey(path);
            return key != null;
        }

        public byte[]? LocalPolicyFile()
        {
            var path = Path.Combine(Environment.SystemDirectory, "GroupPolicy", "Machine", "Registry.pol");
            return ReadSmall(path);
        }

        /// <summary>Group Policy caching keeps the files of the domain GPOs it applied under
        /// %SystemRoot%\System32\GroupPolicy\DataStore\0\sysvol\&lt;domain&gt;\Policies\&lt;GUID&gt;\Machine</summary>
        public IReadOnlyList<byte[]>? DomainPolicyFiles()
        {
            var sysvol = Path.Combine(Environment.SystemDirectory, "GroupPolicy", "DataStore", "0", "sysvol");
            if (!Directory.Exists(sysvol)) return null;
            var files = new List<byte[]>();
            foreach (var domain in Directory.EnumerateDirectories(sysvol))
            {
                var policies = Path.Combine(domain, "Policies");
                if (!Directory.Exists(policies)) continue;
                foreach (var gpo in Directory.EnumerateDirectories(policies).Take(MaxCachedGpos))
                {
                    var file = ReadSmall(Path.Combine(gpo, "Machine", "Registry.pol"));
                    if (file != null) files.Add(file);
                }
            }
            return files;
        }

        private static byte[]? ReadSmall(string path)
        {
            var fi = new FileInfo(path);
            if (!fi.Exists || fi.Length > MaxPolicyFile) return null;
            return File.ReadAllBytes(path);
        }

        public object? CreateCom(string progId)
        {
            var type = Type.GetTypeFromProgID(progId);
            return type == null ? null : Activator.CreateInstance(type);
        }

        public WindowsServiceState? Service(string name)
        {
            try
            {
                using var sc = new ServiceController(name);
                var state = new WindowsServiceState { Name = name, Installed = true };
                try { state.State = sc.Status.ToString(); } catch (InvalidOperationException) { return null; }  // not installed
                try { state.StartType = sc.StartType.ToString(); } catch { /* no access: state only */ }
                return state;
            }
            catch (InvalidOperationException)
            {
                return null;
            }
        }
    }
}
