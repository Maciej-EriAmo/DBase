"""Cynober-Secure-1.3: tożsamość węzła i podpisany handshake (docs/CYNOBER_IDENTITY.md §11)."""

import hashlib
import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import cynober_rpc as R
from karmazyn_handshake import _CryptoLayer, _recv_frame, _send_frame
from karmazyn_identity import (
    IdentityError,
    KnownNodes,
    NodeIdentity,
    fingerprint,
    node_id_of,
)


def ident(name: str) -> NodeIdentity:
    return NodeIdentity(hashlib.sha256(name.encode()).digest())


SERVER = ident("serwer")
CLIENT = ident("klient")
MALLORY = ident("mallory")


class _Base(unittest.TestCase):
    def setUp(self):
        R.clear_replay_cache()
        self.home = tempfile.mkdtemp(prefix="cyn13_")
        self._env = patch.dict(os.environ, {"CYNOBER_DATA_HOME": self.home})
        self._env.start()
        for k in ("KARM_PSK", "CYNOBER_SERVER_PK", "CYNOBER_TOFU", "CYNOBER_REQUIRE_PIN",
                  "CYNOBER_CLIENT_AUTH", "CYNOBER_FORCE_CRYPTO", "CYNOBER_ALLOW_UNAUTH"):
            os.environ.pop(k, None)
        self._who = threading.local()
        self._ident = patch.object(R, "load_or_create_identity", lambda: self._who.ident)
        self._ident.start()
        # os.environ jest wspólne dla wątków — PSK każdej strony trzymamy per wątek.
        self._psk = patch.object(
            R, "_get_psk", lambda: (getattr(self._who, "psk", None) or "").encode()
        )
        self._psk.start()

    def tearDown(self):
        self._psk.stop()
        self._ident.stop()
        self._env.stop()

    def listen(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        return srv, srv.getsockname()[1]

    def serve(self, srv, who: NodeIdentity, out: dict, env: dict | None = None):
        def run():
            self._who.ident = who
            self._who.psk = (env or {}).get("KARM_PSK")
            conn, _ = srv.accept()
            crypto = _CryptoLayer()
            try:
                with patch.dict(os.environ, env or {}):
                    m, lc, rc, hsl = R.perform_handshake(conn, crypto, True, time.monotonic() + 10)
                out.update(mode=m, key=crypto._key, rc=rc, hsl=hsl)
            except Exception as e:
                out["err"] = e
            finally:
                conn.close()

        t = threading.Thread(target=run, daemon=True)
        t.start()
        return t

    def connect(self, port, who: NodeIdentity, psk=None, **kw):
        self._who.ident = who
        self._who.psk = psk
        c = socket.create_connection(("127.0.0.1", port))
        crypto = _CryptoLayer()
        try:
            m, lc, rc, hsl = R.perform_handshake(c, crypto, False, time.monotonic() + 10, **kw)
            return {"mode": m, "key": crypto._key, "rc": rc, "lc": lc, "hsl": hsl}
        finally:
            c.close()

    def pair(self, mode="ecdh", server_env=None, client_env=None, server=SERVER, client=CLIENT, **kw):
        os.environ["CYNOBER_FORCE_CRYPTO"] = mode
        srv, port = self.listen()
        out: dict = {}
        t = self.serve(srv, server, out, server_env)
        try:
            with patch.dict(os.environ, client_env or {}):
                cli = self.connect(port, client, psk=(client_env or {}).get("KARM_PSK"), **kw)
        except Exception as e:
            cli = {"err": e}
        t.join(10)
        srv.close()
        return out, cli


class TestHonestPair(_Base):
    def _ok(self, mode, psk=None):
        env = {"CYNOBER_SERVER_PK": SERVER.pk.hex()}
        if psk:
            env["KARM_PSK"] = psk
        srv, cli = self.pair(mode, server_env={"KARM_PSK": psk} if psk else None, client_env=env)
        self.assertNotIn("err", srv, srv.get("err"))
        self.assertNotIn("err", cli, cli.get("err"))
        self.assertEqual(srv["key"], cli["key"])
        self.assertEqual(cli["rc"]["auth_peer"]["node_id"], SERVER.node_id)
        self.assertEqual(srv["rc"]["auth_peer"]["node_id"], CLIENT.node_id)
        self.assertEqual(cli["lc"]["node_id"], CLIENT.node_id)
        self.assertIsNotNone(cli["hsl"])

    def test_ecdh(self):
        self._ok("ecdh")

    def test_ecdh_psk(self):
        self._ok("ecdh", "sekret-sieci")

    def test_hss(self):
        if "hss" not in R.build_local_caps()["crypto"] and not R._HSS_AVAILABLE:
            self.skipTest("brak HSS")
        self._ok("hss")

    def test_hss_psk(self):
        if not R._HSS_AVAILABLE:
            self.skipTest("brak HSS")
        self._ok("hss", "sekret-sieci")

    def test_caps_carry_no_node_id(self):
        caps = R.build_local_caps()
        self.assertNotIn("node_id", caps)
        self.assertEqual(caps["auth"], ["ed25519"])
        self.assertEqual(caps["version"], "Cynober-Secure-1.3")

    def test_same_node_needs_no_pin(self):
        srv, cli = self.pair(server=SERVER, client=SERVER)
        self.assertNotIn("err", cli, cli.get("err"))
        self.assertEqual(cli["rc"]["auth_peer"]["source"], "self")


class TestPinning(_Base):
    def test_noninteractive_tofu_refused(self):
        srv, cli = self.pair()
        self.assertIsInstance(cli.get("err"), IdentityError)
        self.assertIn("Nieznany serwer", str(cli["err"]))
        self.assertIn(SERVER.fingerprint, str(cli["err"]))

    def test_prompt_pins_then_known(self):
        seen = []

        def yes(addr, fp, nid):
            seen.append((addr, fp, nid))
            return True

        srv, cli = self.pair(peer_address="db.local:8080", trust_prompt=yes)
        self.assertNotIn("err", cli, cli.get("err"))
        self.assertEqual(seen[0][1], SERVER.fingerprint)
        self.assertEqual(cli["rc"]["auth_peer"]["source"], "tofu")
        entry = KnownNodes().by_address("db.local:8080")
        self.assertEqual(entry["pk"], SERVER.pk.hex())

        R.clear_replay_cache()
        srv, cli = self.pair(peer_address="db.local:8080")  # bez promptu: już znany
        self.assertNotIn("err", cli, cli.get("err"))
        self.assertEqual(cli["rc"]["auth_peer"]["source"], "znany")

    def test_changed_key_refused_and_pin_kept(self):
        KnownNodes().remember(SERVER.pk, address="db.local:8080")
        srv, cli = self.pair(server=MALLORY, peer_address="db.local:8080",
                             trust_prompt=lambda *a: True)
        self.assertIsInstance(cli.get("err"), IdentityError)
        self.assertIn("się zmienił", str(cli["err"]))
        self.assertEqual(KnownNodes().by_address("db.local:8080")["pk"], SERVER.pk.hex())

    def test_profile_pin_mismatch(self):
        srv, cli = self.pair(server=MALLORY, client_env={"CYNOBER_SERVER_PK": SERVER.node_id})
        self.assertIsInstance(cli.get("err"), IdentityError)
        self.assertIn("niezgodny z profilem", str(cli["err"]))

    def test_require_pin(self):
        srv, cli = self.pair(client_env={"CYNOBER_REQUIRE_PIN": "1"},
                             trust_prompt=lambda *a: True)
        self.assertIsInstance(cli.get("err"), IdentityError)

    def test_forget(self):
        k = KnownNodes()
        k.remember(SERVER.pk, address="a:1")
        self.assertTrue(KnownNodes().forget("a:1"))
        self.assertIsNone(KnownNodes().by_node_id(SERVER.node_id))
        self.assertFalse(KnownNodes().forget("a:1"))


class TestServerPolicy(_Base):
    def test_known_policy_rejects_stranger(self):
        env = {"CYNOBER_SERVER_PK": SERVER.pk.hex()}
        srv, cli = self.pair(server_env={"CYNOBER_CLIENT_AUTH": "known"}, client_env=env)
        self.assertIsInstance(srv.get("err"), IdentityError)
        self.assertIn("err", cli)

    def test_known_policy_accepts_known(self):
        KnownNodes().remember(CLIENT.pk, source="admin")
        env = {"CYNOBER_SERVER_PK": SERVER.pk.hex()}
        srv, cli = self.pair(server_env={"CYNOBER_CLIENT_AUTH": "known"}, client_env=env)
        self.assertNotIn("err", srv, srv.get("err"))
        self.assertNotIn("err", cli, cli.get("err"))


class _Relay:
    """Przezroczysty pośrednik TCP; `edit` zmienia caps obu stron (F0s i F0c)."""

    def __init__(self, target_port, edit=None):
        self.srv = socket.socket()
        self.srv.bind(("127.0.0.1", 0))
        self.srv.listen(1)
        self.port = self.srv.getsockname()[1]
        self.target = target_port
        self.edit = edit or (lambda f: f)
        threading.Thread(target=self._run, daemon=True).start()

    @staticmethod
    def _pipe(a, b):
        try:
            while True:
                d = a.recv(65536)
                if not d:
                    break
                b.sendall(d)
        except OSError:
            pass
        for s in (a, b):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _run(self):
        c, _ = self.srv.accept()
        s = socket.create_connection(("127.0.0.1", self.target))
        _send_frame(c, self.edit(_recv_frame(s)))  # F0s
        _send_frame(s, self.edit(_recv_frame(c)))  # F0c
        threading.Thread(target=self._pipe, args=(c, s), daemon=True).start()
        self._pipe(s, c)


class TestActiveAttacks(_Base):
    def test_downgrade_strip_hss_detected(self):
        if not R._HSS_AVAILABLE:
            self.skipTest("brak HSS")

        def strip(frame):
            caps = json.loads(frame)
            caps["crypto"] = [m for m in caps["crypto"] if m != "hss"]
            return json.dumps(caps, ensure_ascii=False, sort_keys=True).encode()

        os.environ.pop("CYNOBER_FORCE_CRYPTO", None)
        srv, port = self.listen()
        out: dict = {}
        t = self.serve(srv, SERVER, out)
        relay = _Relay(port, strip)
        with patch.dict(os.environ, {"CYNOBER_SERVER_PK": SERVER.pk.hex()}):
            with self.assertRaises(IdentityError) as cm:
                self.connect(relay.port, CLIENT)
        # k_auth zależy od th, więc zmieniony transkrypt wychodzi już na AEAD ramki auth.
        self.assertIn("transkrypt", str(cm.exception))
        t.join(10)
        self.assertNotIn("mode", out)  # serwer nie zestawił sesji
        srv.close()

    def test_mitm_with_own_key_rejected_when_pinned(self):
        # Mallory kończy dwa osobne handshake'i — podpisuje własnym kluczem.
        srv, cli = self.pair(server=MALLORY, client_env={"CYNOBER_SERVER_PK": SERVER.pk.hex()})
        self.assertIsInstance(cli.get("err"), IdentityError)

    def test_psk_mismatch_message(self):
        env = {"CYNOBER_SERVER_PK": SERVER.pk.hex(), "KARM_PSK": "BBBB"}
        srv, cli = self.pair(server_env={"KARM_PSK": "AAAA"}, client_env=env)
        self.assertIsInstance(cli.get("err"), IdentityError)
        self.assertIn("PSK", str(cli["err"]))

    def test_pinned_server_speaking_12_refused(self):
        KnownNodes().remember(SERVER.pk, address="db.local:8080")
        srv, port = self.listen()

        def fake12():
            conn, _ = srv.accept()
            caps = {"version": "Cynober-Secure-1.2", "crypto": ["ecdh"], "hsl": "HSL-1.1",
                    "node_id": "node_000000000000", "ts": time.time(), "session_id": "ab" * 8}
            _send_frame(conn, json.dumps(caps).encode())
            try:
                _recv_frame(conn)
            except Exception:
                pass
            conn.close()

        threading.Thread(target=fake12, daemon=True).start()
        with patch.dict(os.environ, {"CYNOBER_ALLOW_UNAUTH": "1"}):
            with self.assertRaises(IdentityError) as cm:
                self.connect(port, CLIENT, peer_address="db.local:8080")
        self.assertIn("downgrade", str(cm.exception))
        srv.close()

    def test_unauth_12_server_needs_flag(self):
        srv, port = self.listen()

        def fake12():
            conn, _ = srv.accept()
            caps = {"version": "Cynober-Secure-1.2", "crypto": ["ecdh"], "hsl": "HSL-1.1",
                    "node_id": "node_000000000000", "ts": time.time(), "session_id": "cd" * 8}
            _send_frame(conn, json.dumps(caps).encode())
            try:
                _recv_frame(conn)
            except Exception:
                pass
            conn.close()

        threading.Thread(target=fake12, daemon=True).start()
        with self.assertRaises(RuntimeError) as cm:
            self.connect(port, CLIENT)
        self.assertIn("CYNOBER_ALLOW_UNAUTH", str(cm.exception))
        srv.close()


class TestPeersAndServer(unittest.TestCase):
    """peers.json z kluczem i polecenie TOŻSAMOŚĆ WĘZŁA na prawdziwym serwerze."""

    @classmethod
    def setUpClass(cls):
        from tests.test_server_rpc import TestServerHarness

        cls.harness = TestServerHarness()
        cls.port = cls.harness.start()
        time.sleep(0.05)

    @classmethod
    def tearDownClass(cls):
        cls.harness.stop()

    def setUp(self):
        R.clear_replay_cache()

    def test_node_identity_query(self):
        from cynober_client import CynoberClient
        from karmazyn_identity import load_or_create_identity

        me = load_or_create_identity()
        with CynoberClient("127.0.0.1", self.port) as c:
            res = c.query("TOŻSAMOŚĆ WĘZŁA")["results"][0]
            info = c.session_info()
        self.assertEqual(res["action"], "NODE_IDENTITY")
        self.assertEqual(res["data"]["node_id"], me.node_id)
        self.assertEqual(res["data"]["fingerprint"], me.fingerprint)
        self.assertTrue(info["authenticated"])
        self.assertEqual(info["trust_source"], "self")

    def test_peer_pk_mismatch_rejected(self):
        from cynober_replicate import _PeerRpc

        p = _PeerRpc("127.0.0.1", self.port, timeout=5, pk=MALLORY.pk.hex())
        with self.assertRaises(IdentityError):
            p.connect()
        p.close()

    def test_peer_pk_match(self):
        from cynober_replicate import _PeerRpc
        from karmazyn_identity import load_or_create_identity

        p = _PeerRpc("127.0.0.1", self.port, timeout=5, pk=load_or_create_identity().node_id)
        p.connect()
        self.assertTrue(p._sock_alive())
        p.close()

    def test_add_peer_with_key(self):
        from cynober_replicate import PeerRegistry, _ADD_PEER_RE

        m = _ADD_PEER_RE.match(
            f'DODAJ WĘZEŁ "b" HOST "10.0.0.2" PORT 8080 ENERGIA 0.5 KLUCZ "{SERVER.pk.hex()}"'
        )
        self.assertIsNotNone(m)
        self.assertEqual(m.group(8), SERVER.pk.hex())
        reg = PeerRegistry(tempfile.mkdtemp(prefix="peers13_"))
        reg.add("b", "10.0.0.2", 8080, pk=m.group(8).upper())
        self.assertEqual(reg.get("b")["pk"], SERVER.pk.hex())
        self.assertIsNone(_ADD_PEER_RE.match('DODAJ WĘZEŁ "b" HOST "h" PORT 1 KLUCZ "xyz"'))


class TestLab12(_Base):
    """Klient 1.3 + CYNOBER_ALLOW_UNAUTH=1 rozmawia ze starym serwerem 1.2 jego caps."""

    def test_client_answers_12_server(self):
        real = R.build_local_caps

        def caps():
            c = real()
            if getattr(self._who, "old", False):
                c = {**c, "version": "Cynober-Secure-1.2", "node_id": "node_serwer12ab"}
                c.pop("auth", None)
            return c

        srv, port = self.listen()
        out: dict = {}

        def run():
            self._who.old = True
            self._who.ident = SERVER
            self._who.psk = None
            conn, _ = srv.accept()
            crypto = _CryptoLayer()
            try:
                with patch.dict(os.environ, {"CYNOBER_ALLOW_UNAUTH": "1"}):
                    m, lc, rc, hsl = R.perform_handshake(conn, crypto, True, time.monotonic() + 10)
                out.update(key=crypto._key, rc=rc, hsl=hsl)
            except Exception as e:
                out["err"] = e
            finally:
                conn.close()

        with patch.object(R, "build_local_caps", caps):
            t = threading.Thread(target=run, daemon=True)
            t.start()
            with patch.dict(os.environ, {"CYNOBER_ALLOW_UNAUTH": "1", "CYNOBER_FORCE_CRYPTO": "ecdh"}):
                cli = self.connect(port, CLIENT)
            t.join(10)
        srv.close()
        self.assertNotIn("err", out, out.get("err"))
        self.assertEqual(out["rc"]["version"], "Cynober-Secure-1.2")
        self.assertNotIn("auth_peer", cli["rc"])
        self.assertEqual(cli["lc"]["version"], "Cynober-Secure-1.2")
        self.assertEqual(cli["key"], out["key"])
        self.assertIsNotNone(cli["hsl"])


class TestAuthFrame(unittest.TestCase):
    TH = hashlib.sha256(b"th").digest()

    def test_good(self):
        plain = R._build_auth(SERVER, "server", self.TH)
        self.assertEqual(R._check_auth(plain, "server", self.TH, {"ed25519"}), SERVER.pk)

    def test_other_transcript(self):
        plain = R._build_auth(SERVER, "server", self.TH)
        with self.assertRaises(IdentityError):
            R._check_auth(plain, "server", hashlib.sha256(b"inny").digest(), {"ed25519"})

    def test_reflection(self):
        plain = R._build_auth(CLIENT, "client", self.TH)
        with self.assertRaises(IdentityError):
            R._check_auth(plain, "server", self.TH, {"ed25519"})

    def test_node_id_must_match_pk(self):
        m = json.loads(R._build_auth(SERVER, "server", self.TH))
        m["node_id"] = MALLORY.node_id
        with self.assertRaises(IdentityError):
            R._check_auth(json.dumps(m).encode(), "server", self.TH, {"ed25519"})

    def test_alg_outside_common(self):
        plain = R._build_auth(SERVER, "server", self.TH)
        with self.assertRaises(IdentityError):
            R._check_auth(plain, "server", self.TH, {"ed25519+mldsa65"})


class TestVectors(unittest.TestCase):
    """Stałe wektory do zgodności z klientem natywnym (Rust)."""

    def test_vectors(self):
        shared = bytes(range(32))
        th = hashlib.sha256(b"cynober-1.3-th\0" + struct.pack(">I", 3) + b"abc").digest()
        with patch.object(R, "_get_psk", lambda: b""):
            prk, k_auth = R.derive_keys_13(shared, th)
        with patch.object(R, "_get_psk", lambda: b"psk"):
            prk_psk, k_auth_psk = R.derive_keys_13(shared, th)
        k_sess = R.session_key_13(prk, th, b"S", b"C")
        got = {
            "th": th.hex(),
            "prk": prk.hex(),
            "k_auth": k_auth.hex(),
            "k_auth_psk": k_auth_psk.hex(),
            "k_session": k_sess.hex(),
            "pk": SERVER.pk.hex(),
            "node_id": SERVER.node_id,
            "fingerprint": SERVER.fingerprint,
        }
        self.assertEqual(got, VECTORS, json.dumps(got, indent=1))
        self.assertEqual(node_id_of(SERVER.pk), SERVER.node_id)
        self.assertTrue(fingerprint(SERVER.pk).startswith("k1:"))


# k_auth / k_auth_psk sprawdzone niezależnie: cryptography HKDF(salt, shared, info).
VECTORS: dict = {
    "th": "0eaca238704d5dfb4f9a23007bff41e57c0a83c22dbe1a7593cb4ce9a9565920",
    "prk": "46bd320605c5a6b6163ab70bc6345b92a5f908e79fe58979c23ebb47d1a5e307",
    "k_auth": "45a7d65fe1c9ab0f817b265c503fe35469078242ce1995525d0fa4049b2644c2",
    "k_auth_psk": "3df1308fbc29721a06841939071caf52979824acb244efa4d8e4083ae2b14e1d",
    "k_session": "fc24faf7b572b44a8f8b25ba36a2c87c7bf66a2fcc1b603f0d6505ea5b67ff7c",
    "pk": "c7c02283361c90c49414e60050516427736b9e30211cfc9ba951b82a5ecf0771",
    "node_id": "3b3f3e42fd65b4c605f56c4468164775",
    "fingerprint": "k1:e035-5551-26ab-c146-e8d2",
}


if __name__ == "__main__":
    unittest.main()
