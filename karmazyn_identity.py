"""karmazyn_identity.py — tożsamość węzła i pinning (Cynober-Secure-1.3).

Spec: docs/CYNOBER_IDENTITY.md.

Model: bąbel `tożsamość_węzła` (klucz Ed25519, node_id = skrót klucza
publicznego) i bąbel `znane_węzły` (przypięte klucze innych węzłów).
Nośnik w DBase: `{data_home}/node_key.kafx` (ziarno zapieczętowane KAFX
kluczem z master.key) i `{data_home}/znane_wezly.json`.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives import serialization

ALG_ED25519 = "ed25519"
SUPPORTED_ALGS = (ALG_ED25519,)

_NODE_ID_LABEL = b"cynober-node-id-v1"
_FP_LABEL = b"cynober-fp-v1"
_IDENTITY_WORLD = "_tozsamosc_wezla"


class IdentityError(RuntimeError):
    """Uwierzytelnienie węzła nie przeszło (podpis, pinning, polityka)."""


def node_id_of(pk: bytes) -> str:
    return hashlib.sha256(_NODE_ID_LABEL + pk).hexdigest()[:32]


def fingerprint(pk: bytes) -> str:
    """Odcisk do pokazania człowiekowi: k1:xxxx-xxxx-xxxx-xxxx-xxxx."""
    d = hashlib.sha256(_FP_LABEL + pk).hexdigest()[:20]
    return "k1:" + "-".join(d[i:i + 4] for i in range(0, 20, 4))


def verify(pk: bytes, msg: bytes, sig: bytes) -> bool:
    if len(pk) != 32 or len(sig) != 64:
        return False
    try:
        Ed25519PublicKey.from_public_bytes(pk).verify(sig, msg)
        return True
    except (InvalidSignature, ValueError):
        return False


@dataclass(frozen=True)
class NodeIdentity:
    seed: bytes
    alias: str = ""  # stary losowy node_id (tylko logi)

    @property
    def _sk(self) -> Ed25519PrivateKey:
        return Ed25519PrivateKey.from_private_bytes(self.seed)

    @property
    def pk(self) -> bytes:
        return self._sk.public_key().public_bytes(
            serialization.Encoding.Raw, serialization.PublicFormat.Raw
        )

    @property
    def node_id(self) -> str:
        return node_id_of(self.pk)

    @property
    def fingerprint(self) -> str:
        return fingerprint(self.pk)

    def sign(self, msg: bytes) -> bytes:
        return self._sk.sign(msg)

    @classmethod
    def generate(cls, alias: str = "") -> "NodeIdentity":
        return cls(os.urandom(32), alias)

    def __repr__(self) -> str:  # nigdy nie pokazuj ziarna
        return f"NodeIdentity({self.fingerprint}, node_id={self.node_id})"


# ── bąbel tożsamość_węzła (nośnik: plik KAFX) ───────────────────────────────

_cache: dict[str, NodeIdentity] = {}
_cache_lock = threading.Lock()


def node_key_path() -> Path:
    from cynober_paths import data_home

    return data_home() / "node_key.kafx"


def _legacy_alias() -> str:
    from cynober_paths import node_id_path

    try:
        return node_id_path().read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def load_or_create_identity() -> NodeIdentity:
    """Tożsamość tego węzła. Pierwsze wywołanie tworzy klucz i go pieczętuje."""
    from karmazyn_cipher import unwrap_kafx, wrap_kafx

    path = node_key_path()
    key = str(path)
    with _cache_lock:
        hit = _cache.get(key)
        if hit is not None:
            return hit
        alias = _legacy_alias()
        if path.exists():
            try:
                seed = unwrap_kafx(path.read_bytes(), world=_IDENTITY_WORLD)
            except ValueError as e:
                # Nie generujemy nowego klucza po cichu — to zmieniłoby tożsamość.
                raise IdentityError(
                    f"Nie da się otworzyć {path} ({e}). Sprawdź master.key; "
                    "usunięcie pliku tworzy NOWĄ tożsamość węzła."
                ) from e
            if len(seed) != 32:
                raise IdentityError(f"{path}: uszkodzone ziarno klucza")
            ident = NodeIdentity(seed, alias)
        else:
            ident = NodeIdentity.generate(alias)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".kafx.tmp")
            tmp.write_bytes(wrap_kafx(ident.seed, _IDENTITY_WORLD))
            tmp.replace(path)
        _cache[key] = ident
        return ident


def reset_identity_cache() -> None:
    """Testy: inny CYNOBER_DATA_HOME → inna tożsamość."""
    with _cache_lock:
        _cache.clear()


# ── bąbel znane_węzły (pinning) ─────────────────────────────────────────────

_known_lock = threading.Lock()


def known_nodes_path() -> Path:
    from cynober_paths import data_home

    return data_home() / "znane_wezly.json"


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class KnownNodes:
    """Przypięte klucze innych węzłów: node_id → {pk, alg, adresy, źródło, …}."""

    def __init__(self, path: Optional[Path] = None):
        self.path = path or known_nodes_path()
        self._nodes: dict[str, dict[str, Any]] = {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._nodes = {str(k): v for k, v in raw.items() if isinstance(v, dict)}
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as e:
            # Uszkodzony rejestr = brak zaufania, nie „wszystko nowe” (to otwierałoby TOFU).
            raise IdentityError(f"Uszkodzony rejestr znanych węzłów {self.path}: {e}") from e

    def _save(self) -> None:
        from cynober_paths import atomic_write_json

        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(self.path, self._nodes)

    def all(self) -> dict[str, dict[str, Any]]:
        return {k: dict(v) for k, v in self._nodes.items()}

    def by_node_id(self, node_id: str) -> Optional[dict[str, Any]]:
        e = self._nodes.get(node_id)
        return dict(e, node_id=node_id) if e else None

    def by_address(self, address: str) -> Optional[dict[str, Any]]:
        for nid, e in self._nodes.items():
            if address in (e.get("adresy") or []):
                return dict(e, node_id=nid)
        return None

    def remember(self, pk: bytes, *, address: str = "", source: str = "tofu",
                 alg: str = ALG_ED25519) -> str:
        nid = node_id_of(pk)
        with _known_lock:
            e = self._nodes.get(nid)
            if e is None:
                e = {"pk": pk.hex(), "alg": alg, "adresy": [], "źródło": source,
                     "pierwszy_kontakt": _now()}
                self._nodes[nid] = e
            elif e.get("pk") != pk.hex():
                raise IdentityError(f"node_id {nid} ma już inny klucz")
            # adres należy do jednego węzła — przenieś go
            if address:
                for other in self._nodes.values():
                    if other is not e and address in (other.get("adresy") or []):
                        other["adresy"].remove(address)
                if address not in e["adresy"]:
                    e["adresy"].append(address)
            e["ostatni_kontakt"] = _now()
            self._save()
        return nid

    def forget(self, target: str) -> bool:
        """Usuń wpis po node_id albo adresie host:port."""
        with _known_lock:
            nid = target if target in self._nodes else None
            if nid is None:
                hit = self.by_address(target)
                nid = hit["node_id"] if hit else None
            if nid is None:
                return False
            del self._nodes[nid]
            self._save()
            return True


# ── decyzje zaufania ────────────────────────────────────────────────────────

TrustPrompt = Callable[[str, str, str], bool]  # (adres, odcisk, node_id) → ufać?


def _flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


def _expected_server() -> str:
    return os.environ.get("CYNOBER_SERVER_PK", "").strip().lower()


def check_server(pk: bytes, address: str, *, own: NodeIdentity,
                 prompt: Optional[TrustPrompt] = None,
                 known: Optional[KnownNodes] = None,
                 expected: Optional[str] = None) -> str:
    """Klient: czy ufamy serwerowi z kluczem `pk` pod `address`. Zwraca źródło zaufania.

    `expected` (pk hex albo node_id) — klucz z profilu / peers.json; bez niego
    CYNOBER_SERVER_PK.
    """
    is_self = hmac.compare_digest(pk, own.pk)
    nid = node_id_of(pk)
    fp = fingerprint(pk)

    # Jawny pin wygrywa także z regułą „to ja”.
    expected = (expected or "").strip().lower() or _expected_server()
    if expected:
        if not (hmac.compare_digest(expected, pk.hex()) or hmac.compare_digest(expected, nid)):
            raise IdentityError(
                f"Klucz serwera {address} niezgodny z profilem / peers.json. "
                f"Odebrany: {fp}. Połączenie odrzucone."
            )
        if is_self:
            return "self"
        (known or KnownNodes()).remember(pk, address=address, source="profil")
        return "profil"
    if is_self:
        return "self"

    known = known or KnownNodes()
    pinned = known.by_address(address) if address else None
    if pinned is not None and pinned["node_id"] != nid:
        raise IdentityError(
            f"Klucz serwera {address} się zmienił.\n"
            f"     Znany:    {fingerprint(bytes.fromhex(pinned['pk']))}  "
            f"({pinned.get('źródło', '?')}, {pinned.get('pierwszy_kontakt', '?')})\n"
            f"     Odebrany: {fp}\n"
            "     Możliwy atak albo reinstalacja serwera. Połączenie odrzucone.\n"
            f"     Jeśli zmiana jest zamierzona: zapomnij {address}"
        )
    if pinned is not None or known.by_node_id(nid) is not None:
        known.remember(pk, address=address, source="tofu")
        return "znany"

    # TOFU
    if _flag("CYNOBER_REQUIRE_PIN"):
        raise IdentityError(
            f"Nieznany serwer {address} ({fp}) i CYNOBER_REQUIRE_PIN=1. "
            "Dodaj server_pk do profilu."
        )
    if prompt is not None:
        accepted = bool(prompt(address, fp, nid))
    else:
        accepted = os.environ.get("CYNOBER_TOFU", "").strip().lower() == "accept"
    if not accepted:
        raise IdentityError(
            f"Nieznany serwer {address} ({fp}). Nie zaufano. "
            "Interaktywnie potwierdź odcisk albo ustaw server_pk w profilu "
            "(CYNOBER_TOFU=accept tylko świadomie)."
        )
    known.remember(pk, address=address, source="tofu")
    return "tofu"


def check_client(pk: bytes, *, own: NodeIdentity,
                 known: Optional[KnownNodes] = None) -> str:
    """Serwer: polityka CYNOBER_CLIENT_AUTH (open|known)."""
    if hmac.compare_digest(pk, own.pk):
        return "self"
    policy = os.environ.get("CYNOBER_CLIENT_AUTH", "open").strip().lower() or "open"
    if policy == "open":
        return "open"
    if policy == "known":
        if (known or KnownNodes()).by_node_id(node_id_of(pk)) is not None:
            return "znany"
        raise IdentityError(
            f"Klient {fingerprint(pk)} nie jest w znanych węzłach (CYNOBER_CLIENT_AUTH=known)"
        )
    raise IdentityError(f"Nieznana polityka CYNOBER_CLIENT_AUTH={policy!r}")


def stdin_prompt(address: str, fp: str, node_id: str) -> bool:
    """TOFU w terminalu."""
    print(f"\n  [Φ-ID] Nieznany serwer {address}")
    print(f"  Odcisk:  {fp}")
    print(f"  node_id: {node_id}")
    try:
        ans = input("  Zaufać? [t/N]: ").strip().lower()
    except (EOFError, OSError):
        return False
    return ans in ("t", "tak", "y", "yes")
