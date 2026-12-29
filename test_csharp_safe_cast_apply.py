import codecs
import unittest

from csharp_safe_cast_apply import plan_changes
from csharp_designer_move import digest


class SafeCastApplyTests(unittest.TestCase):
    def test_plan_preserves_bytes_and_uses_utf16_compiler_offsets(self):
        raw = codecs.BOM_UTF8 + '😀\r\nGetObjectValue(value) + GetObjectValue(@x)'.encode()
        class Document:
            file = 'A.cs'

        doc = Document()
        doc.raw = raw
        first, second = raw.index(b'GetObjectValue'), raw.rindex(b'GetObjectValue')
        edits = [{'start_byte': first, 'end_byte': first + len(b'GetObjectValue(value)'), 'text': '(value)'},
                 {'start_byte': second, 'end_byte': len(raw), 'text': '(@x)'}]
        after, plan = plan_changes(doc, edits, 'fingerprint')
        self.assertEqual(after, codecs.BOM_UTF8 + '😀\r\n(value) + (@x)'.encode())
        self.assertEqual(plan['Before'], digest(raw))
        self.assertEqual(plan['Edits'][0], {'Start': 4, 'Length': 21, 'Text': '(value)'})
        self.assertEqual(plan['CompilationFingerprint'], 'fingerprint')
        with self.assertRaisesRegex(ValueError, 'overlapping'):
            plan_changes(doc, [edits[0], edits[0]], 'fingerprint')

    def test_empty_plan_is_unchanged(self):
        class Document:
            file = 'A.cs'
            raw = b'class A {}'

        after, plan = plan_changes(Document(), [], 'fingerprint')
        self.assertEqual(after, Document.raw)
        self.assertEqual(plan['Edits'], [])


if __name__ == '__main__':
    unittest.main()
