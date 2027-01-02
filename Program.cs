using System.Diagnostics;
using System.Reflection.PortableExecutable;
using System.Reflection.Metadata;
using System.Text.Json;
using Microsoft.CodeAnalysis;
using Microsoft.CodeAnalysis.CSharp.Syntax;
using Microsoft.CodeAnalysis.FindSymbols;
using Microsoft.CodeAnalysis.CSharp;
using Microsoft.CodeAnalysis.Text;
using System.Xml.Linq;
using Microsoft.CodeAnalysis.Operations;

if (args.Length == 1 && args[0] is "--help" or "-h" or "help")
{
    Console.WriteLine("xanylizer deepfull [project] [--target Type]  Rebuild analysis from scratch. See deepfull --help.");
    Console.WriteLine("xanylizer index-all [root] [--dry-run] [--skip-fresh]  Index projects under a directory.");
    Console.WriteLine("Project: index, diagnostics, designer, designer-move, designer-validate, refs, members, inheritance");
    Console.WriteLine("Python: syntax-index, syntax, preprocess, type-catalog, type-uses, method-candidates, parameter-refs, named-preview, named-apply-python, safe-cast-preview, safe-cast-apply-python, designer-scan, designer-move-python, files, projects, project-info, project-evidence, query, findusage, external-index, external-plan, external-findusage, structural-query, candidate-build, candidate-query, context, capabilities, replace, literal, align, codex-audit");
    Console.WriteLine("Roslyn: replace --named-arguments add|check|remove --project FILE.csproj [--file FILE] [--preview | --apply SHA256] [--diff]");
    Console.WriteLine("Roslyn: replace --safe-get-object-value --project FILE.csproj [--preview | --apply SHA256]");
    Console.WriteLine("Roslyn templates: replace --list-rules | replace --template-rule RULE --project FILE.csproj [--file FILE | --directory DIR] [--preview | --apply SHA256]");
    return 0;
}

if (args.Length > 0 && args[0] == "replace" && (args.Contains("--template-rule") || args.Contains("--list-rules")))
{
    try
    {
        var options = TemplateReplacement.Parse(args.Skip(1).ToArray());
        if (options.Project.Length == 0) return 0;
        using var workspace = new AdhocWorkspace();
        var failures = new System.Collections.Concurrent.ConcurrentQueue<string>();
        workspace.WorkspaceFailed += (_, e) =>
        {
            if (e.Diagnostic.Kind == WorkspaceDiagnosticKind.Failure) failures.Enqueue(e.Diagnostic.Message);
        };
        var loaded = await LoadProject(workspace, options.Project);
        var compilation = await loaded.Project.GetCompilationAsync()
            ?? throw new InvalidOperationException("Could not load compilation.");
        if (!failures.IsEmpty) throw new InvalidOperationException(string.Join("\n", failures));
        return TemplateReplacement.Run(compilation, options);
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine(ex.Message);
        return 1;
    }
}

if (args.Length > 0 && args[0] == "replace" && (args.Contains("--safe-get-object-value") || args.Contains("--named-arguments")))
{
    try
    {
        return await RunSafeReplacement(args.Skip(1).ToArray());
    }
    catch (Exception ex)
    {
        Console.Error.WriteLine(ex);
        return 1;
    }
}

bool pythonIndex = false;
if (args.Length > 0 && args[0] == "index" && args.Contains("--engine"))
{
    int position = Array.IndexOf(args, "--engine");
    if (args.Count(a => a == "--engine") != 1 || position + 1 >= args.Length ||
        args[position + 1] is not ("python" or "roslyn"))
    {
        Console.Error.WriteLine("Use --engine python or --engine roslyn.");
        return 2;
    }
    pythonIndex = args[position + 1] == "python";
    if (!pythonIndex) args = args.Where((_, i) => i != position && i != position + 1).ToArray();
}

if (pythonIndex || args.Length > 0 && args[0] is "deepfull" or "index-all" or "syntax-index" or "syntax" or "preprocess" or "type-catalog" or "type-uses" or "method-candidates" or "parameter-refs" or "named-preview" or "named-apply-python" or "safe-cast-preview" or "safe-cast-apply-python" or "designer-scan" or "designer-move-python" or "files" or "projects" or "project-info" or "project-evidence" or "query" or "findusage" or "external-index" or "external-plan" or "external-findusage" or "structural-query" or "candidate-build" or "candidate-query" or "context" or "capabilities" or "replace" or "literal" or "align" or "codex-audit")
{
    ProcessStartInfo start = PythonStartInfo();
    start.UseShellExecute = false;
    if (args[0] is "designer-move-python" or "named-apply-python" or "safe-cast-apply-python")
        start.Environment["XANYLIZER_VALIDATOR_DLL"] = System.Reflection.Assembly.GetExecutingAssembly().Location;
    if (args[0] is "deepfull" or "index-all")
        start.Environment["XANYLIZER_DLL"] = System.Reflection.Assembly.GetExecutingAssembly().Location;
    start.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "xanylizer.py"));
    foreach (string arg in args) start.ArgumentList.Add(arg);
    try
    {
        using Process process = Process.Start(start)!;
        await process.WaitForExitAsync();
        return process.ExitCode;
    }
    catch (System.ComponentModel.Win32Exception ex)
    {
        Console.Error.WriteLine("Could not start Python: " + ex.Message + ". Install Python 3 or set XANYLIZER_PYTHON.");
        return 1;
    }
}
if (args.Length > 0 && args[0] is "index" or "diagnostics" or "refs" or "members" or "inheritance" or "designer" or "designer-move" or "designer-validate" or "named-validate")
{
    string[] projects = Directory.GetFiles(Environment.CurrentDirectory, "*.csproj").Concat(Directory.GetDirectories(Environment.CurrentDirectory, "*.xcodeproj")).ToArray();
    string cppProject = Path.Combine(Environment.CurrentDirectory, "platformio.ini");
    string cppDatabase = Path.Combine(Environment.CurrentDirectory, "compile_commands.json");
    if (File.Exists(cppProject)) projects = projects.Append(cppProject).ToArray();
    else if (File.Exists(cppDatabase)) projects = projects.Append(cppDatabase).ToArray();
    bool explicitPath = args.Length > 1 && (args[1].EndsWith(".csproj", StringComparison.OrdinalIgnoreCase) || args[1].TrimEnd(Path.DirectorySeparatorChar, Path.AltDirectorySeparatorChar).EndsWith(".xcodeproj", StringComparison.OrdinalIgnoreCase) || IsCppProject(args[1]));
    if (!explicitPath && projects.Length != 1)
    {
        Console.Error.WriteLine("Specify a .csproj, .xcodeproj, platformio.ini or compile_commands.json path; current directory must contain exactly one project for automatic discovery.");
        return 2;
    }
    args = explicitPath ? new[] { args[1], args[0] }.Concat(args.Skip(2)).ToArray()
        : new[] { projects[0], args[0] }.Concat(args.Skip(1)).ToArray();
}
try
{
    return await Run(args);
}
catch (Exception ex)
{
    Console.Error.WriteLine(ex.Message);
    return 1;
}

