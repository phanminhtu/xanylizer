"""Bounded coordinate validation for opt-in external property trace."""
import unittest
from csharp_syntax import parse_source
from csharp_external_property_trace import PropertyTrace


class PropertyTraceTests(unittest.TestCase):
    def test_exact_coordinate_selection(self):
        raw=b'class C { void Run(){ thing.Name="x"; } }'
        codec,tree=parse_source(raw)
        pending=[tree.root_node]
        while pending:
            n=pending.pop()
            if n.type=='member_access_expression':
                name=n.child_by_field_name('name')
                break
            pending.extend(n.named_children)
        trace=PropertyTrace([{'File':'Case.cs','Line':1,'Column':29}])
        self.assertIsNotNone(trace.selected('Case.cs',raw,codec,name))
        self.assertIsNone(trace.selected('Other.cs',raw,codec,name))
        trace=PropertyTrace([{'File':'Case.cs','Line':1,'Column':30}])
        self.assertIsNone(trace.selected('Case.cs',raw,codec,name))

    def test_reject_unknown_duplicate_unbounded_coordinates(self):
        valid={'File':'Case.cs','Line':1,'Column':1}
        for positions in ([],[valid]*2,[dict(valid,File='../other.cs')],[dict(valid,Line=True)],
                          [dict(valid,Column=0)],[dict(valid,Extra='body')],[dict(valid,File='C:\\file.cs')],
                          [dict(valid,Line=i+1) for i in range(17)]):
            with self.subTest(positions=positions):
                with self.assertRaises(ValueError):
                    PropertyTrace(positions)


if __name__=='__main__':unittest.main()
