"""Wspólna warstwa protokołu Cynober-Secure (serwer + klient + testy)."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import socket
import time
import zlib
from typing import Any

from karmazyn_handshake import (
    _CryptoLayer,
    _compress,
    _decompress,
    _recv_frame,
    _recv_json,
    _send_frame,
    _send_json,
)
from karmazyn_hsl import (
    CAP_RPC_QUERY,
    HSL_VERSION,
    HSLLink,
    perform_hsl_link,
    verify_capability,
)

from karmazyn_identity import (
    ALG_ED25519,
    SUPPORTED_ALGS,
    IdentityError,
    KnownNodes,
    check_client,
    check_server,
    fingerprint,
    load_or_create_identity,
    node_id_of,
)
from karmazyn_identity import verify as verify_sig

try:
    from karmazyn_handshake import _HSS_AVAILABLE, _CRYPTO_OK
except ImportError:
    _HSS_AVAILABLE = False
    _CRYPTO_OK = False

PROTO_VERSION = "Cynober-Secure-1.3"
PROTO_VERSION_12 = "Cynober-Secure-1.2"
LEGACY_VERSION = "Cynober-Secure-1.0"
LEGACY_VERSION_11 = "Cynober-Secure-1.1"
SUPPORTED_VERSIONS = frozenset({PROTO_VERSION, PROTO_VERSION_12, LEGACY_VERSION_11, LEGACY_VERSION})
# Wersje z HSL (faza 2).
HSL_PROTO_VERSIONS = frozenset({PROTO_VERSION, PROTO_VERSION_12})
# Wersje bez podpisanego handshake'u (poza legacy 1.0, które ma własną bramkę).
UNAUTH_VERSIONS = frozenset({PROTO_VERSION_12, LEGACY_VERSION_11})

RPC_TIMEOUT_SEC = 300.0
HS_TIMEOUT_SEC = 10.0

# Podtrzymanie stałych sesji TCP (idle ≠ rozłączenie)
TCP_KEEPALIVE_IDLE_SEC = 60
TCP_KEEPALIVE_INTERVAL_SEC = 10
TCP_KEEPALIVE_COUNT = 5


def apply_tcp_keepalive(
    sock,
    *,
    idle: int = TCP_KEEPALIVE_IDLE_SEC,
    interval: int = TCP_KEEPALIVE_INTERVAL_SEC,
    count: int = TCP_KEEPALIVE_COUNT,
) -> None:
    """SO_KEEPALIVE (+ platformowe timery, gdy dostępne)."""
    import sys

    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except OSError:
        return
    # Linux / niektóre BSD
    for opt, val in (
        (getattr(socket, "TCP_KEEPIDLE", None), idle),
        (getattr(socket, "TCP_KEEPINTVL", None), interval),
        (getattr(socket, "TCP_KEEPCNT", None), count),
    ):
        if opt is None:
            continue
        try:
            sock.setsockopt(socket.IPPROTO_TCP, opt, int(val))
        except OSError:
            pass
    # Windows: SIO_KEEPALIVE_VALS — argumentem jest krotka (onoff, ms, ms)
    if sys.platform == "win32":
        try:
            sock.ioctl(
                getattr(socket, "SIO_KEEPALIVE_VALS", 0x98000004),
                (1, int(idle * 1000), int(interval * 1000)),
            )
        except (OSError, AttributeError, ValueError, TypeError):
            pass
REPLAY_WINDOW_SEC = 300.0
CRYPTO_PRIORITY = ("hss", "ecdh", "simple")

# Multipleks po odszyfrowaniu (Faza 3 media). Legacy = brak prefiksu kind.
FRAME_RPC = 0x01
FRAME_KAFS = 0x02
FEATURE_KAFS = "kafs-stream"
FEATURE_MEDIA_PUT = "media:put"
FEATURE_MEDIA_GET = "media:stream"
DEFAULT_FEATURES = (FEATURE_KAFS, FEATURE_MEDIA_PUT, FEATURE_MEDIA_GET)
# Chunk KAFS (bajty payloadu danych, bez nagłówka)
KAFS_CHUNK_MAX = 1024 * 1024  # 1 MiB

# Anty-replay: session_id → timestamp (RAM, nie persystentne).
_SEEN_SESSIONS: dict[str, float] = {}
_MAX_SEEN_SESSIONS = 10_000


def _env_flag(name: str) -> str:
    return os.environ.get(name, "").strip().lower()


def allow_legacy_protocol() -> bool:
    """
    Legacy Cynober-Secure-1.0 (simple, bez HSL/anty-replay).
    Domyślnie: ON dla lokalnego/dev; OFF gdy MIN_CRYPTO=hss|ecdh albo CYNOBER_ALLOW_LEGACY=0.
    """
    v = _env_flag("CYNOBER_ALLOW_LEGACY")
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    min_c = _env_flag("CYNOBER_MIN_CRYPTO")
    if min_c in ("hss", "ecdh"):
        return False
    return True


def allow_unauth_protocol() -> bool:
    """1.1/1.2 (bez tożsamości węzła) — tylko świadomie: CYNOBER_ALLOW_UNAUTH=1."""
    return _env_flag("CYNOBER_ALLOW_UNAUTH") in ("1", "true", "yes", "on")


def allow_simple_crypto() -> bool:
    """XOR/simple — tylko świadomie albo gdy MIN_CRYPTO nie wymusza silniejszego."""
    v = _env_flag("CYNOBER_ALLOW_SIMPLE")
    if v in ("1", "true", "yes", "on"):
        return True
    if v in ("0", "false", "no", "off"):
        return False
    min_c = _env_flag("CYNOBER_MIN_CRYPTO")
    if min_c in ("hss", "ecdh"):
        return False
    return True


def is_compatible_version(version: str | None) -> bool:
    return version in SUPPORTED_VERSIONS


def build_local_caps() -> dict[str, Any]:
    crypto: list[str] = []
    if allow_simple_crypto():
        crypto.append("simple")
    if _CRYPTO_OK:
        crypto.append("ecdh")
    if _HSS_AVAILABLE:
        crypto.append("hss")
    if not crypto:
        # awaryjnie: bez żadnego trybu handshake padnie czytelnie
        crypto = ["simple"] if allow_simple_crypto() else (["hss"] if _HSS_AVAILABLE else ["ecdh"])

    force = os.environ.get("CYNOBER_FORCE_CRYPTO", "").strip().lower()
    if force in CRYPTO_PRIORITY:
        crypto = [force]

    # 1.3: bez node_id — tożsamość idzie podpisana i zaszyfrowana w fazie auth.
    return {
        "version": PROTO_VERSION,
        "crypto": crypto,
        "hsl": HSL_VERSION,
        "auth": list(SUPPORTED_ALGS),
        "ts": time.time(),
        "session_id": secrets.token_hex(8),
        # Faza 3: negocjacja mediów / KAFS (stary klient bez features → tylko RPC)
        "features": list(DEFAULT_FEATURES),
    }


def features_of(caps: dict | None) -> set[str]:
    if not caps:
        return set()
    raw = caps.get("features") or []
    if not isinstance(raw, (list, tuple)):
        return set()
    return {str(x) for x in raw}


def kafs_negotiated(local_caps: dict | None, remote_caps: dict | None) -> bool:
    """Obie strony deklarują kafs-stream → wolno multipleksować KAFS."""
    return FEATURE_KAFS in features_of(local_caps) and FEATURE_KAFS in features_of(remote_caps)


def pack_cleartext(kind: int, payload: bytes, *, framed: bool = False) -> bytes:
    """
    RPC (domyślnie): sam payload zlib/JSON — pełna kompatybilność wstecz.
    KAFS: zawsze 0x02 || payload (wymaga kafs-stream).
    Opcjonalnie FRAME_RPC z framed=True (0x01 || payload) — nie używane w 1.2.
    """
    if kind == FRAME_KAFS:
        if not framed:
            raise ValueError("KAFS wymaga framed=True (prefiks 0x02)")
        return bytes([FRAME_KAFS]) + payload
    if framed and kind == FRAME_RPC:
        return bytes([FRAME_RPC]) + payload
    return payload


def unpack_cleartext(raw: bytes) -> tuple[int, bytes]:
    """
    Zwraca (kind, payload).
    - 0x02… → KAFS
    - 0x01… → RPC z jawnym prefiksem (opcjonalny)
    - inaczej (np. zlib 0x78…) → legacy RPC
    """
    if not raw:
        return FRAME_RPC, raw
    if raw[0] == FRAME_KAFS:
        return FRAME_KAFS, raw[1:]
    if raw[0] == FRAME_RPC:
        # Jawny prefiks RPC — nie mylić z danymi (zlib = 0x78)
        return FRAME_RPC, raw[1:]
    return FRAME_RPC, raw


def clear_replay_cache() -> None:
    """Do testów — wyczyść pamięć session_id."""
    _SEEN_SESSIONS.clear()


def _prune_seen_sessions(now: float | None = None) -> None:
    """Usuń stare session_id (poza oknem) zamiast kasować całą pamięć."""
    now = time.time() if now is None else float(now)
    cutoff = now - REPLAY_WINDOW_SEC
    stale = [sid for sid, ts in _SEEN_SESSIONS.items() if ts < cutoff]
    for sid in stale:
        _SEEN_SESSIONS.pop(sid, None)
    if len(_SEEN_SESSIONS) <= _MAX_SEEN_SESSIONS:
        return
    # Overflow: wyrzuć najstarsze, zostaw świeże.
    ordered = sorted(_SEEN_SESSIONS.items(), key=lambda kv: kv[1])
    drop_n = len(_SEEN_SESSIONS) - _MAX_SEEN_SESSIONS
    for sid, _ in ordered[: max(0, drop_n)]:
        _SEEN_SESSIONS.pop(sid, None)


def _get_psk() -> bytes:
    return os.environ.get("KARM_PSK", "").encode("utf-8")


def apply_psk(crypto: _CryptoLayer) -> bool:
    """Wymieszaj PSK sieci w klucz sesji (jak KSH-1.2). Zwraca True jeśli PSK aktywny."""
    psk = _get_psk()
    if not psk or not crypto._key:
        return False
    crypto._key = hashlib.sha256(crypto._key + psk).digest()
    return True


def validate_remote_caps(local: dict, remote: dict) -> None:
    """Anty-replay: okno czasowe + jednorazowy session_id (KSH-1.2)."""
    remote_ts = float(remote.get("ts", 0))
    local_ts = float(local.get("ts", 0))
    if remote_ts <= 0:
        raise RuntimeError("Anty-replay: brak znacznika czasu w caps zdalnych")
    if abs(local_ts - remote_ts) > REPLAY_WINDOW_SEC:
        raise RuntimeError(
            f"Anty-replay: różnica zegarów {abs(local_ts - remote_ts):.0f}s "
            f"> {REPLAY_WINDOW_SEC:.0f}s"
        )

    session_id = remote.get("session_id", "")
    if not session_id:
        raise RuntimeError("Anty-replay: brak session_id w caps zdalnych")
    _prune_seen_sessions(local_ts)
    if session_id in _SEEN_SESSIONS:
        raise RuntimeError(f"Anty-replay: session_id '{session_id}' już użyty")

    _SEEN_SESSIONS[session_id] = float(remote_ts or local_ts)
    _prune_seen_sessions(local_ts)


def select_crypto_mode(local: dict, remote: dict) -> str:
    """Wybierz tryb: legacy 1.0 → simple (gdy dozwolone); inaczej najsilniejszy wspólny ≥ MIN_CRYPTO."""
    min_crypto = os.environ.get("CYNOBER_MIN_CRYPTO", "").strip().lower()
    if local.get("version") == LEGACY_VERSION or remote.get("version") == LEGACY_VERSION:
        if min_crypto in ("hss", "ecdh"):
            raise RuntimeError(
                f"Legacy Cynober-Secure-1.0 niedozwolone przy CYNOBER_MIN_CRYPTO={min_crypto}"
            )
        if not allow_legacy_protocol():
            raise RuntimeError(
                "Legacy Cynober-Secure-1.0 wyłączone (ustaw CYNOBER_ALLOW_LEGACY=1 tylko świadomie)"
            )
        common = set(local.get("crypto", [])) & set(remote.get("crypto", []))
        if "simple" in common and allow_simple_crypto():
            return "simple"
        raise RuntimeError("Klient 1.0 wymaga wspólnego trybu simple (i CYNOBER_ALLOW_SIMPLE)")

    common = set(local.get("crypto", [])) & set(remote.get("crypto", []))
    # CRYPTO_PRIORITY idzie od najsilniejszego: minimum odcina SŁABSZE tryby
    # (MIN=hss → tylko hss; MIN=ecdh → hss, ecdh).
    order = CRYPTO_PRIORITY
    if min_crypto in CRYPTO_PRIORITY:
        idx = order.index(min_crypto)
        order = order[: idx + 1]

    for mode in order:
        if mode == "simple" and not allow_simple_crypto():
            continue
        if mode in common:
            return mode
    raise RuntimeError(
        f"Brak wspólnego trybu krypto: lokalny={local.get('crypto')} "
        f"zdalny={remote.get('crypto')} min={min_crypto or '∅'}"
    )


def negotiate_crypto(
    sock: socket.socket,
    crypto: _CryptoLayer,
    mode: str,
    is_server: bool,
    deadline: float,
) -> str:
    if mode == "hss":
        if is_server:
            init_msg = _recv_json(sock, deadline)
            crypto.negotiate_hss_responder(sock, init_msg)
        else:
            crypto.negotiate_hss_initiator(sock, deadline)
    elif mode == "ecdh":
        if is_server:
            init_msg = _recv_json(sock, deadline)
            crypto.negotiate_ecdh_responder(sock, init_msg)
        else:
            crypto.negotiate_ecdh_initiator(sock, deadline)
    else:
        if is_server:
            init_msg = _recv_json(sock, deadline)
            crypto.negotiate_simple_responder(sock, init_msg)
        else:
            crypto.negotiate_simple_initiator(sock, deadline)
    return mode


def hsl_enabled(local_caps: dict, remote_caps: dict) -> bool:
    """HSL wymaga 1.2+ po obu stronach i flagi hsl."""
    if local_caps.get("version") not in HSL_PROTO_VERSIONS:
        return False
    if remote_caps.get("version") not in HSL_PROTO_VERSIONS:
        return False
    return bool(local_caps.get("hsl")) and bool(remote_caps.get("hsl"))


class _TranscriptRecorder:
    """Gniazdo, które zapisuje bajty fazy 0–1 (transkrypt 1.3).

    Protokół idzie krok po kroku (S: caps, C: caps, C: KEM, S: KEM), więc obie
    strony zapisują te same ramki w tej samej kolejności, z nagłówkiem długości.
    """

    def __init__(self, sock):
        self._sock = sock
        self.log = bytearray()

    def sendall(self, data):
        self.log += data
        return self._sock.sendall(data)

    def recv(self, n):
        d = self._sock.recv(n)
        self.log += d
        return d

    def __getattr__(self, name):
        return getattr(self._sock, name)


_TH_LABEL = b"cynober-1.3-th\0"
_AUTH_MAGIC = b"AUT1"
_AUTH_SIG_LABEL = b"cynober-auth-v1\0"


def _u32(n: int) -> bytes:
    return n.to_bytes(4, "big")


def _hkdf_extract(salt: bytes, ikm: bytes) -> bytes:
    return hmac.new(salt, ikm, hashlib.sha256).digest()


def _hkdf_expand32(prk: bytes, info: bytes) -> bytes:
    return hmac.new(prk, info + b"\x01", hashlib.sha256).digest()


def _psk_salt() -> bytes:
    psk = _get_psk()
    if not psk:
        return bytes(32)
    return hashlib.sha256(b"cynober-psk-v1\0" + psk).digest()


def derive_keys_13(shared: bytes, th: bytes) -> tuple[bytes, bytes]:
    """(prk, k_auth) — §5.2 CYNOBER_IDENTITY.md."""
    prk = _hkdf_extract(_psk_salt(), shared)
    return prk, _hkdf_expand32(prk, b"cynober-1.3 auth\0" + th)


def session_key_13(prk: bytes, th: bytes, a_s: bytes, a_c: bytes) -> bytes:
    th_final = hashlib.sha256(th + _u32(len(a_s)) + a_s + _u32(len(a_c)) + a_c).digest()
    return _hkdf_expand32(prk, b"cynober-1.3 session\0" + th_final)


def _auth_sig_msg(role: str, th: bytes) -> bytes:
    return _AUTH_SIG_LABEL + role.encode("ascii") + b"\0" + th


def _auth_aad(role: str) -> bytes:
    return b"cynober-auth-v1|" + role.encode("ascii")


def _build_auth(own, role: str, th: bytes) -> bytes:
    msg = {
        "type": "auth",
        "role": role,
        "alg": ALG_ED25519,
        "pk": own.pk.hex(),
        "node_id": own.node_id,
        "sig": own.sign(_auth_sig_msg(role, th)).hex(),
    }
    return json.dumps(msg, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _check_auth(plain: bytes, role: str, th: bytes, algs: set[str]) -> bytes:
    """Zwraca pk drugiej strony albo rzuca IdentityError."""
    try:
        m = json.loads(plain.decode("utf-8"))
        pk = bytes.fromhex(str(m.get("pk", "")))
        sig = bytes.fromhex(str(m.get("sig", "")))
    except (ValueError, UnicodeDecodeError, AttributeError) as e:
        raise IdentityError(f"Auth: uszkodzona ramka ({e})") from e
    if m.get("type") != "auth" or m.get("role") != role:
        raise IdentityError(f"Auth: oczekiwano ramki roli {role!r}")
    if m.get("alg") not in algs:
        raise IdentityError(f"Auth: algorytm {m.get('alg')!r} spoza wspólnych {sorted(algs)}")
    if m.get("node_id") != node_id_of(pk):
        raise IdentityError("Auth: node_id nie jest skrótem klucza publicznego")
    if not verify_sig(pk, _auth_sig_msg(role, th), sig):
        raise IdentityError("Auth: zły podpis transkryptu (MITM albo podmieniona ramka)")
    return pk


def _authenticate(
    sock,
    crypto: _CryptoLayer,
    is_server: bool,
    deadline: float,
    th: bytes,
    algs: set[str],
    address: str,
    trust_prompt,
    server_pk: str | None = None,
) -> tuple[bytes, str]:
    """Faza auth 1.3. Ustawia crypto._key = k_session. Zwraca (pk peera, źródło zaufania)."""
    own = load_or_create_identity()
    assert crypto._key
    prk, k_auth = derive_keys_13(crypto._key, th)

    def send(plain: bytes, role: str) -> None:
        _send_frame(sock, _AUTH_MAGIC + crypto.encrypt(plain, key=k_auth, aad=_auth_aad(role)))

    def recv(role: str) -> bytes:
        raw = _recv_frame(sock, deadline)
        if not raw.startswith(_AUTH_MAGIC):
            raise IdentityError("Auth: oczekiwano ramki uwierzytelnienia")
        try:
            return crypto.decrypt(raw[len(_AUTH_MAGIC):], key=k_auth, aad=_auth_aad(role))
        except Exception as e:
            raise IdentityError(
                "Auth: nie da się odszyfrować ramki — PSK albo transkrypt niezgodny"
            ) from e

    if is_server:
        a_s = _build_auth(own, "server", th)
        send(a_s, "server")
        a_c = recv("client")
        peer_pk = _check_auth(a_c, "client", th, algs)
        source = check_client(peer_pk, own=own)
    else:
        a_s = recv("server")
        peer_pk = _check_auth(a_s, "server", th, algs)
        source = check_server(
            peer_pk, address, own=own, prompt=trust_prompt, expected=server_pk
        )
        a_c = _build_auth(own, "client", th)
        send(a_c, "client")

    crypto._key = session_key_13(prk, th, a_s, a_c)
    return peer_pk, source


def _peer_address(sock, explicit: str | None) -> str:
    if explicit:
        return explicit
    try:
        host, port = sock.getpeername()[:2]
        return f"{host}:{port}"
    except (OSError, ValueError, TypeError):
        return ""


def perform_handshake(
    sock: socket.socket,
    crypto: _CryptoLayer,
    is_server: bool,
    deadline: float,
    *,
    client_version: str | None = None,
    peer_address: str | None = None,
    trust_prompt=None,
    server_pk: str | None = None,
) -> tuple[str, dict, dict, HSLLink | None]:
    """
    Fazy 0+1 (+auth gdy 1.3, +2 HSL gdy 1.2+). Zwraca (crypto_mode, local_caps, remote_caps, hsl_link).

    1.3: po handshake'u `local_caps["node_id"]` / `remote_caps["node_id"]` to
    node_id z kluczy (uwierzytelnione), a `remote_caps["auth_peer"]` opisuje peera.
    client_version: wymuszenie starszej wersji caps po stronie klienta (testy legacy).
    peer_address: host:port, pod którym klient przypina klucz serwera.
    trust_prompt: (adres, odcisk, node_id) → bool — TOFU interaktywne.
    server_pk: oczekiwany klucz serwera (pk hex albo node_id), np. z peers.json.
    """
    local_caps = build_local_caps()
    if not is_server and client_version and client_version != PROTO_VERSION:
        local_caps = {**local_caps, "version": client_version, "node_id": _node_id()}
        local_caps.pop("auth", None)
        if client_version == LEGACY_VERSION:
            local_caps["crypto"] = ["simple"]
    address = "" if is_server else _peer_address(sock, peer_address)

    rec = _TranscriptRecorder(sock)
    if is_server:
        _send_json(rec, local_caps)
        remote_caps = _recv_json(rec, deadline)
    else:
        # Serwer mówi pierwszy: klient zna jego wersję, zanim wyśle swoje caps.
        remote_caps = _recv_json(rec, deadline)

    remote_ver = remote_caps.get("version")
    if not is_compatible_version(remote_ver):
        raise RuntimeError(
            f"Niezgodna wersja protokołu: oczekiwano jednej z {SUPPORTED_VERSIONS}, "
            f"otrzymano {remote_ver!r}"
        )

    # Serwer: odrzuć legacy zanim wejdziemy w simple/bez HSL.
    if is_server and (
        remote_ver == LEGACY_VERSION or local_caps.get("version") == LEGACY_VERSION
    ):
        if not allow_legacy_protocol():
            raise RuntimeError(
                "Odrzucono legacy Cynober-Secure-1.0 "
                "(CYNOBER_ALLOW_LEGACY=0 lub CYNOBER_MIN_CRYPTO=hss|ecdh)"
            )

    local13 = local_caps.get("version") == PROTO_VERSION
    authed = local13 and remote_ver == PROTO_VERSION
    if local13 and not authed:
        # Druga strona nie umie się podpisać.
        if not is_server and address and KnownNodes().by_address(address) is not None:
            raise IdentityError(
                f"Serwer {address} był już uwierzytelniony, a teraz mówi {remote_ver} "
                "bez podpisu — możliwy downgrade. Połączenie odrzucone."
            )
        unauth_gate = (not is_server) or remote_ver in UNAUTH_VERSIONS
        if unauth_gate and not allow_unauth_protocol():
            raise RuntimeError(
                f"Peer {remote_ver} nie uwierzytelnia węzła (wymagane {PROTO_VERSION}). "
                "CYNOBER_ALLOW_UNAUTH=1 tylko w labie."
            )
        if not is_server:
            # Lab: odpowiedz serwerowi 1.x jego caps (stary serwer nie zna 1.3).
            local_caps = {**local_caps, "version": remote_ver, "node_id": _node_id()}
            local_caps.pop("auth", None)
            if remote_ver == LEGACY_VERSION:
                local_caps["crypto"] = ["simple"]

    if not is_server:
        _send_json(rec, local_caps)

    # Legacy 1.0 nie wysyłała ts/session_id — pomijamy anty-replay.
    if remote_ver != LEGACY_VERSION and local_caps.get("version") != LEGACY_VERSION:
        validate_remote_caps(local_caps, remote_caps)

    mode = select_crypto_mode(local_caps, remote_caps)
    negotiate_crypto(rec, crypto, mode, is_server, deadline)
    th = hashlib.sha256(_TH_LABEL + bytes(rec.log)).digest()

    if authed:
        algs = set(local_caps.get("auth") or []) & set(remote_caps.get("auth") or [])
        if not algs:
            raise IdentityError(
                f"Brak wspólnego algorytmu podpisu: lokalny={local_caps.get('auth')} "
                f"zdalny={remote_caps.get('auth')}"
            )
        peer_pk, source = _authenticate(
            sock, crypto, is_server, deadline, th, algs, address, trust_prompt,
            server_pk=server_pk,
        )
        own = load_or_create_identity()
        local_caps["node_id"] = own.node_id
        remote_caps["node_id"] = node_id_of(peer_pk)
        remote_caps["auth_peer"] = {
            "node_id": node_id_of(peer_pk),
            "fingerprint": fingerprint(peer_pk),
            "pk": peer_pk.hex(),
            "source": source,
        }
    else:
        apply_psk(crypto)
        if local13:
            local_caps["node_id"] = _node_id()

    hsl_link: HSLLink | None = None
    if hsl_enabled(local_caps, remote_caps):
        assert crypto._key
        hsl_link = perform_hsl_link(
            sock,
            crypto._key,
            local_caps,
            remote_caps,
            is_server,
            deadline,
            crypto=crypto,
            crypto_mode=mode,
        )

    return mode, local_caps, remote_caps, hsl_link


def _node_id() -> str:
    from cynober_paths import load_or_create_node_id

    return load_or_create_node_id()


def error_result(message: str, action: str = "PROTOCOL") -> list[dict[str, Any]]:
    return [{"status": "error", "action": action, "message": message}]


def encode_response(results: list[dict[str, Any]]) -> bytes:
    return json.dumps({"results": results}, ensure_ascii=False).encode("utf-8")


def encrypt_rpc_request(crypto: _CryptoLayer, blob: bytes, hsl: HSLLink | None) -> bytes:
    if hsl:
        return crypto.encrypt(
            blob,
            key=hsl.request_key(),
            aad=hsl.aad_request(),
        )
    return crypto.encrypt(blob)


def decrypt_rpc_request(crypto: _CryptoLayer, enc: bytes, hsl: HSLLink | None) -> bytes:
    if hsl:
        return crypto.decrypt(
            enc,
            key=hsl.request_key(),
            aad=hsl.aad_request(),
        )
    return crypto.decrypt(enc)


def encrypt_rpc_response(crypto: _CryptoLayer, blob: bytes, hsl: HSLLink | None) -> bytes:
    if hsl:
        return crypto.encrypt(
            blob,
            key=hsl.response_key(),
            aad=hsl.aad_response(),
        )
    return crypto.encrypt(blob)


def decrypt_rpc_response(crypto: _CryptoLayer, enc: bytes, hsl: HSLLink | None) -> bytes:
    if hsl:
        return crypto.decrypt(
            enc,
            key=hsl.response_key(),
            aad=hsl.aad_response(),
        )
    return crypto.decrypt(enc)


def send_encrypted_response(
    conn,
    crypto,
    results: list[dict[str, Any]],
    hsl: HSLLink | None = None,
    *,
    framed: bool = False,
) -> None:
    # RPC zawsze legacy cleartext (zlib JSON) — kompatybilność z klientami 1.0–1.2
    # Parametr framed ignorowany dla RPC (zarezerwowany / no-op).
    _ = framed
    compressed = _compress(encode_response(results))
    clear = pack_cleartext(FRAME_RPC, compressed, framed=False)
    enc = encrypt_rpc_response(crypto, clear, hsl)
    _send_frame(conn, enc)


def send_encrypted_kafs(
    conn,
    crypto,
    kafs_body: bytes,
    hsl: HSLLink | None = None,
) -> None:
    """Wyślij ramkę KAFS (prefiks 0x02)."""
    clear = pack_cleartext(FRAME_KAFS, kafs_body, framed=True)
    enc = encrypt_rpc_response(crypto, clear, hsl)
    _send_frame(conn, enc)


def decrypt_inbound_frame(
    enc: bytes,
    crypto,
    hsl: HSLLink | None = None,
    *,
    is_request: bool = True,
) -> tuple[int, bytes]:
    """Odszyfruj ramkę → (kind, clear_payload bez kind)."""
    if is_request:
        raw = decrypt_rpc_request(crypto, enc, hsl)
    else:
        raw = decrypt_rpc_response(crypto, enc, hsl)
    return unpack_cleartext(raw)


def build_rpc_request(query: str, hsl: HSLLink | None = None) -> dict[str, Any]:
    """Żądanie RPC z capability token (v7.5)."""
    req: dict[str, Any] = {"query": query}
    if hsl:
        req["cap"] = hsl.rpc_capability(CAP_RPC_QUERY)
        req["epoch"] = hsl.epoch
    return req


def _verify_rpc_capability(req: dict[str, Any], hsl: HSLLink) -> None:
    cap = req.get("cap")
    if not cap or not isinstance(cap, str):
        raise ValueError("Brak capability token (cap) — wymagany HSL v7.5+")
    hsl.ensure_epoch()
    if verify_capability(hsl.s_target, CAP_RPC_QUERY, cap):
        return
    # Granica epoki — tolerancja ±1 (rozjazd zegarów)
    if hsl._shared_key and hsl._commit_local and hsl._commit_remote:
        from karmazyn_hsl import prism_target

        for delta in (-1, 1):
            alt = prism_target(
                hsl._shared_key,
                hsl._commit_local,
                hsl._commit_remote,
                hsl.epoch + delta,
                task=hsl.task,
                prisms=hsl.prisms,
                qkd_seed=hsl._qkd_seed,
            )
            if verify_capability(alt, CAP_RPC_QUERY, cap):
                hsl.epoch += delta
                hsl.s_target = alt
                return
    raise ValueError("Nieprawidłowy capability token — brak rezonansu sesji")


def decode_request(enc_req: bytes, crypto, hsl: HSLLink | None = None) -> str:
    """Zdekoduj żądanie RPC (kind=RPC). KAFS → ValueError z kodem dla handle_client."""
    try:
        kind, payload = decrypt_inbound_frame(enc_req, crypto, hsl, is_request=True)
    except (zlib.error, ValueError, IndexError) as e:
        raise ValueError(f"Nie można odszyfrować ramki: {e}") from e
    if kind == FRAME_KAFS:
        raise ValueError("KAFS_FRAME")  # sygnał dla pętli serwera (upload)
    if kind != FRAME_RPC:
        raise ValueError(f"Nieznany frame_kind={kind}")
    try:
        raw = _decompress(payload)
    except (zlib.error, ValueError, IndexError) as e:
        raise ValueError(f"Nie można zdekompresować ramki RPC: {e}") from e
    try:
        req = json.loads(raw.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"Niepoprawny JSON w żądaniu: {e}") from e
    if not isinstance(req, dict):
        raise ValueError("Żądanie RPC musi być obiektem JSON")
    if hsl:
        _verify_rpc_capability(req, hsl)
    if "query" not in req:
        raise ValueError("Brak pola 'query' w żądaniu RPC")
    query = req["query"]
    if not isinstance(query, str):
        raise ValueError("Pole 'query' musi być tekstem")
    return query


def encode_rpc_request_frame(
    query: str,
    crypto,
    hsl: HSLLink | None = None,
    *,
    framed: bool = False,
) -> bytes:
    """Zbuduj zaszyfrowaną ramkę żądania RPC (zawsze legacy zlib JSON)."""
    _ = framed
    req_blob = json.dumps(
        build_rpc_request(query, hsl), ensure_ascii=False
    ).encode("utf-8")
    compressed = _compress(req_blob)
    clear = pack_cleartext(FRAME_RPC, compressed, framed=False)
    return encrypt_rpc_request(crypto, clear, hsl)


def encode_kafs_request_frame(
    kafs_body: bytes,
    crypto,
    hsl: HSLLink | None = None,
) -> bytes:
    clear = pack_cleartext(FRAME_KAFS, kafs_body, framed=True)
    return encrypt_rpc_request(crypto, clear, hsl)


def decode_rpc_response_frame(
    enc_resp: bytes,
    crypto,
    hsl: HSLLink | None = None,
) -> tuple[int, Any]:
    """
    Zwraca (kind, data):
      FRAME_RPC → dict JSON odpowiedzi
      FRAME_KAFS → bytes body KAFS
    """
    kind, payload = decrypt_inbound_frame(enc_resp, crypto, hsl, is_request=False)
    if kind == FRAME_KAFS:
        return FRAME_KAFS, payload
    try:
        raw = _decompress(payload)
        return FRAME_RPC, json.loads(raw.decode("utf-8"))
    except (zlib.error, ValueError, json.JSONDecodeError, UnicodeDecodeError) as e:
        raise ValueError(f"Uszkodzona odpowiedź RPC: {e}") from e


def parse_response_payload(res_data: dict[str, Any]) -> tuple[list[dict[str, Any]], str | None]:
    if "error" in res_data:
        err = res_data["error"]
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code") or str(err)
        else:
            msg = str(err)
        return [], msg
    return res_data.get("results", []), None


def send_handshake_error(conn: socket.socket, code: str, message: str, **extra) -> None:
    try:
        _send_json(conn, {"error": {"code": code, "message": message, **extra}})
    except (ConnectionError, OSError):
        pass