static async Task<int> RunSafeReplacement(string[] args)
{
    var options = SafeReplacement.Parse(args);
    using var workspace = new AdhocWorkspace();
    var failures = new System.Collections.Concurrent.ConcurrentQueue<string>();
    workspace.WorkspaceFailed += (_, e) =>
    {
        if (e.Diagnostic.Kind == WorkspaceDiagnosticKind.Failure) failures.Enqueue(e.Diagnostic.Message);
    };
    var loaded = await LoadProject(workspace, options.Project);
    var compilation = await loaded.Project.GetCompilationAsync()
        ?? throw new InvalidOperationException("Could not load compilation.");
    if (!failures.IsEmpty)
        throw new InvalidOperationException(string.Join("\n", failures));
    return SafeReplacement.Run(compilation, options);
}

static ProcessStartInfo PythonStartInfo()
{
    string python = Environment.GetEnvironmentVariable("XANYLIZER_PYTHON")
        ?? (OperatingSystem.IsWindows() ? "python" : "python3");
    var start = new ProcessStartInfo(python) { UseShellExecute = false };
    start.Environment["PYTHONUTF8"] = "1";
    return start;
}

static async Task<int> Run(string[] args)
{
    if (args.Length < 2 || args[1] is not ("refs" or "members" or "inheritance" or "diagnostics" or "index" or "designer" or "designer-move" or "designer-validate" or "named-validate" or "safe-cast-validate"))
    {
        Console.Error.WriteLine("Usage: Xanylizer <project.csproj|project.xcodeproj|platformio.ini|compile_commands.json> <refs|members|inheritance|diagnostics|index|designer|designer-move> [fully qualified type or member ...]");
        return 2;
    }

    string path = Path.TrimEndingDirectorySeparator(Path.GetFullPath(args[0]));
    if (args.Contains("--external-oracle", StringComparer.Ordinal) &&
        (args[1] != "index" || !path.EndsWith(".csproj", StringComparison.OrdinalIgnoreCase)))
    {
        Console.Error.WriteLine("--external-oracle requires Roslyn C# index.");
        return 2;
    }
    if (IsCppProject(path))
    {
        if (args[1] != "index")
        {
            Console.Error.WriteLine("For C/C++, run index then use query commands.");
            return 2;
        }
        return await IndexCpp(path);
    }
    if (path.EndsWith(".xcodeproj", StringComparison.OrdinalIgnoreCase))
    {
        if (args[1] != "index")
        {
            Console.Error.WriteLine("For iOS, run index then use query commands.");
            return 2;
        }
        return await IndexIos(path);
    }
    string root = Path.GetDirectoryName(path)!;
    string command = args[1];
    string[] targets = args.Skip(2).ToArray();
    bool externalOracle = command == "index" && targets.Contains("--external-oracle", StringComparer.Ordinal);
    if (externalOracle && (targets.Length != 1 || Environment.GetEnvironmentVariable("XANYLIZER_DEEPFULL") == "1"))
    {
        Console.Error.WriteLine("Use index PROJECT.csproj --external-oracle by itself for the verification sidecar.");
        return 2;
    }
    if (command is not ("diagnostics" or "index" or "designer") && targets.Length == 0) return 2;

    var totalTimer = Stopwatch.StartNew();
    var phaseTimer = Stopwatch.StartNew();
    var stateSource = command is "index" or "designer" ? IndexV2.GetStateSource(root) : null;
    double stateSeconds = phaseTimer.Elapsed.TotalSeconds;
    phaseTimer.Restart();
    using AdhocWorkspace workspace = new AdhocWorkspace();
    var diagnosticsWorkspace = new System.Collections.Concurrent.ConcurrentQueue<string>();
    workspace.WorkspaceFailed += (_, e) => diagnosticsWorkspace.Enqueue(e.Diagnostic.Message);
    var loaded = await LoadProject(workspace, path);
    Project project = loaded.Project;
    double loadSeconds = phaseTimer.Elapsed.TotalSeconds;
    phaseTimer.Restart();
    var compilation = (await project.GetCompilationAsync())!;
    double compilationSeconds = phaseTimer.Elapsed.TotalSeconds;
    phaseTimer.Restart();
    // External oracle reuse is a distinct, explicitly requested trusted
    // bundle. Normal cache and normal external-oracle behavior are unchanged.
    bool externalCache = externalOracle && Environment.GetEnvironmentVariable("XANYLIZER_EXTERNAL_ORACLE_CACHE") == "1";
    bool externalProbe = Environment.GetEnvironmentVariable("XANYLIZER_EXTERNAL_ORACLE_PROBE_ONLY") == "1";
    if (externalProbe && !externalCache)
    {
        Console.Error.WriteLine("External oracle probe requires explicit external cache mode.");
        return 1;
    }
    bool cacheEnabled = command == "index" && Environment.GetEnvironmentVariable("XANYLIZER_INDEX_PROJECT") == null &&
        (externalCache || !externalOracle && (Environment.GetEnvironmentVariable("XANYLIZER_CSHARP_CACHE") is null or "1"));
    string? cacheKey = cacheEnabled && !stateSource!.IsDirty && diagnosticsWorkspace.IsEmpty
        ? IndexV2.CSharpCacheKey(path, compilation, loaded.Arguments) : null;
    if (cacheKey != null && (!externalCache || ExternalMemberOracle.CanReuse(root, cacheKey, stateSource!,
            Environment.GetEnvironmentVariable("XANYLIZER_EXTERNAL_ORACLE_EXPECTED_SHA256"))) &&
            IndexV2.TryReuseCSharp(root, cacheKey, stateSource!, externalCache) &&
            (!externalCache || cacheKey == IndexV2.CSharpCacheKey(path, compilation, loaded.Arguments) &&
                ExternalMemberOracle.CanReuse(root, cacheKey, stateSource!,
                    Environment.GetEnvironmentVariable("XANYLIZER_EXTERNAL_ORACLE_EXPECTED_SHA256"))))
    {
        if (externalCache) Console.Error.WriteLine("C#: external oracle cache hit; exact sidecar verified");
        if (externalProbe)
        {
            Console.Error.WriteLine("C#: external oracle probe only; no output publication");
            return 0;
        }
        BuildLookup(root);
        UpdateAgents(root, "C#", path);
        Console.Error.WriteLine(FormattableString.Invariant($"C# total seconds: {totalTimer.Elapsed.TotalSeconds:F3}"));
        return 0;
    }
    if (externalProbe)
    {
        Console.Error.WriteLine("External oracle probe cache miss; no semantic export or output publication.");
        return 1;
    }
    if (cacheEnabled) Console.Error.WriteLine("C#: whole index cache miss; full analysis");
    var diagnosticsCompiler = compilation.GetDiagnostics()
        .Where(d => d.Severity == DiagnosticSeverity.Error)
        .Select(d => new { d.Id, Message = d.GetMessage(), Location = d.Location.ToString() }).ToArray();

    double diagnosticsSeconds = phaseTimer.Elapsed.TotalSeconds;
    if (command == "designer-validate")
        return DesignerValidation.Run(compilation, root, targets, diagnosticsCompiler.Length > 0 || !diagnosticsWorkspace.IsEmpty);
    if (command == "named-validate")
        return NamedArguments.Validate(compilation, root, targets, diagnosticsCompiler.Length > 0 || !diagnosticsWorkspace.IsEmpty);
    if (command == "safe-cast-validate")
        return SafeCastValidation.Run(compilation, root, targets, diagnosticsCompiler.Length > 0 || !diagnosticsWorkspace.IsEmpty);
    if (command == "designer-move")
        return DesignerControls.Move(compilation, root, targets, diagnosticsCompiler.Length > 0 || !diagnosticsWorkspace.IsEmpty);
    if (command == "designer")
        return DesignerMining.Write(compilation, root, Path.GetFileName(path), diagnosticsWorkspace.ToArray(), diagnosticsCompiler, stateSource!);


    if (command == "index")
    {
        Console.Error.WriteLine(FormattableString.Invariant($"C# profile seconds: source_state={stateSeconds:F3}, load={loadSeconds:F3}, compilation={compilationSeconds:F3}, diagnostics={diagnosticsSeconds:F3}"));
        if (externalOracle && (stateSource!.IsDirty || diagnosticsCompiler.Length != 0 || !diagnosticsWorkspace.IsEmpty))
        {
            Console.Error.WriteLine("External member oracle requires a clean source tree and clean compilation.");
            return 1;
        }
        string? oracleInputs = externalOracle ? IndexV2.CSharpCacheKey(path, compilation, loaded.Arguments) : null;
        if (externalOracle && oracleInputs == null)
        {
            Console.Error.WriteLine("External member oracle requires verifiable compiler inputs.");
            return 1;
        }
        int result = ExportIndex(compilation, root, path, diagnosticsWorkspace.ToArray(), diagnosticsCompiler, stateSource!,
            externalOracle ? oracleInputs : null, loaded.Arguments);
        if (result == 0)
        {
            if (cacheKey != null && diagnosticsCompiler.Length == 0 && diagnosticsWorkspace.IsEmpty &&
                cacheKey == IndexV2.CSharpCacheKey(path, compilation, loaded.Arguments))
                IndexV2.SaveCSharpCache(root, cacheKey, stateSource!, externalCache);
            if (Environment.GetEnvironmentVariable("XANYLIZER_DEEPFULL") == "1")
                return DesignerMining.Write(compilation, root, Path.GetFileName(path), diagnosticsWorkspace.ToArray(), diagnosticsCompiler, stateSource!);
            BuildLookup(root);
            UpdateAgents(root, "C#", path);
        }
        Console.Error.WriteLine(FormattableString.Invariant($"C# total seconds: {totalTimer.Elapsed.TotalSeconds:F3}"));
        return result;
    }
    var types = GetTypes(compilation.Assembly.GlobalNamespace).ToArray();
    var results = new List<object>();
    foreach (string target in targets)
    {
        var symbols = types.SelectMany<INamedTypeSymbol, ISymbol>(t => command == "refs" ? t.GetMembers() : new ISymbol[] { t })
            .Where(s => s.ToDisplayString() == target ||
                (command == "refs" ? s.ContainingType.Name + "." + s.Name : s.Name) == target ||
                (command == "refs" && s.ContainingType.ToDisplayString() + "." + s.Name == target))
            .ToArray();

        if (symbols.Length == 0)
        {
            results.Add(new { Target = target, Status = "NotFound" });
            continue;
        }

        foreach (var symbol in symbols)
        {
            var declarations = symbol.Locations.Where(l => l.IsInSource).Select(l => GetLocation(l, root)).ToArray();
            if (command == "members")
            {
                results.Add(new { Target = target, Symbol = symbol.ToDisplayString(), Declarations = declarations,
                    Members = ((INamedTypeSymbol)symbol).GetMembers().Where(m => !m.IsImplicitlyDeclared)
                        .Select(m => new { Symbol = m.ToDisplayString(), Kind = m.Kind.ToString(),
                            Locations = m.Locations.Where(l => l.IsInSource).Select(l => GetLocation(l, root)) }) });
            }
            else if (command == "inheritance")
            {
                var type = (INamedTypeSymbol)symbol;
                results.Add(new { Target = target, Symbol = type.ToDisplayString(), Declarations = declarations,
                    BaseType = type.BaseType?.ToDisplayString(),
                    Interfaces = type.AllInterfaces.Select(i => i.ToDisplayString()),
                    Derived = types.Where(t => IsDerived(t, type)).Select(t => t.ToDisplayString()) });
            }
            else if (command == "refs")
            {
                var references = new List<object>();
                foreach (var group in await SymbolFinder.FindReferencesAsync(symbol, project.Solution))
                foreach (var reference in group.Locations)
                {
                    var model = (await reference.Document.GetSemanticModelAsync())!;
                    var syntax = (await reference.Document.GetSyntaxRootAsync())!;
                    var node = syntax.FindNode(reference.Location.SourceSpan, getInnermostNodeForTie: true);
                    var owner = model.GetEnclosingSymbol(node.SpanStart);
                    var expression = node.AncestorsAndSelf().OfType<ExpressionSyntax>().FirstOrDefault() ?? node;
                    if (expression.Parent is MemberAccessExpressionSyntax access && access.Name == expression)
                        expression = access;
                    else if (expression.Parent is MemberBindingExpressionSyntax binding && binding.Name == expression)
                        expression = binding;
                    var operation = model.GetOperation(expression);
                    if (operation == null && expression is MemberBindingExpressionSyntax)
                    {
                        if (expression.Parent is InvocationExpressionSyntax conditionalCall && conditionalCall.Expression == expression)
                            operation = model.GetOperation(conditionalCall);
                        else if (expression.Parent is ConditionalAccessExpressionSyntax conditional && conditional.WhenNotNull == expression)
                            operation = (model.GetOperation(conditional) as IConditionalAccessOperation)?.WhenNotNull;
                    }
                    string kind = GetKind(operation);
                    references.Add(new { Definition = group.Definition.ToDisplayString(),
                        Location = GetLocation(reference.Location, root),
                        Class = owner?.ContainingType?.ToDisplayString(),
                        Member = owner?.ToDisplayString(), Expression = expression.ToString(),
                        Kind = kind, reference.IsImplicit });
                }
                results.Add(new { Target = target, Symbol = symbol.ToDisplayString(), Declarations = declarations, References = references });
            }
        }
    }

    string output = Path.Combine(root, "analysis-out", command switch
    {
        "refs" => "references.json",
        _ => command + ".json"
    });
    Directory.CreateDirectory(Path.GetDirectoryName(output)!);
    await File.WriteAllTextAsync(output, JsonSerializer.Serialize(new
    {
        Commit = IndexV2.GetStateSource(root).Commit,
        IsDirty = IndexV2.GetStateSource(root).IsDirty,
        Project = Path.GetFileName(path),
        WorkspaceDiagnostics = diagnosticsWorkspace.ToArray(),
        CompilerErrors = diagnosticsCompiler,
        Results = results
    }, new JsonSerializerOptions { WriteIndented = true }));
    Console.WriteLine(output);
    return diagnosticsCompiler.Length > 0 || diagnosticsWorkspace.Count > 0 ||
        targets.Any(t => !types.Any(type => command == "refs"
            ? type.GetMembers().Any(m => m.ToDisplayString() == t || type.Name + "." + m.Name == t || type.ToDisplayString() + "." + m.Name == t)
            : type.Name == t || type.ToDisplayString() == t)) ? 1 : 0;
}

