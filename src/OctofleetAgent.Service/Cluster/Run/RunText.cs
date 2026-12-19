using System.Globalization;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace OctofleetAgent.Service.Cluster.Run;

/// <summary>
/// C7-1: a text of the run report in English (stored as it was - the fallback for old reports and for an agent the UI
/// does not know) and as a code with its parameters, which the UI renders in its own language (en/de/es; the templates
/// are frontend/src/locales/*.json "runText.&lt;code&gt;", en equal to the template here - a test compares them).
/// <para>The JSON node: a string (a name or a value - shown as it is), <c>{"c": code, "a": {name: node}}</c>, or
/// <c>{"j": separator, "i": [node, ...]}</c> (texts joined). A plural text's template has the forms "one" and "other",
/// chosen by its parameter <c>count</c>.</para>
/// The UI shows a translation only when its English template with these parameters gives exactly the English text: a
/// code that does not match its text is never shown, the English is.
/// </summary>
public sealed partial class Tx
{
    public string En { get; }
    /// <summary>null: a name or value, shown as it is in every language</summary>
    public JsonNode? Node { get; }

    private Tx(string en, JsonNode? node)
    {
        En = en;
        Node = node;
    }

    /// <summary>Tests only: told every code with its template(s) (one, other: a plural text) - null in the service</summary>
    public static Action<string, string, string?>? Observer;

    public static implicit operator Tx(string en) => new(en, null);

    public override string ToString() => En;

    /// <summary>A coded text: <paramref name="template"/> with {name} placeholders, each given in <paramref name="args"/>
    /// (a string or number: a value shown as it is; a Tx: a text of its own)</summary>
    public static Tx Of(string code, string template, params (string Name, object? Value)[] args)
    {
        Observer?.Invoke(code, template, null);
        var (en, a) = Fill(code, template, args);
        return new Tx(en, new JsonObject { ["c"] = code, ["a"] = a });
    }

    /// <summary>A coded text with a singular and a plural form, chosen by <paramref name="count"/> (its parameter "count")</summary>
    public static Tx Plural(string code, long count, string one, string other, params (string Name, object? Value)[] args)
    {
        Observer?.Invoke(code, one, other);
        var all = args.Prepend(("count", (object?)count)).ToArray();
        var (en, a) = Fill(code, count == 1 ? one : other, all);
        return new Tx(en, new JsonObject { ["c"] = code, ["a"] = a });
    }

    /// <summary>Texts joined with a separator; all of them names or values: one value</summary>
    public static Tx Join(string separator, IEnumerable<Tx> items)
    {
        var list = items.ToList();
        var en = string.Join(separator, list.Select(i => i.En));
        if (list.All(i => i.Node == null))
            return new Tx(en, null);
        return new Tx(en, new JsonObject { ["j"] = separator, ["i"] = new JsonArray(list.Select(NodeOf).ToArray()) });
    }

    /// <summary>A step's name (its id: "drain") as a parameter: code "step.&lt;id&gt;", the UI shows the step's own name</summary>
    public static Tx Step(string id)
    {
        Observer?.Invoke("step." + id, id, null);
        return new(id, new JsonObject { ["c"] = "step." + id, ["a"] = new JsonObject() });
    }

    public static Tx operator +(Tx a, Tx b) => Join("", new[] { a, b });

    /// <summary>A text as the report keeps it: its English and its node (null: a value)</summary>
    public static Tx From(string en, JsonNode? node) => new(en, node?.DeepClone());

    /// <summary>The report's "t" object: the coded texts by field; null when none is coded</summary>
    public static JsonObject? Texts(params (string Field, Tx? Text)[] fields)
    {
        var o = new JsonObject();
        foreach (var (field, text) in fields)
            if (text?.Node != null)
                o[field] = text.Node.DeepClone();
        return o.Count == 0 ? null : o;
    }

    /// <summary>A list of texts (details): each one's node, a value as a string; null when none is coded</summary>
    public static JsonArray? List(IEnumerable<Tx>? items)
    {
        if (items == null)
            return null;
        var list = items.ToList();
        return list.All(i => i.Node == null) ? null : new JsonArray(list.Select(NodeOf).ToArray());
    }

    private static JsonNode NodeOf(Tx t) => t.Node?.DeepClone() ?? JsonValue.Create(t.En)!;

    private static (string En, JsonObject Args) Fill(string code, string template, (string Name, object? Value)[] args)
    {
        var a = new JsonObject();
        var values = new Dictionary<string, string>(StringComparer.Ordinal);
        foreach (var (name, value) in args)
        {
            var text = value switch
            {
                Tx tx => tx,
                null => new Tx("-", null),
                IFormattable f => new Tx(f.ToString(null, CultureInfo.InvariantCulture), null),
                _ => new Tx(value.ToString() ?? "", null),
            };
            values[name] = text.En;
            a[name] = NodeOf(text);
        }
        // one pass: a value that contains "{x}" is never filled again
        var en = Placeholder().Replace(template, m => values.TryGetValue(m.Groups[1].Value, out var v)
            ? v : throw new ArgumentException($"run text {code}: no value for {{{m.Groups[1].Value}}}"));
        return (en, a);
    }

    [GeneratedRegex(@"\{([A-Za-z][A-Za-z0-9]*)\}")]
    private static partial Regex Placeholder();
}
