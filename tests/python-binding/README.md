# Python-only conservative regressions (known coverage gaps)

Unlike `tests/binding`, this directory contains intentionally unbound valid C#
cases. The Python-only tests assert abstention, not compiler equivalence.
`SyntaxIndexTests.test_array_callbacks_python_only_conservative_cases` runs them.
The complete parity fixtures retain all covered positives.

Known misses retained from the failed compiler parity run on ae93e94:

- `extension_array_multi_callback`: the overloaded callback with both
  `DataRow` and `object` applicable, the shadowing delegate callback, and
  the named-argument callback. Roslyn binds these three outer `Visit<T>`
  calls and the nested `Ambiguous(Type,DataRow)` call. Python abstains pending
  contextual overload and named argument proof. The two positive inner
  `Convert` overload calls are covered in the complete parity fixture now.
- `extension_external_array_getter_chain`: a named external `Select`
  argument followed by an array callback. Python currently abstains rather
  than remapping an unsupported external named parameter.

- `extension_inline_array_keys`: heterogeneous implicit array and a string
  array callback whose captured indexer accepts object. Roslyn can resolve
  the generic Visit overload; Python intentionally abstains without a
  homogeneous inferred element or proof excluding the object callback.

These regressions do not alter the project-wide comparison denominator or
permit missing references in the complete parity fixture suite.
