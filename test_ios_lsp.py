import unittest
import tempfile
from pathlib import Path
from ios_lsp import definition_target, uri_key


class LspTests(unittest.TestCase):
    def test_unique_definition(self):
        with tempfile.TemporaryDirectory() as folder:
            uri = (Path(folder) / 'A swift.swift').as_uri()
            loc = dict(uri=uri, range=dict(start=dict(line=4, character=8)))
            key = (uri_key(uri), 5, 9)
            self.assertEqual(definition_target(loc, {key: {42}}), 42)
            self.assertIsNone(definition_target(loc, {key: {42, 43}}))
            self.assertIsNone(definition_target([loc, dict(uri=uri, range=dict(start=dict(line=8, character=0)))], {key: {42}}))

    def test_location_link(self):
        uri = Path('Example.swift').resolve().as_uri()
        link = dict(targetUri=uri, targetSelectionRange=dict(start=dict(line=0, character=0)))
        self.assertEqual(definition_target([link], {(uri_key(uri), 1, 1): {0}}), 0)


if __name__ == '__main__':
    unittest.main()
