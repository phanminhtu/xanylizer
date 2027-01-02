"""Strict full ordinary String.Trim group, retaining char[] as a competitor.

Only fixed parameterless/char identity overloads may emit. The vector row
remains a real method identity but never a usable invocation; whether params
expansion applies does not affect the fixed identity candidate's priority.
"""
ARRAY = ('System.Char[]',)
CHAR = ('System.Char',)


def trim_row_shape(row):
    if not isinstance(row,dict):
        return False
    args = row.get('ParameterTypes')
    if not isinstance(args,list):
        return False
    args = tuple(args)
    return (row.get('TrimGroup') is True and type(row.get('TrimGroupSize')) is int and row['TrimGroupSize'] in (2,3) and row.get('Kind')=='Method' and
            row.get('MetadataOwner')=='System.String' and row.get('MetadataName')=='Trim' and
            row.get('Attribution')=='exact' and row.get('IsStatic') is False and
            type(row.get('MetadataToken')) is int and 0x06000001<=row['MetadataToken']<=0x06ffffff and
            row.get('ReturnType')=='System.String' and args in ((),CHAR,ARRAY) and
            row.get('RequiredParameters') is (args!=ARRAY) and
            row.get('DocumentationId')=='M:System.String.Trim'+('('+','.join(args)+')' if args else '') and
            not any(k in row for k in ('Constructor','Indexer','GenericOwnerArity','ReturnTypeIdentity',
                'GenericArity','LinqExtension','NestedMethod','SelfTypeToken','NominalParameters')))


def complete_trim_group(rows):
    if not rows or not all(trim_row_shape(row) for row in rows):
        return False
    signatures={tuple(row['ParameterTypes']) for row in rows}
    return (len(rows)==len(signatures)==len({row['MetadataToken'] for row in rows}) and signatures in ({(),ARRAY},{(),CHAR,ARRAY}) and
            all(row['TrimGroupSize']==len(rows) and all(row.get(k)==rows[0].get(k) for k in ('DefiningReference','AssemblyIdentity','ModuleMvid'))
                for row in rows))


def trim_competitor(row):
    return row.get('TrimGroup') is True and row.get('ParameterTypes')==list(ARRAY)


def bind_trim(rows, args, static=False):
    if static or tuple(args) not in ((),CHAR) or not complete_trim_group(rows):
        return None
    matches=[row for row in rows if tuple(row['ParameterTypes'])==tuple(args)]
    return matches[0] if len(matches)==1 else None
