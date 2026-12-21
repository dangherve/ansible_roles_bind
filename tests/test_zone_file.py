"""Run from the role root with python3 -m unittest discover -s tests."""

import unittest

from library.bind_zone_file import plan, records


def zone(address="192.0.2.1", serial=1, extra=()):
    return records([
        f"example.org. 300 IN SOA ns.example.org. hostmaster.example.org. {serial} 300 60 3600 300",
        "example.org. 300 IN NS ns.example.org.",
        f"www.example.org. 300 IN A {address}",
        *extra,
    ])


class ZoneFileTest(unittest.TestCase):
    def test_first_file_allows_live_values_but_rejects_unverified_edits(self):
        live = zone(extra=["home.example.org. 300 IN A 192.0.2.50"])
        self.assertEqual(plan("example.org", None, zone(), live), [])
        with self.assertRaisesRegex(ValueError, "First deployment"):
            plan("example.org", None, zone("192.0.2.5"), live)

    def test_plan_only_changes_git_edits_and_checks_live_serial(self):
        live = zone(serial=42, extra=['live.example.org. 300 IN TXT "keep this"'])
        commands = plan("example.org", zone(), zone("192.0.2.2"), live)
        self.assertEqual(commands, [
            "prereq yxrrset example.org. IN SOA ns.example.org. hostmaster.example.org. 42 300 60 3600 300",
            "update delete www.example.org. IN A 192.0.2.1",
            "update add www.example.org. 300 IN A 192.0.2.2",
        ])

    def test_no_update_for_serial_only_or_already_applied_change(self):
        changed = zone("192.0.2.2")
        self.assertEqual(plan("example.org", zone(), zone(serial=10), changed), [])
        self.assertEqual(plan("example.org", zone(), changed, changed), [])

    def test_same_name_and_type_conflicts_are_rejected(self):
        live = zone(extra=["www.example.org. 300 IN A 192.0.2.50"])
        with self.assertRaisesRegex(ValueError, "both changed"):
            plan("example.org", zone(), zone("192.0.2.2"), live)

    def test_explicit_removal_preserves_unrelated_live_data(self):
        old = zone(extra=['www.example.org. 300 IN TXT "remove me"'])
        live = zone(extra=['www.example.org. 300 IN TXT "remove me"',
                           'live.example.org. 300 IN AAAA 2001:db8::1'])
        self.assertEqual(plan("example.org", old, zone(), live)[1:],
                         ['update delete www.example.org. IN TXT "remove me"'])


if __name__ == "__main__":
    unittest.main()