static async Task<(Project Project, string[] Arguments)> LoadProject(AdhocWorkspace workspace, string path)
{
    string root = Path.GetDirectoryName(path)!;
    string msbuild = Environment.GetEnvironmentVariable("XANYLIZER_MSBUILD") ?? "";
    // Legacy .NET Framework projects use Visual Studio's full MSBuild/NuGet targets on Windows.
    var projectXml = XDocument.Load(path).Root!;
    bool legacy = projectXml.Attribute("Sdk") == null &&
        !projectXml.Elements().Any(e => e.Name.LocalName == "Sdk" ||
            (e.Name.LocalName == "Import" && e.Attribute("Sdk") != null)) &&
        projectXml.Descendants().Any(e => e.Name.LocalName == "TargetFrameworkVersion");
    if (msbuild.Length == 0 && legacy && OperatingSystem.IsWindows())
    {
        string vswhere = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86),
            "Microsoft Visual Studio", "Installer", "vswhere.exe");
        if (File.Exists(vswhere))
        {
            var locate = new ProcessStartInfo(vswhere)
            {
                UseShellExecute = false,
                RedirectStandardOutput = true
            };
            foreach (string arg in new[] { "-latest", "-products", "*", "-requires",
                "Microsoft.Component.MSBuild", "-find", @"MSBuild\Current\Bin\MSBuild.exe" })
                locate.ArgumentList.Add(arg);
            using var finder = Process.Start(locate)!;
            string found = await finder.StandardOutput.ReadToEndAsync();
            await finder.WaitForExitAsync();
            if (finder.ExitCode == 0)
                msbuild = found.Split(new[] { '\r', '\n' }, StringSplitOptions.RemoveEmptyEntries)
                    .Select(s => s.Trim()).FirstOrDefault(File.Exists) ?? "";
        }
    }
    bool useDotnet = msbuild.Length == 0;
    if (useDotnet) msbuild = "dotnet";
    Console.Error.WriteLine("C#: MSBuild = " + (useDotnet ? "dotnet msbuild" : msbuild));
    if (legacy && useDotnet && OperatingSystem.IsWindows())
        Console.Error.WriteLine("C#: Visual Studio MSBuild not found; legacy reference resolution may be incomplete.");
    string[] common = [path, "-nologo", "-verbosity:quiet", "-property:Configuration=Debug"];
    async Task<JsonDocument> Evaluate(params string[] switches)
    {
        ProcessStartInfo start = new ProcessStartInfo(msbuild);
        if (useDotnet) start.ArgumentList.Add("msbuild");
        start.WorkingDirectory = root;
        start.UseShellExecute = false;
        start.RedirectStandardOutput = true;
        start.RedirectStandardError = true;
        foreach (string arg in common.Concat(switches)) start.ArgumentList.Add(arg);
        using Process process = Process.Start(start)!;
        Task<string> outputTask = process.StandardOutput.ReadToEndAsync();
        Task<string> errorTask = process.StandardError.ReadToEndAsync();
        await process.WaitForExitAsync();
        string output = await outputTask;
        string error = await errorTask;
        if (process.ExitCode != 0)
            throw new InvalidOperationException("MSBuild failed. Restore dependencies and verify the project SDK.\n" + output + "\n" + error);
        int first = output.IndexOf('{');
        int last = output.LastIndexOf('}');
        if (first < 0 || last < first)
            throw new InvalidOperationException("MSBuild did not return project data.\n" + output + "\n" + error);
        return JsonDocument.Parse(output[first..(last + 1)]);
    }

    using JsonDocument evaluation = await Evaluate("-getProperty:TargetFramework,TargetFrameworks,AssemblyName");
    JsonElement properties = evaluation.RootElement.GetProperty("Properties");
    string framework = properties.GetProperty("TargetFramework").GetString() ?? "";
    string frameworks = properties.GetProperty("TargetFrameworks").GetString() ?? "";
    if (framework.Length == 0 && frameworks.Length > 0)
    {
        framework = frameworks.Split(';', StringSplitOptions.RemoveEmptyEntries)[0];
        Console.Error.WriteLine("Multi-target project: indexing " + framework);
    }

    List<string> switches = new List<string>();
    switches.Add("-target:Compile");
    switches.Add("-property:DesignTimeBuild=true");
    switches.Add("-property:BuildingInsideVisualStudio=true");
    switches.Add("-property:SkipCompilerExecution=true");
    switches.Add("-property:ProvideCommandLineArgs=true");
    switches.Add("-property:BuildProjectReferences=false");
    if (framework.Length > 0) switches.Add("-property:TargetFramework=" + framework);

    // MSBuild's JSON item formatter treats compiler switches as paths on full-framework
    // MSBuild (e.g. /nowarn:...), causing MSB1025. Export arguments as plain lines instead.
    string temp = Path.Combine(Path.GetTempPath(), "Xanylizer-" + Guid.NewGuid().ToString("N"));
    Directory.CreateDirectory(temp);
    string targets = Path.Combine(temp, "Xanylizer.targets");
    string argumentsFile = Path.Combine(temp, "arguments.txt");
    JsonDocument result;
    string[] arguments;
    try
    {
        XNamespace ns = "http://schemas.microsoft.com/developer/msbuild/2003";
        new XDocument(new XElement(ns + "Project",
            new XElement(ns + "Target", new XAttribute("Name", "XanylizerExportArguments"),
                new XAttribute("AfterTargets", "Compile"),
                new XElement(ns + "WriteLinesToFile",
                    new XAttribute("File", argumentsFile),
                    new XAttribute("Lines", "@(CscCommandLineArgs)"),
                    new XAttribute("Overwrite", "true"),
                    new XAttribute("Encoding", "UTF-8"))))).Save(targets);
        switches.Add("-property:CustomAfterMicrosoftCommonTargets=" + targets);
        switches.Add("-getItem:ReferencePath");
        result = await Evaluate(switches.ToArray());
        arguments = File.ReadAllLines(argumentsFile);
    }
    finally
    {
        Directory.Delete(temp, true);
    }
    using var resolvedReferences = result;
    if (arguments.Length == 0)
        throw new InvalidOperationException("MSBuild returned no C# compiler arguments. Check project build configuration.");

    string name = Path.GetFileNameWithoutExtension(path);
    ProjectInfo info = CommandLineProject.CreateProjectInfo(name, LanguageNames.CSharp, arguments, root, workspace);
    // Only use MSBuild-resolved compile references, never scan arbitrary DLL directories.
    // Preserve aliases and embed-interop metadata already present in compiler arguments.
    var comparer = OperatingSystem.IsWindows() ? StringComparer.OrdinalIgnoreCase : StringComparer.Ordinal;
    var existing = new HashSet<string>(info.MetadataReferences.OfType<PortableExecutableReference>()
        .Where(r => r.FilePath != null).Select(r => Path.GetFullPath(r.FilePath!, root)), comparer);
    var additional = new List<MetadataReference>();
    int missing = 0;
    foreach (var item in result.RootElement.GetProperty("Items").GetProperty("ReferencePath").EnumerateArray())
    {
        string file = Path.GetFullPath(item.GetProperty("Identity").GetString()!, root);
        if (existing.Contains(file)) continue;
        if (!File.Exists(file))
        {
            missing++;
            Console.Error.WriteLine("C#: missing resolved reference: " + file);
            continue;
        }
        string aliases = item.TryGetProperty("Aliases", out var aliasValue) ? aliasValue.GetString() ?? "" : "";
        bool embed = item.TryGetProperty("EmbedInteropTypes", out var embedValue) &&
            string.Equals(embedValue.GetString(), "true", StringComparison.OrdinalIgnoreCase);
        var referenceProperties = MetadataReferenceProperties.Assembly.WithAliases(
            System.Collections.Immutable.ImmutableArray.CreateRange(aliases.Split(
                new[] { ',', ';' }, StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)))
            .WithEmbedInteropTypes(embed);
        additional.Add(MetadataReference.CreateFromFile(file, referenceProperties));
        existing.Add(file);
    }
    int compilerReferenceCount = info.MetadataReferences.Count();
    info = info.WithMetadataReferences(info.MetadataReferences.Concat(additional));
    Console.Error.WriteLine($"C#: references: compiler={compilerReferenceCount}, added={additional.Count}, missing={missing}");
    workspace.AddProject(info);
    if (!workspace.TryApplyChanges(workspace.CurrentSolution.WithProjectFilePath(info.Id, path)))
        throw new InvalidOperationException("Could not set the project file path.");
    return (workspace.CurrentSolution.GetProject(info.Id)!, arguments);
}

