from pathlib import Path
import runpy
import tempfile
import unittest


class InheritedExplicitArityTests(unittest.TestCase):
    def test_same_arity_competitors_and_nonmethods_remain_blockers(self):
        run_case = runpy.run_path(str(Path(__file__).parent / 'tools/test-binding-cases.py'))['run_case']
        base = """namespace N {
class Base {
    public void Pick<T>(int value) {} // target:base
}
class Child : Base {
    DECLARATION
}
class Caller {
    void Run(Child child) {
        child.Pick<int>(1); // skip
    }
}
}"""
        for blocker in ('public void Pick<T>(string value) {}', 'public int Pick;', 'public class Pick<T> {}'):
            with self.subTest(blocker=blocker), tempfile.TemporaryDirectory() as directory:
                fixture = Path(directory) / 'blocked.cs.fixture'
                fixture.write_text(base.replace('DECLARATION', blocker), encoding='utf-8')
                self.assertEqual(run_case(fixture), 1)


if __name__ == '__main__':
    unittest.main()
