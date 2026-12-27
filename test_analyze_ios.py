import unittest
from analyze_ios import normalize_objc, narrow_receiver, receiver_owners, member_candidates, local_binding, swift_signature, choose_overload, swift_call_arguments


class IosTests(unittest.TestCase):
    def test_macros_preserve_offsets(self):
        source = b'NS_ASSUME_NONNULL_BEGIN\r\ntypedef NS_ENUM(NSInteger, Mode) { A };\r\nNS_ASSUME_NONNULL_END'
        result = normalize_objc(source)
        self.assertEqual(len(result), len(source))
        self.assertEqual(source.index(b'Mode'), result.index(b'Mode'))
        self.assertEqual(source.count(b'\r\n'), result.count(b'\r\n'))
        self.assertIn(b'enum', result)
        self.assertNotIn(b'typedef', result)
        self.assertNotIn(b'NS_ASSUME_NONNULL', result)

    def test_comments_and_strings(self):
        source = b'// NS_ASSUME_NONNULL_BEGIN\n@"NS_ENUM(int, Mode)"'
        self.assertEqual(normalize_objc(source), source)

    def test_simple_bindings(self):
        self.assertEqual(local_binding('let store = Store()', True), ('store', 'Store'))
        self.assertEqual(local_binding('var store: Store? = nil', True), ('store', 'Store'))
        self.assertEqual(local_binding('Store *store = nil;', False), ('store', 'Store'))
        self.assertIsNone(local_binding('let x = arbitrary()', False))

    def test_overload(self):
        signatures = {0: swift_signature('func run(_ x: Int)'), 1: swift_signature('func run(_ x: String)')}
        self.assertEqual(choose_overload({0, 1}, signatures, *swift_call_arguments('store.run(42)', 'run')), {0})
        self.assertEqual(choose_overload({0, 1}, signatures, ['_'], [None]), {0, 1})
        self.assertEqual(choose_overload({0, 1, 2}, signatures, ['_'], ['Int']), {0, 1, 2})

    def test_self_super(self):
        symbols = [dict(Name='Child', Kind='NamedType', Owner=None, Base='Parent'),
                   dict(Name='Parent', Kind='NamedType', Owner=None),
                   dict(Name='Parent.run:', Kind='Method', Owner='Parent')]
        names = {'Child': {0}, 'Parent': {1}, 'run:': {2}}
        self.assertEqual(receiver_owners('self', 'Child', symbols, names, {}), {'Child'})
        owners = receiver_owners('super', 'Child', symbols, names, {})
        self.assertEqual(member_candidates(owners, 'run:', symbols, names), {2})

    def test_line_splice_offsets(self):
        source = b'@"abc\\\r\nxyz"'
        result = normalize_objc(source)
        self.assertEqual(len(result), len(source))
        self.assertEqual(result.index(b'\n'), source.index(b'\n'))
        self.assertEqual(result.index(b'xyz'), source.index(b'xyz'))

    def test_nested_receiver(self):
        symbols = [
            dict(Name='Store', Kind='NamedType', Owner=None),
            dict(Name='Store.shared', Kind='Property', Owner='Store', ValueType='Store'),
            dict(Name='Store.start', Kind='Method', Owner='Store'),
            dict(Name='Other.start', Kind='Method', Owner='Other')]
        names = {'Store': {0}, 'shared': {1}, 'start': {2, 3}}
        self.assertEqual(narrow_receiver('[[GLStore shared] ', {2, 3}, symbols, names, {'GLStore': {'Store'}}), {2})
        self.assertEqual(narrow_receiver('[[Unknown shared] ', {2, 3}, symbols, names, {}), {2, 3})
        self.assertEqual(narrow_receiver('[[Unknown shared] ', {2, 3}, symbols, names, {}, strict=True), set())


if __name__ == '__main__':
    unittest.main()