static void BuildLookup(string root)
{
    if (Environment.GetEnvironmentVariable("XANYLIZER_DEEPFULL") == "1") return;
    var lookup = PythonStartInfo();
    lookup.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "query_index.py"));
    lookup.ArgumentList.Add("build-lookup");
    lookup.ArgumentList.Add("--path");
    lookup.ArgumentList.Add(Path.Combine(IndexV2.OutputDirectory(root), "index.json"));
    lookup.RedirectStandardOutput = true;
    try
    {
        using var process = Process.Start(lookup)!;
        process.StandardOutput.ReadToEnd();
        process.WaitForExit();
        if (process.ExitCode != 0)
            Console.Error.WriteLine("Lookup unavailable. Run xanylizer query build-lookup after resolving the error.");
    }
    catch (System.ComponentModel.Win32Exception ex)
    {
        Console.Error.WriteLine("Lookup requires Python 3: " + ex.Message);
    }
}

static void UpdateAgents(string root, string language, string projectPath)
{
    // Project guidance is managed by the project. Only write it when explicitly requested.
    if (Environment.GetEnvironmentVariable("XANYLIZER_UPDATE_AGENTS") != "1") return;
    if (Environment.GetEnvironmentVariable("XANYLIZER_DEEPFULL") == "1" ||
        Environment.GetEnvironmentVariable("XANYLIZER_INDEX_PROJECT") != null) return;
    const string begin = "<!-- Xanylizer:begin -->";
    const string end = "<!-- Xanylizer:end -->";
    string project = Path.GetFileName(projectPath);
    string refresh = language switch
    {
        "C#" => $"`dotnet restore \"{project}\"`, then `xanylizer index \"{project}\"`.",
        "C/C++" => $"Use the selected build configuration; regenerate compile_commands.json when build flags change, then `xanylizer index \"{project}\"`.",
        "iOS" => $"Use the selected Xcode build/index data, then `xanylizer index \"{project}\"`.",
        _ => throw new ArgumentOutOfRangeException(nameof(language))
    };
    string limitation = language switch
    {
        "C#" => "Verify dynamic/reflection references and compiler errors against source.",
        "C/C++" => "Verify macros, inactive branches, indirect calls and partial compiler coverage.",
        "iOS" => "Distinguish compiler, LSP and syntax references; verify unresolved targets.",
        _ => ""
    };
    string block = $"""
        {begin}
        ## Xanylizer ({language})
        - Check `xanylizer query status`; discover commands with `xanylizer capabilities`.
        - Convert the original user request into a validated JSON plan for `xanylizer context`; clarify ambiguous scope.
        - Refresh: {refresh}
        - For exact method counts, use `xanylizer query lookup NAME --kind Method` with optional `--extension` or `--detail`.
        - Query bounded search/members/refs/calls/inheritance; verify relevant source. {limitation}
        - Commit source before publishing index. If CLI unavailable, read targeted source; never load the whole index.
        {end}
        """;
    string file = Path.Combine(root, "AGENTS.md");
    string text = File.Exists(file) ? File.ReadAllText(file) : "";
    int first = text.IndexOf(begin, StringComparison.Ordinal);
    int last = text.IndexOf(end, StringComparison.Ordinal);
    string newline = text.Contains("\r\n", StringComparison.Ordinal) ? "\r\n" : "\n";
    string content = block.ReplaceLineEndings(newline);
    if (first >= 0 || last >= 0)
    {
        if (first < 0 || last < first ||
            text.IndexOf(begin, first + begin.Length, StringComparison.Ordinal) >= 0 ||
            text.IndexOf(end, last + end.Length, StringComparison.Ordinal) >= 0)
            throw new InvalidOperationException("AGENTS.md contains invalid Xanylizer markers; existing content preserved.");
        string updated = text[..first] + content + text[(last + end.Length)..];
        if (updated == text) return;
        File.WriteAllText(file, updated);
        Console.WriteLine($"AGENTS.md: {language} Xanylizer instructions updated.");
        return;
    }
    if (text.Contains("xanylizer query status", StringComparison.OrdinalIgnoreCase) ||
        text.Contains("tools/Xanylizer/README.md", StringComparison.OrdinalIgnoreCase))
        return;
    string separator = text.Length == 0 ? "" : text.EndsWith(newline, StringComparison.Ordinal) ? newline : newline + newline;
    File.AppendAllText(file, separator + content + newline);
    Console.WriteLine($"AGENTS.md: {language} Xanylizer instructions added.");
}

