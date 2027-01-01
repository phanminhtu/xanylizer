import copy
import json
from pathlib import Path
import runpy
import tempfile
import unittest

class InterfaceSetterZeroExtensionTests(unittest.TestCase):
    def setUp(self):
        root=Path(__file__).resolve().parent
        case=root/'tests/binding/interface_setter_zero_extension.cs.fixture'
        self.source=case.read_text()
        self.meta=json.loads(case.with_name('interface_setter_zero_extension.json').read_text())
        self.run_case=runpy.run_path(str(root/'tools/test-binding-cases.py'))['run_case']

    def check(self,source,meta):
        with tempfile.TemporaryDirectory() as folder:
            case=Path(folder)/'guard.cs.fixture'
            case.write_text(source)
            case.with_name('guard.json').write_text(json.dumps(meta))
            return self.run_case(case)

    def test_ordinary_zero_interface_receiver(self):
        self.assertEqual(self.check(self.source,self.meta),1)

    def test_opaque_receiver_instance_or_cli_extension(self):
        source=self.source.replace('DataSource = list.AsData(); // call:zero','list.AsData(); // skip')
        for mutation in ('interface','method','inventory'):
            meta=copy.deepcopy(self.meta)
            if mutation=='interface': meta.pop('System.Collections.IList')
            if mutation=='method': meta['System.Collections.IList'][2].append('AsData')
            if mutation=='inventory': meta['System.Object']=meta['System.Object'][:22]
            self.check(source,meta)
        self.check(source.replace('list.AsData()','list.AsData(value)'),self.meta)
