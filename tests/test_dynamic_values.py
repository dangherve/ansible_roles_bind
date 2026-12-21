"""Run from the role root with python3 -m unittest discover -s tests.

Requires ansible-core and dnspython. All DNS calls are simulated.
"""

import base64
import os
import unittest
from unittest.mock import patch

import dns.rcode
import dns.rdataclass
import dns.rrset

from library import bind_dynamic_values as records


def address(value, state="present"):
    return dict(name="www", type="A", value=value, state=state)


class DynamicValuesTest(unittest.TestCase):
    def setUp(self):
        self.params = dict(
            zone="example.org", port=53, key_name="test-update",
            key_secret=base64.b64encode(os.urandom(32)).decode(),
            key_algorithm="hmac-sha256", records=[],
        )
        self.current = dns.rrset.from_text(
            "www.example.org.", 600, "IN", "A", "192.0.2.1", "192.0.2.2"
        )
        lookup = patch.object(records, "read_rrset", return_value=self.current)
        self.lookup = lookup.start()
        self.addCleanup(lookup.stop)
        tcp = patch.object(records.dns.query, "tcp")
        self.send = tcp.start()
        self.addCleanup(tcp.stop)
        self.send.return_value.rcode.return_value = dns.rcode.NOERROR

    def test_replace_one_value_keeps_other_addresses_and_ttl(self):
        self.params["records"] = [address("192.0.2.1", "absent"), address("192.0.2.3")]
        self.assertTrue(records.apply_values(self.params, False))
        self.send.assert_called_once()
        message = self.send.call_args.args[0]
        self.assertEqual({r[0] for r in message.prerequisite}, set(self.current))
        delete, add = message.update
        self.assertEqual(delete.deleting, dns.rdataclass.NONE)
        self.assertEqual(str(delete[0]), "192.0.2.1")
        self.assertEqual(str(add[0]), "192.0.2.3")
        self.assertEqual(add.ttl, 600)

    def test_no_write_on_repeat_or_check_mode(self):
        self.params["records"] = [address("192.0.2.1"), address("192.0.2.3", "absent")]
        self.assertFalse(records.apply_values(self.params, False))
        self.params["records"] = [address("192.0.2.3")]
        self.assertTrue(records.apply_values(self.params, True))
        self.send.assert_not_called()

    def test_concurrent_change_fails_without_retry(self):
        self.params["records"] = [address("192.0.2.3")]
        self.send.return_value.rcode.return_value = dns.rcode.NXRRSET
        with self.assertRaisesRegex(ValueError, "NXRRSET"):
            records.apply_values(self.params, False)
        self.send.assert_called_once()

    def test_conflicting_values_and_out_of_zone_names_fail_before_writes(self):
        for invalid in [address("192.0.2.3", "absent"),
                        dict(address("192.0.2.4"), name="www.other.example.")]:
            self.params["records"] = [address("192.0.2.3"), invalid]
            with self.assertRaises(ValueError):
                records.apply_values(self.params, False)
        self.send.assert_not_called()