static IEnumerable<INamedTypeSymbol> GetTypes(INamespaceOrTypeSymbol container)
{
    foreach (var member in container.GetMembers())
    {
        if (member is INamedTypeSymbol type)
        {
            yield return type;
            foreach (var nested in GetTypes(type)) yield return nested;
        }
        else if (member is INamespaceSymbol ns)
            foreach (var nested in GetTypes(ns)) yield return nested;
    }
}

static bool IsDerived(INamedTypeSymbol type, INamedTypeSymbol parent)
{
    for (var current = type.BaseType; current != null; current = current.BaseType)
        if (SymbolEqualityComparer.Default.Equals(current, parent)) return true;
    return type.AllInterfaces.Any(i => SymbolEqualityComparer.Default.Equals(i, parent));
}

static object GetLocation(Location location, string root)
{
    var span = location.GetLineSpan();
    return new { File = Path.GetRelativePath(root, span.Path), Line = span.StartLinePosition.Line + 1,
        Column = span.StartLinePosition.Character + 1 };
}

static string GetKind(IOperation? operation)
{
    if (operation == null) return "Unknown";
    if (operation.Parent is ICompoundAssignmentOperation compound && compound.Target == operation ||
        operation.Parent is IIncrementOrDecrementOperation increment && increment.Target == operation)
        return "ReadWrite";
    if (operation.Parent is ISimpleAssignmentOperation assignment && assignment.Target == operation)
        return "Write";
    if (operation.Parent is IArgumentOperation argument)
        return argument.Parameter?.RefKind switch { RefKind.Out => "Write", RefKind.Ref => "ReadWrite", _ => "Read" };
    if (operation is IInvocationOperation || operation.Parent is IInvocationOperation invocation && invocation.TargetMethod.Equals((operation as IMethodReferenceOperation)?.Method, SymbolEqualityComparer.Default))
        return "Invocation";
    return "Read";
}

