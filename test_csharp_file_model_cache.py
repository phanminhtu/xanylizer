import importlib.util
import json
from pathlib import Path
import sqlite3
from contextlib import closing
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from csharp_file_model_cache import PersistentFileModels
from csharp_syntax import analyze
from csharp_syntax_index import build_index
from query_index import Index


@unittest.skipUnless(importlib.util.find_spec('tree_sitter') and
                     importlib.util.find_spec('tree_sitter_c_sharp'), 'Requires Tree-sitter C#')
class PersistentFileModelTests(unittest.TestCase):
    def test_metadata_cache_cold_warm_exact_published_shards(self):
        from test_csharp_assembly_types import managed_fixture
        from csharp_assembly_types import assembly_types
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            (root / 'A.cs').write_text('class A { void M(B item) { item.Touch(); } } class B { public void Touch() {} }',encoding='utf-8')
            (root / 'Example.dll').write_bytes(managed_fixture())
            (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n',encoding='utf-8')
            def git(*args):
                subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
            git('init','-q');git('add','.');git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture')
            evidence = root/'msbuild.json'
            evidence.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':''},
                                            'Items':{'Compile':[{'Identity':'A.cs'}],'ReferencePath':[{'Identity':'Example.dll'}]}}),encoding='utf-8')
            cache = root/'analysis-out/models.sqlite'
            fresh = Index(build_index(project,evidence))
            fresh_usage = fresh.findusage("B.Touch")
            cold = Index(build_index(project,evidence,replace=True,model_cache=cache))
            self.assertEqual(cold.data['PythonAssemblyMetadataCache']['misses'],1)
            with patch('csharp_assembly_types.assembly_types', wraps=assembly_types) as decode:
                warm = Index(build_index(project,evidence,replace=True,model_cache=cache))
                self.assertEqual(decode.call_count,0)
            self.assertEqual(warm.data['PythonAssemblyMetadataCache']['hits'],1)
            self.assertEqual(warm.data['Types'],fresh.data['Types'])
            self.assertEqual(warm.data['Types'],cold.data['Types'])
            warm_usage = warm.findusage('B.Touch')
            for key in ('status', 'total', 'items'):
                self.assertEqual(warm_usage[key], fresh_usage[key])
            self.assertNotIn('PythonAssemblyMetadataCache',fresh.data)

    def test_changed_only_file_models_and_exact_rebinding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            project = root / 'A.csproj'
            project.write_text('<Project />', encoding='utf-8')
            a = root / 'A.cs'
            a.write_text('class A { void M(B item) { item.Touch(); } }', encoding='utf-8')
            (root / 'B.cs').write_text('class B { public void Touch() {}\n#if ACTIVE\npublic int Value;\n#endif\n}', encoding='utf-8')
            (root / '.gitignore').write_text('analysis-out/\nmsbuild.json\n', encoding='utf-8')
            def git(*args):
                subprocess.run(['git','-C',str(root),*args],check=True,capture_output=True)
            def commit():
                git('add','.');git('-c','user.name=Test','-c','user.email=test@example.invalid','commit','-qm','fixture')
            git('init','-q');commit()
            evidence = root / 'msbuild.json'
            def export(defines='ACTIVE'):
                evidence.write_text(json.dumps({'Properties':{'MSBuildProjectFullPath':str(project),'DefineConstants':defines},
                                                'Items':{'Compile':[{'Identity':'A.cs'},{'Identity':'B.cs'}]}}),encoding='utf-8')
            export()
            cache = root / 'analysis-out/file-models.sqlite'
            cold = Index(build_index(project,evidence,model_cache=cache))
            self.assertEqual(cold.data['PythonFileModelCache']['hits'],0)
            self.assertEqual(cold.data['PythonFileModelCache']['misses'],2)
            expected = cold.data['Types']
            with patch('csharp_type_catalog.analyze', wraps=analyze) as catalog_analyze:
                warm = Index(build_index(project,evidence,replace=True,model_cache=cache))
                self.assertEqual(catalog_analyze.call_count,0)
            self.assertEqual(warm.data['PythonFileModelCache']['hits'],2)
            self.assertEqual(warm.data['Types'],expected)
            self.assertEqual(warm.findusage('B.Touch')['total'],1)

            a.write_text('class A { void M(B item) { item.Touch(); item.Touch(); } }',encoding='utf-8')
            commit()
            with patch('csharp_type_catalog.analyze', wraps=analyze) as catalog_analyze:
                changed = Index(build_index(project,evidence,replace=True,model_cache=cache))
                self.assertEqual(catalog_analyze.call_count,1)
            self.assertEqual(changed.data['PythonFileModelCache']['hits'],1)
            self.assertEqual(changed.data['PythonFileModelCache']['misses'],1)
            self.assertEqual(changed.findusage('B.Touch')['total'],2)
            fresh = Index(build_index(project,evidence,replace=True))
            self.assertEqual(fresh.data['Types'],changed.data['Types'])
            self.assertNotIn('PythonFileModelCache',fresh.data)

            export('')
            configured = Index(build_index(project,evidence,replace=True,model_cache=cache))
            self.assertEqual(configured.data['PythonFileModelCache']['hits'],1)
            self.assertEqual(configured.data['PythonFileModelCache']['misses'],1)
            self.assertEqual(configured.findusage('B.Value')['status'],'not_found')
            with closing(sqlite3.connect(cache)) as con, con:
                con.execute("UPDATE models SET syntax='{}' WHERE file='A.cs'")
            repaired = Index(build_index(project,evidence,replace=True,model_cache=cache))
            self.assertEqual(repaired.data['PythonFileModelCache']['hits'],1)
            self.assertEqual(repaired.data['PythonFileModelCache']['misses'],1)
            self.assertEqual(repaired.data['Types'],configured.data['Types'])
            command = [sys.executable,str(Path(__file__).with_name('xanylizer.py')),'syntax-index',
                       str(project),'--evaluated',str(evidence),'--replace','--model-cache',str(cache)]
            subprocess.check_output(command)
            self.assertEqual(Index(root/'analysis-out/python-syntax/index.json').data['PythonFileModelCache']['hits'],2)

    def test_model_cache_owns_project_and_rejects_unknown_file(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root/'A.csproj',root/'B.csproj'
            first.touch();second.touch()
            cache = root/'models.sqlite'
            with PersistentFileModels(cache,first):
                pass
            with self.assertRaisesRegex(ValueError,'different project'):
                with PersistentFileModels(cache,second):
                    pass
            unrelated = root/'unknown.sqlite'
            with closing(sqlite3.connect(unrelated)) as con, con:
                con.execute('CREATE TABLE something (value TEXT)')
            with self.assertRaisesRegex(ValueError,'recognized'):
                with PersistentFileModels(unrelated,first):
                    pass
            with closing(sqlite3.connect(unrelated)) as con, con:
                self.assertEqual(con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone()[0],'something')


if __name__=='__main__':
    unittest.main()
