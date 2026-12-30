# Isolated binding cases

Each `.cs.fixture` file is a separate, minimal C# project. The runner creates a temporary
Git checkout and indexes only that file. It does not index the repository.

Run one case from the repository root.

```powershell
python tools/test-binding-cases.py overload
python tools/test-binding-cases.py external_chain
```

Run every case independently with `python tools/test-binding-cases.py --all`.
The case name is the filename without `.cs.fixture`. The suffix keeps the
fixtures out of the Xanylizer build. A matching JSON file
supplies reference metadata for cases that use external types. The optional
`--roslyn-dll PATH` compares only the selected temporary project with a built
Xanylizer DLL and requires the .NET 9 SDK. The GitHub **Binding cases** workflow
compares changed fixtures with Roslyn on push and uses the overload fixture
when no fixture changed. Manual runs accept a case name and an optional
Roslyn comparison.

Mark a declaration with `// target:name` and its use with `// call:name`,
`// read:name`, `// write:name` or `// readwrite:name`. Use `// skip` for a
line that must not produce a source reference. Put one expected use per line.
Use comma-separated targets for multiple calls on one line, such as
`// call:pick,count`. Invocation checks ignore unrelated property accesses on
that same line.

The full project comparison remains available through the **Verify** workflow
with `full_index` enabled on a manual run.

## Group coverage

Each row names a small representative fixture and its current scope. These
groups cover the listed scenarios. Additional variants may need their own
fixtures when their binding rules differ.