static int ExportIndex(Compilation compilation, string root, string projectPath,
    string[] workspaceDiagnostics, Array compilerErrors, IndexSourceState stateSource,
    string? externalOracleInputs = null, string[]? compilerArguments = null)
{
    var phaseTimer = Stopwatch.StartNew();
    var dicSymbols = new Dictionary<ISymbol, int>(SymbolEqualityComparer.Default);
    var symbols = new List<IndexSymbol>();
    var symbolsRaw = new List<ISymbol>();
    var files = new List<string>();
    var references = new List<int[]>();
    var dicKinds = new Dictionary<string, int>(StringComparer.Ordinal);
    var kinds = new List<string>();
    var dicFiles = new Dictionary<string, int>(StringComparer.OrdinalIgnoreCase);
    int FileId(string path)
    {
        if (dicFiles.TryGetValue(path, out int id)) return id;
        id = files.Count;
        dicFiles.Add(path, id);
        files.Add(Path.GetRelativePath(root, path));
        return id;
    }
    int SymbolId(ISymbol symbol)
    {
        symbol = symbol.OriginalDefinition;
        if (dicSymbols.TryGetValue(symbol, out int id)) return id;
        id = symbols.Count;
        dicSymbols.Add(symbol, id);
        symbolsRaw.Add(symbol);
        symbols.Add(new IndexSymbol(
            symbol.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat),
            symbol.Kind.ToString(),
            symbol.ContainingType?.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat),
            symbol.Locations.Where(l => l.IsInSource).Select(l => {
                var span = l.GetLineSpan();
                return new[] { FileId(span.Path), span.StartLinePosition.Line + 1, span.StartLinePosition.Character + 1 };
            }).ToArray(),
            (symbol as INamedTypeSymbol)?.BaseType?.OriginalDefinition.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat),
            (symbol as INamedTypeSymbol)?.Interfaces.Select(i => i.OriginalDefinition.ToDisplayString(SymbolDisplayFormat.CSharpErrorMessageFormat)).ToArray()
        )
        {
            SourceSpans = symbol.DeclaringSyntaxReferences.Select(reference =>
            {
                var span = reference.SyntaxTree.GetLineSpan(reference.Span);
                return new[] { FileId(span.Path), span.StartLinePosition.Line + 1,
                    span.StartLinePosition.Character + 1, span.EndLinePosition.Line + 1,
                    span.EndLinePosition.Character + 1 };
            }).ToArray()
        });
        return id;
    }
    foreach (var type in GetTypes(compilation.Assembly.GlobalNamespace))
    {
        SymbolId(type);
        foreach (var member in type.GetMembers().Where(m => !m.IsImplicitlyDeclared))
            SymbolId(member);
    }
    double declarationsSeconds = phaseTimer.Elapsed.TotalSeconds;
    var unresolved = new List<IndexUnresolved>();
    var trees = compilation.SyntaxTrees.ToArray();
    int workers = Math.Min(8, Environment.ProcessorCount);
    string? configuredWorkers = Environment.GetEnvironmentVariable("XANYLIZER_WORKERS");
    if (configuredWorkers != null && (!int.TryParse(configuredWorkers, out workers) || workers < 1))
        throw new ArgumentException("XANYLIZER_WORKERS must be a positive integer.");
    workers = Math.Min(workers, Math.Max(1, trees.Length));
    Console.Error.WriteLine($"C#: {trees.Length} syntax trees; {workers} workers");
    double analysisSeconds = 0, mergeSeconds = 0;

    // Bounded rolling window: no worker-sized batch barrier.
    // Shared IDs are still assigned in original syntax-tree order.
    (List<(ISymbol Symbol, ISymbol? Owner, int Line, int Column, string Kind)> References,
        List<(int Line, int Column, string Reason, string[] Candidates)> Unresolved) AnalyzeTree(int index)
    {
        var tree = trees[index];
        var model = compilation.GetSemanticModel(tree);
        var localReferences = new List<(ISymbol Symbol, ISymbol? Owner, int Line, int Column, string Kind)>();
        var localUnresolved = new List<(int Line, int Column, string Reason, string[] Candidates)>();
        foreach (var node in tree.GetRoot().DescendantNodes())
        {
            if (node is not (SimpleNameSyntax or ObjectCreationExpressionSyntax or ImplicitObjectCreationExpressionSyntax or ElementAccessExpressionSyntax or ConstructorInitializerSyntax or AttributeSyntax)) continue;
            var expression = node;
            if (node.Parent is MemberAccessExpressionSyntax access && access.Name == node) expression = access;
            else if (node.Parent is MemberBindingExpressionSyntax binding && binding.Name == node) expression = binding;
            var info = model.GetSymbolInfo(node);
            if (info.Symbol == null && expression is MemberBindingExpressionSyntax)
            {
                info = model.GetSymbolInfo(expression);
                if (info.Symbol == null && expression.Parent is InvocationExpressionSyntax conditionalCall && conditionalCall.Expression == expression)
                    info = model.GetSymbolInfo(conditionalCall);
            }
            var symbol = info.Symbol;
            if (symbol == null)
            {
                if (info.CandidateSymbols.Length > 0)
                {
                    var location = tree.GetLineSpan(node.Span).StartLinePosition;
                    localUnresolved.Add((location.Line + 1, location.Character + 1,
                        info.CandidateReason.ToString(), info.CandidateSymbols.Select(IndexMetadata.GetName)
                            .Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal).ToArray()));
                }
                continue;
            }
            if (!SymbolEqualityComparer.Default.Equals(symbol.ContainingAssembly, compilation.Assembly) &&
                (symbol is not (IMethodSymbol or IPropertySymbol) || symbol.ContainingAssembly == null)) continue;
            if (symbol is IMethodSymbol method && method.ReducedFrom != null) symbol = method.ReducedFrom;
            var operation = model.GetOperation(expression);
            if (operation == null && expression is MemberBindingExpressionSyntax)
            {
                if (expression.Parent is InvocationExpressionSyntax conditionalInvocation && conditionalInvocation.Expression == expression)
                    operation = model.GetOperation(conditionalInvocation);
                else if (expression.Parent is ConditionalAccessExpressionSyntax conditional && conditional.WhenNotNull == expression)
                    operation = (model.GetOperation(conditional) as IConditionalAccessOperation)?.WhenNotNull;
            }
            string kind = GetKind(operation);
            if (operation == null && expression.Parent is InvocationExpressionSyntax invocation && invocation.Expression == expression) kind = "Invocation";
            var owner = model.GetEnclosingSymbol(node.SpanStart);
            var line = tree.GetLineSpan(node.Span).StartLinePosition;
            localReferences.Add((symbol, owner, line.Line + 1, line.Character + 1, kind));
        }
        return (localReferences, localUnresolved);
    }

    void MergeTree(int i, (List<(ISymbol Symbol, ISymbol? Owner, int Line, int Column, string Kind)> References,
        List<(int Line, int Column, string Reason, string[] Candidates)> Unresolved) result)
    {
        int file = FileId(trees[i].FilePath);
        foreach (var item in result.Unresolved)
            unresolved.Add(new IndexUnresolved(file, item.Line, item.Column, item.Reason, item.Candidates));
        foreach (var item in result.References)
        {
            if (!dicKinds.TryGetValue(item.Kind, out int kindId))
            {
                kindId = kinds.Count;
                dicKinds.Add(item.Kind, kindId);
                kinds.Add(item.Kind);
            }
            references.Add(new[] { SymbolId(item.Symbol), file, item.Line, item.Column,
                item.Owner == null ? -1 : SymbolId(item.Owner), kindId });
        }
    }

    if (workers == 1)
    {
        for (int i = 0; i < trees.Length; i++)
        {
            phaseTimer.Restart();
            var result = AnalyzeTree(i);
            analysisSeconds += phaseTimer.Elapsed.TotalSeconds;
            phaseTimer.Restart();
            MergeTree(i, result);
            mergeSeconds += phaseTimer.Elapsed.TotalSeconds;
        }
    }
    else
    {
        int window = (int)Math.Min(trees.Length, 4L * workers);
        using var gate = new SemaphoreSlim(workers);
        using var cancel = new CancellationTokenSource();
        var pending = new Task<(List<(ISymbol Symbol, ISymbol? Owner, int Line, int Column, string Kind)> References,
            List<(int Line, int Column, string Reason, string[] Candidates)> Unresolved)>[window];

        Task<(List<(ISymbol Symbol, ISymbol? Owner, int Line, int Column, string Kind)> References,
            List<(int Line, int Column, string Reason, string[] Candidates)> Unresolved)> Schedule(int index) =>
            Task.Run(async () =>
            {
                await gate.WaitAsync(cancel.Token);
                try { return AnalyzeTree(index); }
                finally { gate.Release(); }
            });

        try
        {
            phaseTimer.Restart();
            for (int i = 0; i < window; i++) pending[i] = Schedule(i);
            for (int i = 0; i < trees.Length; i++)
            {
                int slot = i % window;
                var result = pending[slot].GetAwaiter().GetResult();
                int next = i + window;
                if (next < trees.Length) pending[slot] = Schedule(next);
                analysisSeconds += phaseTimer.Elapsed.TotalSeconds;
                phaseTimer.Restart();
                MergeTree(i, result);
                mergeSeconds += phaseTimer.Elapsed.TotalSeconds;
                phaseTimer.Restart();
            }
        }
        finally
        {
            // Drain scheduled work before disposing the shared Roslyn workspace on failure.
            cancel.Cancel();
            try { Task.WhenAll(pending.Where(t => t != null)).GetAwaiter().GetResult(); }
            catch { /* The original exception is propagated by the ordered consumer. */ }
        }
    }
    phaseTimer.Restart();
    var dicImplements = IndexMetadata.GetImplementations(GetTypes(compilation.Assembly.GlobalNamespace));
    for (int i = 0; i < symbolsRaw.Count; i++)
    {
        var symbol = symbolsRaw[i];
        var containing = symbol.ContainingSymbol;
        int owner = containing != null && containing is not (INamespaceSymbol or INamedTypeSymbol or IAssemblySymbol or IModuleSymbol)
            && SymbolEqualityComparer.Default.Equals(containing.ContainingAssembly, compilation.Assembly)
            ? SymbolId(containing) : -1;
        symbols[i] = symbols[i] with
        {
            ValueType = IndexMetadata.GetValueType(symbol),
            Flags = IndexMetadata.GetFlags(symbol),
            ContainingMember = owner,
            Overrides = IndexMetadata.GetOverride(symbol),
            Implements = dicImplements.TryGetValue(symbol, out var implementations)
                ? implementations.Order(StringComparer.Ordinal).ToArray() : [],
            TypeKind = (symbol as INamedTypeSymbol)?.TypeKind.ToString()
        };
    }
    var typeBases = IndexMetadata.GetTypeBases(symbolsRaw);
    double metadataSeconds = phaseTimer.Elapsed.TotalSeconds;
    phaseTimer.Restart();
    string fingerprint = IndexV2.FingerprintCompilation(root, compilation);
    double fingerprintSeconds = phaseTimer.Elapsed.TotalSeconds;
    phaseTimer.Restart();
    IndexCSharpOptions? csharpOptions = IndexV2.GetCSharpOptions(root, compilation);
    int exportResult = IndexV2.Write(root, Path.GetFileName(projectPath), fingerprint, symbols, files, kinds, references,
        workspaceDiagnostics, compilerErrors, unresolved, stateSource, typeBases: typeBases, csharpOptions: csharpOptions);
    if (exportResult == 0 && externalOracleInputs != null)
    {
        ExternalMemberOracle.Write(compilation, root, projectPath, stateSource, fingerprint, symbolsRaw, files, kinds,
            references, externalOracleInputs, compilerArguments!);
    }
    double exportSeconds = phaseTimer.Elapsed.TotalSeconds;
    Console.Error.WriteLine(FormattableString.Invariant($"C# profile seconds: declarations={declarationsSeconds:F3}, analysis={analysisSeconds:F3}, merge={mergeSeconds:F3}, metadata={metadataSeconds:F3}, fingerprint={fingerprintSeconds:F3}, export={exportSeconds:F3}"));
    return exportResult;
}

