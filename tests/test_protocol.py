"""Unit tests for HMAC signing, replay protection, and WoL magic packets."""

import time
import unittest

from lanpulse.config import derive_secret_from_password
from lanpulse.protocol import (
    NonceCache,
    build_magic_packet,
    normalize_mac,
    sign_message,
    verify_message,
    verify_signature,
)


class TestProtocol(unittest.TestCase):
    def test_normalize_and_magic_packet(self) -> None:
        self.assertEqual(normalize_mac("48-4D-7E-F3-A9-1E"), "48:4d:7e:f3:a9:1e")
        pkt = build_magic_packet("48:4d:7e:f3:a9:1e")
        self.assertEqual(len(pkt), 102)
        self.assertEqual(pkt[:6], b"\xff" * 6)
        mac_bytes = bytes.fromhex("484d7ef3a91e")
        self.assertEqual(pkt[6:], mac_bytes * 16)
        with self.assertRaises(ValueError):
            normalize_mac("not-a-mac")

    def test_sign_and_verify_roundtrip(self) -> None:
        secret = "super-secret-lan-key"
        msg = sign_message({"type": "HEARTBEAT", "id": "abc", "state": "awake"}, secret)
        self.assertTrue(verify_signature(msg, secret))
        self.assertFalse(verify_signature(msg, "wrong-secret"))

        tampered = dict(msg)
        tampered["state"] = "off"
        self.assertFalse(verify_signature(tampered, secret))

    def test_verify_message_skew_and_replay(self) -> None:
        secret = "cluster-key-123"
        cache = NonceCache(ttl=60.0)
        now = time.time()
        msg = sign_message(
            {"action": "suspend", "target_id": "peer1", "ts": int(now)},
            secret,
        )
        ok, reason = verify_message(msg, secret, nonce_cache=cache, now=now)
        self.assertTrue(ok, reason)

        # Replay rejected
        ok2, reason2 = verify_message(msg, secret, nonce_cache=cache, now=now + 1)
        self.assertFalse(ok2)
        self.assertIn("replay", reason2)

        # Expired timestamp rejected
        old_msg = sign_message(
            {"action": "suspend", "target_id": "peer1", "ts": int(now - 120)},
            secret,
        )
        ok3, reason3 = verify_message(old_msg, secret, nonce_cache=cache, now=now)
        self.assertFalse(ok3)
        self.assertIn("expired", reason3)

    def test_derive_secret_from_password(self) -> None:
        k1 = derive_secret_from_password("my-home-lan-pass")
        k2 = derive_secret_from_password("my-home-lan-pass")
        k3 = derive_secret_from_password("different-pass")
        self.assertEqual(k1, k2)
        self.assertNotEqual(k1, k3)
        self.assertGreaterEqual(len(k1), 40)
        self.assertNotIn("=", k1)
        with self.assertRaises(ValueError):
            derive_secret_from_password("   ")


if __name__ == "__main__":
    unittest.main()