| Group | Fixture | Scope |
| --- | --- | --- |
| Call arguments | `call_argument` | Use a unique source method’s scalar return type |
| Type aliases | `alias` | Resolve a receiver through a using alias |
| Constrained generic properties | `constrained_property` | Bind direct type arguments with a base type or public default constructor |
| Generic extension methods | `extension_generic` | Infer or supply type arguments on a concrete receiver |
| Extension parameter arrays | `extension_params` | Bind empty, expanded, array and named arguments |
| Extension reference arguments | `extension_ref` | Match ref, out and in arguments by mode and type |
| Named extension arguments | `extension_named` | Match named and reordered arguments across overloads |
| Extension flags | `extension_flags` | Combine verified external enum constants with bitwise OR |
| Extension enums | `extension_enum` | Resolve enum constants and distinguish string from string sequences |
| Extension receivers in switch | `extension_switch` | Bind scalar fields, parameters and block locals without crossing possible switch shadows |
| Extension array receivers | `extension_array_receivers` | Resolve external element types before reading properties or indexers |
| Extension string results | `extension_string_results` | Infer string results from verified Substring and Replace signatures |
| Property extension receivers | `extension_property_receivers` | Resolve getter, setter value and expression-bodied scalar properties |
| Expression extension receivers | `extension_expression_receivers` | Resolve parenthesized and cast scalar expressions and strings |
| Numeric and scalar literal receivers | `extension_numeric_literals` | Resolve supported literals, parenthesized literals and inferred scalar locals |
| Inferred iteration receivers | `extension_inferred_iteration` | Resolve scalar elements of known arrays and lists in `foreach (var ...)` |
| Generic array receivers | `extension_generic_array` | Bind explicitly declared arrays to unconstrained `this T[]` with zero arguments or a void block lambda; exclude List and unknown overloads |
| Generic array Action receivers | `extension_generic_array_action` | Recognize framework Action<T> and collection overloads from reference metadata with an external array element |
| Generic array Action overloads | `extension_array_action_overloads` | Match array overloads above generic collection, dictionary key/value and non-generic enumerable overloads when delegate context is proved |
| Generic array lambda receivers | `extension_array_action_lambda` | Infer a scalar parameter or known external indexer receiver only after the enclosing array extension binds |
| Captured array lambda index keys | `extension_array_captured_index` | Use verified scalar captures, instance members and getters with exact external indexer parameter metadata before selecting the outer array extension |
| External array results | `extension_external_array_result` | Bind array extensions on external instance method results with a known exact overload and common array return type |
| External array result locals | `extension_external_array_local` | Infer var from a verified external method array result without confusing List encoding |
| Source indexer access | `source_indexer` | Select exact single-argument source indexer overloads on typed locals or static source members; distinguish read/write/readwrite |
| External scalar indexer argument | `source_indexer_external_argument` | Bind an indexer with a scalar argument from a verified external property getter |
| Source indexer results | `source_indexer_result` | Resolve source member/method and scalar extension receivers from the exact selected indexer result |
| Setter value indexer arguments | `source_indexer_setter_value` | Infer property setter/init value type when selecting an indexer |
| Constructor initializer indexers | `source_indexer_constructor` | Resolve a source indexer and exact same-type constructor delegation |
| Generic scalar receivers | `extension_generic_receiver` | Bind unconstrained `this T` on concrete scalar, identity explicit type arguments and competing non-generic overloads |
| Nullable member receivers | `extension_nullable_members` | Resolve `Value`, `HasValue` and parameterless `GetValueOrDefault` on explicitly typed scalar nullable values |
| Inferred LINQ selector receivers | `extension_inferred_lambda` | Resolve single implicit selector parameter from known scalar arrays/lists, when no source Select/GroupBy could compete |
| Explicit lambda parameter receivers | `extension_typed_lambda` | Use explicitly typed scalar lambda parameters, not speculative delegate inference |
| Scalar element extension receivers | `extension_scalar_elements` | Resolve params, array/List elements, and typed loop variables |
| External value-type extension overloads | `extension_external_value_overload` | Reject unrelated verified structs and normalize scalar aliases |
| Extension arguments | `extension_arguments` | Select overloads using receiver, scalar arguments and optional parameters |
| Extension overloads | `extension_overload` | Select scalar receivers and omit optional arguments |
| Extension methods | `extension` | Choose between string and object receivers |
| External member chains | `external_chain` | Resolve an external property, indexer and method chain |
| External parameter arrays | `external_params` | Exclude incompatible overloads before binding expanded arguments |
| Generic methods | `generic` | Infer or supply a type argument |
| External generic classes | `generic_collection` | Infer the direct type argument of an exact class match |
| Inheritance | `inheritance` | Find an inherited method |
| Internal static members | `internal_static_access` | Read and write assembly-accessible static fields and properties, including restricted accessors |
| Inherited protected fields | `protected_instance_fields` | Resolve reads, writes and source member chains through unqualified, this/base and typed derived receivers above an external base |
| Protected instance accessors | `protected_instance_accessors` | Respect narrower getter/setter visibility and same-compilation protected internal/private protected |
| Same-name field/type | `same_name_field_type` | Distinguish value and type qualifiers, including static/instance methods and fields, explicit qualification and local shadowing |
| Same-name property/type | `same_name_property_type` | Bind instance chains and verified object extensions, static property writes and static context |
| Property initializers | `property_initializer_chain` | Read source static properties and their instance member chains in auto-property initializers |
| Field initializers | `field_initializer_chain` | Bind static member chains to individual field declarators, including multi-field declarations and unqualified static reads |
| Assigned member receivers | `assigned_member_receiver` | Bind property/member receiver after assignment; preserve typed parameter shadows |
| Assigned inherited receivers | `assigned_inherited_receiver` | Bind protected inherited receiver after assignment, including direct calls and chained members |
| Generic protected access | `generic_protected_access` | Read/write inherited field and resolve a generic member chain |
| Protected scalar arguments | `protected_scalar_arguments` | Use verified inherited getter and generic substitution in overload resolution |
| Protected scalar extensions | `protected_scalar_extensions` | Infer scalar receiver through unqualified, this, base and typed derived access |
| Member access | `member_access` | Distinguish reads, writes and updates |
| Static member chains | `static_member_chain` | Resolve source members through assembly-visible static fields or properties |
| Static call result access | `static_result_access` | Bind members on the result of a unique accessible source static method |
| Source member chains | `member_chain` | Resolve a method through a source property |
| Resource lookups | `resource_lookup` | Prefer an applicable source method over an external base method |
| Inherited switch calls | `switch_form` | Resolve source overloads above a verified external base |
| Named and optional arguments | `named_optional` | Bind omitted and reordered arguments |
| Overloads | `overload` | Select between scalar signatures |
| Parameter arrays | `params` | Bind empty and expanded arguments |
| Reference arguments | `ref_out` | Bind explicit ref and out arguments |
| Switch reference arguments | `switch_ref` | Bind arguments in switch blocks while excluding possible shadows |
| Local scope | `scope` | Exclude an unrelated receiver |

For a new binding issue, classify the observed cases first. Reproduce one
representative per group here, then verify the rule against the other known
members of that group. Record unclassified or unsupported cases separately.
A passing fixture alone does not establish full-project equivalence.
