"""Opt-in genuine Roslyn identity sidecar integration; Python needs no .NET by default."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


@unittest.skipUnless(os.environ.get('XANYLIZER_TEST_DLL'), 'Requires built Xanylizer DLL and .NET SDK')
class ExternalMemberIdentityOracleTests(unittest.TestCase):
    def test_overloads_reduced_extension_source_exclusion_and_default_index(self):
        with tempfile.TemporaryDirectory(prefix='xany-external-identity-') as directory:
            root = Path(directory).resolve()
            project = root / 'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup></Project>')
            (root / 'global.json').write_bytes((ROOT / 'global.json').read_bytes())
            (root / '.gitignore').write_text('bin/\nobj/\nanalysis-out/\n')
            (root / 'Case.cs').write_text('''using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
class Sample {
    string Substring(int x) => "source";
    string Run(string input, Stream stream, IEnumerable<int> values) {
        int length = input.Length;
        string a = input.Substring(1);
        string b = input.Substring(1, 2);
        string c = Substring(1);
        var r = values.Where<int>(v => v > 0);
        var s = Enumerable.Where<int>(values, v => v > 1);
        long pos = stream.Position;
        stream.Position = pos;
        return a + b + c;
    }
}''')
            dll = str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve())
            env = dict(os.environ, XANYLIZER_CSHARP_CACHE='0')
            def run(*args):
                r = subprocess.run(args,cwd=root,env=env,capture_output=True,text=True)
                self.assertEqual(r.returncode,0,r.stdout+'\n'+r.stderr)
            run('git','init','-q')
            run('git','add','.')
            run('git','-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture')
            run('dotnet','restore',str(project),'--nologo')
            run('dotnet',dll,'index',str(project))
            output = root/'analysis-out'
            sidecar = output/'external-member-oracle.json'
            self.assertFalse(sidecar.exists())
            before = (output/'index.json').read_bytes()
            before_shards = {p.name:p.read_bytes() for p in (output/'types').glob('*.json')}
            run('dotnet',dll,'index',str(project),'--external-oracle')
            self.assertEqual((output/'index.json').read_bytes(),before)
            self.assertEqual({p.name:p.read_bytes() for p in (output/'types').glob('*.json')},before_shards)
            oracle = json.loads(sidecar.read_text(encoding='utf-8'))
            self.assertEqual(oracle['RoslynManifestSha256'],hashlib.sha256(before).hexdigest())
            self.assertTrue(oracle['ReferenceInputs'])
            targets = oracle['Targets']
            names = [(t['MetadataOwner'],t['MetadataName']) for t in targets]
            self.assertNotIn(('Sample','Substring'),names)
            substring = [t for t in targets if t['MetadataOwner']=='System.String' and t['MetadataName']=='Substring']
            self.assertEqual(len(substring),2)
            self.assertEqual(len({t['MetadataToken'] for t in substring}),2)
            self.assertEqual(len({t['DocumentationId'] for t in substring}),2)
            where = [i for i,t in enumerate(targets) if t['MetadataOwner']=='System.Linq.Enumerable' and t['MetadataName']=='Where']
            self.assertEqual(len(where),1)
            self.assertEqual(sum(p['TargetId']==where[0] and p['Operation']=='Invocation' for p in oracle['Positions']),2)
            prop = [i for i,t in enumerate(targets) if t['MetadataOwner']=='System.IO.Stream' and t['MetadataName']=='Position']
            self.assertEqual(len(prop),1)
            self.assertEqual({p['Operation'] for p in oracle['Positions'] if p['TargetId']==prop[0]},{'Read','Write'})
            length = [i for i,t in enumerate(targets) if t['MetadataOwner']=='System.String' and t['MetadataName']=='Length']
            self.assertEqual(len(length),1)
            self.assertEqual({p['Operation'] for p in oracle['Positions'] if p['TargetId']==length[0]},{'Read'})
            self.assertTrue(targets[where[0]]['IsExtension'])
            self.assertEqual(targets[where[0]]['GenericArity'],1)
            for t in substring + [targets[where[0]],targets[prop[0]],targets[length[0]]]:
                self.assertIn(t['Attribution'],('exact_definition_reference','exact_definition_reference_with_forwarders'))
                self.assertTrue(t['DocumentationId'])
                self.assertEqual(t['ModuleMvid'],t['DefiningReference']['ModuleMvid'])
                self.assertRegex(t['DefiningReference']['Sha256'],r'^[0-9a-f]{64}$')
                self.assertEqual(t['MetadataToken'] >> 24,0x06 if t['Kind']=='Method' else 0x17)

    def test_identical_display_symbols_from_two_aliased_assemblies(self):
        with tempfile.TemporaryDirectory(prefix='xany-external-alias-') as directory:
            base = Path(directory).resolve()
            dll = str(Path(os.environ['XANYLIZER_TEST_DLL']).resolve())
            env = dict(os.environ, XANYLIZER_CSHARP_CACHE='0')
            def run(root,*args):
                result = subprocess.run(args,cwd=root,env=env,capture_output=True,text=True)
                self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
            (base/'global.json').write_bytes((ROOT/'global.json').read_bytes())
            for label in ('A','B'):
                root = base/label
                root.mkdir()
                (root/f'{label}.csproj').write_text(f'<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework><AssemblyName>Collision{label}</AssemblyName></PropertyGroup></Project>')
                (root/'Api.cs').write_text('namespace Collision { public class Widget { public int Value() => 1; } }')
                run(root,'dotnet','build','-c','Release','--nologo')
            root = base/'Consumer'
            root.mkdir()
            project = root/'Fixture.csproj'
            project.write_text('<Project Sdk="Microsoft.NET.Sdk"><PropertyGroup><TargetFramework>net9.0</TargetFramework></PropertyGroup><ItemGroup>'
                '<Reference Include="CollisionA"><HintPath>../A/bin/Release/net9.0/CollisionA.dll</HintPath><Aliases>first</Aliases></Reference>'
                '<Reference Include="CollisionB"><HintPath>../B/bin/Release/net9.0/CollisionB.dll</HintPath><Aliases>second</Aliases></Reference>'
                '</ItemGroup></Project>')
            (root/'.gitignore').write_text('bin/\nobj/\nanalysis-out/\n')
            (root/'Case.cs').write_text('extern alias first;\nextern alias second;\n'
                'class Reader { int Run(first::Collision.Widget a, second::Collision.Widget b) { return a.Value() + b.Value(); } }')
            run(root,'git','init','-q')
            run(root,'git','add','.')
            run(root,'git','-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture')
            run(root,'dotnet','restore',str(project),'--nologo')
            run(root,'dotnet',dll,'index',str(project),'--external-oracle')
            oracle = json.loads((root/'analysis-out'/'external-member-oracle.json').read_text(encoding='utf-8'))
            targets = [(i,t) for i,t in enumerate(oracle['Targets']) if t['MetadataOwner']=='Collision.Widget' and t['MetadataName']=='Value']
            self.assertEqual(len(targets),2)
            self.assertEqual(len({t['DocumentationId'] for _,t in targets}),1)
            self.assertEqual(len({t['DisplaySignature'] for _,t in targets}),1)
            self.assertEqual(len({t['AssemblyIdentity'] for _,t in targets}),2)
            self.assertEqual(len({t['ModuleMvid'] for _,t in targets}),2)
            self.assertEqual(len({t['DefiningReference']['Sha256'] for _,t in targets}),2)
            self.assertEqual({tuple(t['DefiningReference']['Aliases']) for _,t in targets},{('first',),('second',)})
            self.assertTrue(all(t['Attribution']=='exact_definition_reference' for _,t in targets))
            self.assertEqual({p['TargetId'] for p in oracle['Positions'] if p['TargetId'] in {i for i,_ in targets}}, {i for i,_ in targets})


if __name__ == '__main__':
    unittest.main()