static bool IsCppProject(string path) =>
    Path.GetFileName(path).Equals("platformio.ini", StringComparison.OrdinalIgnoreCase) ||
    Path.GetFileName(path).Equals("compile_commands.json", StringComparison.OrdinalIgnoreCase);

static async Task<int> IndexCpp(string path)
{
    string root = Path.GetDirectoryName(path)!;
    string database = Path.Combine(root, "compile_commands.json");
    if (Path.GetFileName(path).Equals("platformio.ini", StringComparison.OrdinalIgnoreCase))
    {
        var build = new ProcessStartInfo("pio") { WorkingDirectory = root, UseShellExecute = false };
        foreach (string arg in new[] { "run", "-t", "compiledb" }) build.ArgumentList.Add(arg);
        string? environment = Environment.GetEnvironmentVariable("XANYLIZER_PIO_ENV");
        if (!string.IsNullOrWhiteSpace(environment))
        {
            build.ArgumentList.Add("-e");
            build.ArgumentList.Add(environment);
        }
        using var generator = Process.Start(build)!;
        await generator.WaitForExitAsync();
        if (generator.ExitCode != 0) return generator.ExitCode;
    }
    var state = IndexV2.GetStateSource(root);
    var start = PythonStartInfo();
    start.RedirectStandardOutput = true;
    start.StandardOutputEncoding = System.Text.Encoding.UTF8;
    start.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "analyze_cpp.py"));
    start.ArgumentList.Add(database);
    using var process = Process.Start(start)!;
    string json = await process.StandardOutput.ReadToEndAsync();
    await process.WaitForExitAsync();
    if (process.ExitCode != 0) return process.ExitCode;
    var data = JsonSerializer.Deserialize<IosIndexData>(json)!;
    int result = IndexV2.Write(root, Path.GetFileName(path), data.Fingerprint, data.Symbols,
        data.Files, ["Unknown", "Read", "Write", "ReadWrite", "Invocation"], data.References,
        data.Diagnostics, Array.Empty<object>(), data.Unresolved, state,
        "LibClang", data.AnalysisLevel ?? "CompilerIndex", "Compiler-resolved C/C++ declarations and references from the selected compilation database. Unsupported compiler options, missing headers, inactive preprocessor branches and indirect calls limit coverage.");
    if (result == 0)
    {
        BuildLookup(root);
        UpdateAgents(root, "C/C++", path);
    }
    return result;
}

