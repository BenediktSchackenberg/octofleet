using System.Reflection;
using System.Runtime.InteropServices;
using Microsoft.Win32;

namespace OctofleetAgent.Service.Inventory;

/// <summary>Reads what AgentInstallation needs on Windows: HKLM, Windows Installer (COM, no WMI - Win32_Product
/// would trigger a consistency check of every MSI) and the cached Group Policy Preferences files.</summary>
public sealed class WindowsAgentInstallSource : IAgentInstallSource
{
    private const int MaxValues = 200;
    private const int MaxGppFiles = 200;
    private const long MaxGppFileBytes = 512 * 1024;

    public IReadOnlyDictionary<string, object?>? RegistryValues(string path)
    {
        using var key = Registry.LocalMachine.OpenSubKey(path);
        if (key == null) return null;
        var values = new Dictionary<string, object?>(StringComparer.OrdinalIgnoreCase);
        foreach (var name in key.GetValueNames().Take(MaxValues)) values[name] = key.GetValue(name);
        return values;
    }

    public IEnumerable<string> RegistrySubKeys(string path)
    {
        using var key = Registry.LocalMachine.OpenSubKey(path);
        return key?.GetSubKeyNames() ?? Array.Empty<string>();
    }

    public IEnumerable<string> MsiRelatedProducts(string upgradeCode)
    {
        var installer = Installer();
        if (installer == null) return Array.Empty<string>();
        try
        {
            var list = installer.GetType().InvokeMember("RelatedProducts", BindingFlags.GetProperty, null, installer, new object[] { upgradeCode });
            if (list == null) return Array.Empty<string>();
            try
            {
                var count = (int)list.GetType().InvokeMember("Count", BindingFlags.GetProperty, null, list, null)!;
                var codes = new List<string>();
                for (var i = 0; i < Math.Min(count, 10); i++)
                    if (list.GetType().InvokeMember("Item", BindingFlags.GetProperty, null, list, new object[] { i }) is string code)
                        codes.Add(code);
                return codes;
            }
            finally { Marshal.FinalReleaseComObject(list); }
        }
        finally { Marshal.FinalReleaseComObject(installer); }
    }

    public string? MsiProductInfo(string productCode, string property)
    {
        var installer = Installer();
        if (installer == null) return null;
        try
        {
            return installer.GetType().InvokeMember("ProductInfo", BindingFlags.GetProperty, null, installer,
                new object[] { productCode, property }) as string;
        }
        catch (TargetInvocationException) { return null; }  // unknown product or property
        finally { Marshal.FinalReleaseComObject(installer); }
    }

    public IEnumerable<(string Gpo, string File, string Text)> GppFiles()
    {
        var history = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.CommonApplicationData), "Microsoft", "Group Policy", "History");
        if (!Directory.Exists(history)) yield break;
        var read = 0;
        foreach (var gpoDir in Directory.EnumerateDirectories(history))
        {
            var preferences = Path.Combine(gpoDir, "Machine", "Preferences");
            if (!Directory.Exists(preferences)) continue;
            foreach (var file in Directory.EnumerateFiles(preferences, "*.xml", SearchOption.AllDirectories))
            {
                if (read++ >= MaxGppFiles) yield break;
                string? text = null;
                try { if (new FileInfo(file).Length <= MaxGppFileBytes) text = File.ReadAllText(file); }
                catch (IOException) { }
                catch (UnauthorizedAccessException) { }
                if (text != null) yield return (Path.GetFileName(gpoDir), Path.GetFileName(file), text);
            }
        }
    }

    private static object? Installer()
    {
        var type = Type.GetTypeFromProgID("WindowsInstaller.Installer");
        return type == null ? null : Activator.CreateInstance(type);
    }
}