static async Task<int> IndexIos(string path)
{
    string root = Path.GetDirectoryName(path)!;
    var state = IndexV2.GetStateSource(root);
    ProcessStartInfo start = PythonStartInfo();
    start.UseShellExecute = false;
    start.RedirectStandardOutput = true;
    start.StandardOutputEncoding = System.Text.Encoding.UTF8;
    start.ArgumentList.Add(Path.Combine(AppContext.BaseDirectory, "analyze_ios.py"));
    start.ArgumentList.Add(root);
    using Process process = Process.Start(start)!;
    string json = await process.StandardOutput.ReadToEndAsync();
    await process.WaitForExitAsync();
    if (process.ExitCode != 0) return process.ExitCode;
    var data = JsonSerializer.Deserialize<IosIndexData>(json)!;
    int result = IndexV2.Write(root, Path.GetFileName(path), data.Fingerprint, data.Symbols,
        data.Files, ["Unknown", "Read", "Write", "ReadWrite", "Invocation", "SyntaxReference", "SyntaxInvocation", "LspDefinition"], data.References,
        data.Diagnostics, Array.Empty<object>(), data.Unresolved, state,
        data.Engine ?? "Tree-sitter", data.AnalysisLevel ?? "Syntax", "CompilerIndex edges are compiler occurrences from the selected build; Syntax edges are inferred; LspDefinition edges are language-server definition matches. Coverage depends on indexed targets and declarations.");
    if (result == 0)
    {
        BuildLookup(root);
        UpdateAgents(root, "iOS", path);
    }
    return result;
}

internal sealed record IosIndexData(string Fingerprint, List<IndexSymbol> Symbols,
    List<string> Files, string[] Diagnostics, List<IndexUnresolved> Unresolved, List<int[]> References, string? Engine = null, string? AnalysisLevel = null);
