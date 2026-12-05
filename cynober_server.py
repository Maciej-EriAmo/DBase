#!/usr/bin/env python3
"""
cynober_server.py — Bezpieczny Serwer Bazy Danych Cynober DB (v9.0.0)
==========================================================================
Zastępuje serwer HTTP. L0 Carrier = TCP (nakładka; QKD = seed w HSL KDF, paper §6.4).
Protokół: HSS + HSL (+ KPC przy establish/epoch) + KarminQL-RPC + MEDIA/KAFS.

v7.0: każde połączenie RPC dostaje własny Store + KarminEngine (izolacja sesji).
v7.1: trwałe, nazwane światy — WYBIERZ ŚWIAT / UTWÓRZ ŚWIAT (współdzielony stan).
v7.2: auth na światach — ZALOGUJ, role reader/writer/admin, ACL w auth.json.
v7.3: operacje — ZDROWIE, METRYKI SERWERA, kopie zapasowe światów.
v7.4: replikacja — LISTA WĘZŁÓW, PULL/PUSH/SYNC światów między serwerami.
v7.5: profile HSS (proto/standard/production), konfiguracja KARM_HSS_PROFILE.
v7.6: cynober_client.py — oficjalny SDK klienta (jeden protokół).
v7.7: pro — QKD adapter, capability tokens, rotacja epoki, NTT, gossip phi, PyPI.
v7.8: auto-flush światów, utrwalony indeks zapytań, Proca dla COLD.
v7.9: lazy load manifestu, ROZWIJ / WYBIERZ CEL, auto-unfold przy POKAŻ.
v8.0: shardy KAFD per region grafu, replikacja manifest-first.
v8.1: gossip SOUL (bąble+bindings+atomy) nad RPC — BubbleVFS-lite.
v8.2: KPC w HSL (bootstrap/epoch), ZDROWIE l0/kpc, klient session_info + media errors.
v8.2.3: MEDIA LIST "bąbel" — lista bindingów mediów (lore-editor).
v8.2.4: native hydrate, ACL REZONANS/gossip sesji, legacy gate, FETCH MEDIA, MRC kontekst.
v8.2.5: cynober_paths w wheel.
v8.2.6: rola max(świat, *), SYNC/FETCH = global admin, id kopii, media zostają przy ZAPISZ.
v9.0.0: Cynober-Secure-1.3 — klucz Ed25519 węzła, podpisany transkrypt handshake'u, pinning
        serwera po stronie klienta, CYNOBER_CLIENT_AUTH, TOŻSAMOŚĆ WĘZŁA (docs/CYNOBER_IDENTITY.md).
"""

from __future__ import annotations

import os
import re
import socket
import threading
import time

from cynober_ops import (
    OPEN_OPS_QUERIES,
    get_server_metrics,
    is_ops_admin_query,
    is_ops_query,
    is_ops_read_query,
    is_ops_write_query,
    try_ops_command,
    world_from_ops_query,
)
from cynober_gossip import is_gossip_query, try_gossip_command
from cynober_replicate import (
    get_peer_registry,
    is_replicate_admin_query,
    is_replicate_query,
    is_replicate_read_query,
    try_replicate_command,
    world_from_replicate_query,
)

from cynober_world_auth import (
    ROLE_ADMIN,
    ROLE_READER,
    ROLE_WRITER,
    _GRANT_RE,
    _LIST_ACL_WORLD_RE,
    _LOGIN_RE,
    _REVOKE_RE,
    get_auth_store,
    is_read_only_query,
    is_world_admin_command,
)
from cynober_worlds import (
    World,
    default_unfold_radius,
    get_world_registry,
    load_runtime_from_kafd,
    save_runtime_to_kafd,
    validate_world_name,
    create_mazur_runtime,
)

from cynober_rpc import (
    HS_TIMEOUT_SEC,
    SUPPORTED_VERSIONS,
    _node_id,
    decode_request,
    error_result,
    perform_handshake,
    send_encrypted_response,
    send_handshake_error,
)
from cynober_auto_flush import AutoFlushWorker, load_auto_flush_config
from cynober_rate_limit import (
    SessionQueryLimiter,
    ServerRateLimiter,
    load_rate_limit_config,
)
from karmazyn_handshake import _CryptoLayer, _recv_frame

_MUTATING_PREFIXES = (
    "UTRWAL", "WSTRZYKNIJ", "ZAKTUALIZUJ", "USUŃ", "POŁĄCZ", "ROZŁĄCZ",
    "UTWÓRZ", "PRZEMIANUJ", "IMPORT", "EKSPORT", "SCAL", "BEGIN", "COMMIT",
    "ROLLBACK", "TICK", "WCZYTAJ", "ZAPISZ", "UTWÓRZ INDEKS", "USUŃ INDEKS",
    "UTWÓRZ WIDOK", "USUŃ WIDOK", "WYMAGAJ", "USUŃ WYMAGANIE",
)
_WORLD_QUOTED = re.compile(
    r'^(?:UTWÓRZ|USUŃ)\s+ŚWIAT\s+"([^"]+)"$',
    re.IGNORECASE,
)
_WORLD_ATTACH_RE = re.compile(
    r'^WYBIERZ\s+ŚWIAT\s+"([^"]+)"(?:\s+CEL\s+"([^"]+)")?(?:\s+PROMIEŃ\s+(\d+))?$',
    re.IGNORECASE,
)
_UNFOLD_RE = re.compile(
    r'^ROZWIJ\s+"([^"]+)"(?:\s+PROMIEŃ\s+(\d+))?$',
    re.IGNORECASE,
)
_AUTO_UNFOLD_PATTERNS = (
    re.compile(r'^POKAŻ\s+"([^"]+)"', re.IGNORECASE),
    re.compile(r'^WSTRZYKNIJ\b.*\bDO\s+"([^"]+)"', re.IGNORECASE),
    re.compile(r'^UTRWAL\s+"([^"]+)"', re.IGNORECASE),
    re.compile(r'^ZAKTUALIZUJ\b.*\bW\s+"([^"]+)"', re.IGNORECASE),
)


class CynoberFacade:
    """Executor zapytań jednej sesji RPC — efemeryczny lub podłączony do świata."""

    def __init__(self, session_label: str = "", registry=None):
        self.session_label = session_label or "anonymous"
        self._registry = registry or get_world_registry()
        self._auth = get_auth_store(self._registry.base_dir)
        self._auth_user: str | None = None
        self._ephemeral = create_mazur_runtime()
        self._world: World | None = None
        self._lock = threading.Lock()

    @property
    def world_name(self) -> str | None:
        return self._world.name if self._world else None

    def _runtime(self):
        if self._world is not None:
            return self._world.runtime
        return self._ephemeral

    def execute(self, query: str) -> list:
        with self._lock:
            return self._execute_unlocked(query)

    def _execute_unlocked(self, query: str) -> list:
        stripped = query.strip()
        upper = stripped.upper()

        auth_resp = self._try_auth_command(stripped, upper)
        if auth_resp is not None:
            return auth_resp

        ops_resp = self._try_ops_command(stripped, upper)
        if ops_resp is not None:
            return ops_resp

        repl_resp = self._try_replicate_command(stripped, upper)
        if repl_resp is not None:
            return repl_resp

        gossip_resp = self._try_gossip_command(stripped, upper)
        if gossip_resp is not None:
            return gossip_resp

        # MEDIA * — Faza 3 (wymaga media_session na facade z handle_client)
        if upper.startswith("MEDIA "):
            from cynober_media_rpc import try_media_command

            ms = getattr(self, "_media_session", None)
            kafs = bool(getattr(self, "_kafs_enabled", False))
            if ms is None:
                return [{
                    "status": "error",
                    "action": "MEDIA",
                    "message": "Sesja MEDIA niedostępna (wewnętrzny błąd serwera).",
                }]
            media_resp = try_media_command(
                self, stripped, media_session=ms, kafs_enabled=kafs
            )
            if media_resp is not None:
                return media_resp

        deny = self._check_permission(stripped, upper)
        if deny is not None:
            self._auth.audit(
                user=self._auth_user,
                world=self.world_name,
                action="DENY",
                query=stripped,
                allowed=False,
            )
            return deny

        world_resp = self._try_world_command(stripped, upper)
        if world_resp is not None:
            if world_resp[0].get("status") == "ok":
                self._auth.audit(
                    user=self._auth_user,
                    world=self.world_name,
                    action=world_resp[0].get("action", "WORLD"),
                    query=stripped,
                    allowed=True,
                )
            return world_resp

        self._auto_unfold_before_query(stripped)
        rt = self._runtime()
        with rt.lock:
            results = self._execute_on_runtime(rt, stripped, upper)
        if self._world is not None and self._should_mark_dirty(upper, results):
            self._registry.mark_dirty(self._world.name)
        if self._world is not None and results and results[0].get("status") == "ok":
            self._auth.audit(
                user=self._auth_user,
                world=self.world_name,
                action=results[0].get("action", "QUERY"),
                query=stripped,
                allowed=True,
            )
        return results

    def _try_auth_command(self, stripped: str, upper: str) -> list | None:
        m = _LOGIN_RE.match(stripped)
        if m:
            user, token = m.group(1), m.group(2)
            if self._auth.enabled and self._auth.is_login_locked(user):
                rem = int(self._auth.login_lock_remaining(user)) + 1
                self._auth.audit(
                    user=user,
                    world=self.world_name or "*",
                    action="LOGIN_LOCKOUT",
                    query='ZALOGUJ "…" TOKEN "…"',
                    allowed=False,
                )
                return [{
                    "status": "error",
                    "action": "LOGIN_LOCKOUT",
                    "message": f"Zbyt wiele nieudanych logowań — spróbuj za {rem}s.",
                }]
            if self._auth.verify_login(user, token):
                self._auth_user = user
                self._auth.clear_login_failures(user)
                self._auth.audit(
                    user=user,
                    world=self.world_name or "*",
                    action="LOGIN",
                    query='ZALOGUJ "…" TOKEN "…"',
                    allowed=True,
                )
                return [{"status": "ok", "action": "LOGIN", "user": user}]
            if self._auth.enabled:
                self._auth.record_login_failure(user)
            self._auth.audit(
                user=user,
                world=self.world_name or "*",
                action="LOGIN_FAIL",
                query='ZALOGUJ "…" TOKEN "…"',
                allowed=False,
            )
            return [{"status": "error", "message": "Nieprawidłowy użytkownik lub token."}]

        if upper == "WYLOGUJ":
            self._auth_user = None
            return [{"status": "ok", "action": "LOGOUT"}]

        if upper == "KTO JESTEM":
            return [{
                "status": "ok",
                "action": "WHOAMI",
                "user": self._auth_user,
                "world": self.world_name,
                "role": self._auth.role_for(self._auth_user, self.world_name),
                "auth_enabled": self._auth.enabled,
            }]

        m = _GRANT_RE.match(stripped)
        if m:
            target, role, world = m.group(1), m.group(2), m.group(3)
            try:
                world = validate_world_name(world)
                self._auth.grant(self._auth_user or "", target, role, world)
                return [{
                    "status": "ok",
                    "action": "GRANT_ROLE",
                    "user": target,
                    "role": role,
                    "world": world,
                }]
            except (ValueError, PermissionError) as e:
                return [{"status": "error", "message": str(e)}]

        m = _REVOKE_RE.match(stripped)
        if m:
            target, world = m.group(1), m.group(2)
            try:
                world = validate_world_name(world)
                self._auth.revoke(self._auth_user or "", target, world)
                return [{
                    "status": "ok",
                    "action": "REVOKE_ROLE",
                    "user": target,
                    "world": world,
                }]
            except (ValueError, PermissionError) as e:
                return [{"status": "error", "message": str(e)}]

        if upper == "LISTA UPRAWNIEŃ":
            if not self._auth.has_min_role(self._auth_user, "*", ROLE_ADMIN):
                return [{"status": "error", "message": "Wymagana rola admin (globalna)."}]
            return [{
                "status": "ok",
                "action": "LIST_ACL",
                "grants": self._auth.list_acl(),
            }]

        m = _LIST_ACL_WORLD_RE.match(stripped)
        if m:
            world = validate_world_name(m.group(1))
            if not self._auth.has_min_role(self._auth_user, world, ROLE_ADMIN):
                if not self._auth.has_min_role(self._auth_user, "*", ROLE_ADMIN):
                    return [{"status": "error", "message": f"Brak uprawnień admin w świecie '{world}'."}]
            return [{
                "status": "ok",
                "action": "LIST_ACL",
                "world": world,
                "grants": self._auth.list_acl(world),
            }]

        return None

    def _try_ops_command(self, stripped: str, upper: str) -> list | None:
        if not is_ops_query(stripped, upper):
            return None

        deny = self._check_ops_permission(stripped, upper)
        if deny is not None:
            self._auth.audit(
                user=self._auth_user,
                world=world_from_ops_query(stripped),
                action="DENY",
                query=stripped,
                allowed=False,
            )
            return deny

        resp = try_ops_command(
            stripped,
            upper,
            self._registry,
            active_sessions=_session_manager.active_count,
            auth_enabled=self._auth.enabled,
        )
        if resp and resp[0].get("status") == "ok":
            self._auth.audit(
                user=self._auth_user,
                world=world_from_ops_query(stripped),
                action=resp[0].get("action", "OPS"),
                query=stripped,
                allowed=True,
            )
        return resp

    def _try_replicate_command(self, stripped: str, upper: str) -> list | None:
        if not is_replicate_query(stripped, upper):
            return None

        deny = self._check_replicate_permission(stripped, upper)
        if deny is not None:
            self._auth.audit(
                user=self._auth_user,
                world=world_from_replicate_query(stripped),
                action="DENY",
                query=stripped,
                allowed=False,
            )
            return deny

        resp = try_replicate_command(
            stripped,
            upper,
            self._registry,
            get_peer_registry(self._registry.base_dir),
        )
        if resp and resp[0].get("status") == "ok":
            self._auth.audit(
                user=self._auth_user,
                world=world_from_replicate_query(stripped),
                action=resp[0].get("action", "REPLICATE"),
                query=stripped,
                allowed=True,
            )
        return resp

    def _try_gossip_command(self, stripped: str, upper: str) -> list | None:
        if not is_gossip_query(stripped, upper):
            return None

        deny = self._check_gossip_permission(stripped, upper)
        if deny is not None:
            self._auth.audit(
                user=self._auth_user,
                world=self.world_name,
                action="DENY",
                query=stripped,
                allowed=False,
            )
            return deny

        rt = self._runtime()
        api = getattr(getattr(rt, "bridge", None), "engine", None)
        api = getattr(api, "api", None) if api is not None else None
        resp = try_gossip_command(
            stripped,
            store=rt.bridge.store,
            node_id=_node_id(),
            peers=get_peer_registry(self._registry.base_dir),
            api=api,
            world=self.world_name,
        )
        if resp and resp[0].get("status") == "ok" and self._world is not None:
            self._auth.audit(
                user=self._auth_user,
                world=self.world_name,
                action=resp[0].get("action", "GOSSIP"),
                query=stripped,
                allowed=True,
            )
            # IMPORT/SYNC mutują store — oznacz świat do auto-flush
            if not upper.startswith("GOSSIP EKSPORT"):
                self._registry.mark_dirty(self._world.name)
        return resp

    def _check_gossip_permission(self, stripped: str, upper: str) -> list | None:
        """
        GOSSIP podlega ACL gdy auth włączone.
        SYNC/FETCH loguje się do peera tokenem z peers.json — zawsze globalny admin,
        także po wybraniu świata. EXPORT → reader, IMPORT → writer.
        """
        if not self._auth.enabled:
            return None
        if not self._auth_user:
            return [{"status": "error", "message": "Wymagane logowanie: ZALOGUJ \"user\" TOKEN \"...\"."}]

        is_export = upper.startswith("GOSSIP EKSPORT")
        is_sync = upper.startswith("GOSSIP SYNC")
        is_fetch = upper.startswith("GOSSIP FETCH")

        if self._world is None:
            if is_export:
                if self._auth.has_min_role(self._auth_user, "*", ROLE_READER):
                    return None
                return [{
                    "status": "error",
                    "message": "GOSSIP EKSPORT (sesja) wymaga globalnej roli reader.",
                }]
            # IMPORT lokalny: writer*; SYNC/FETCH peer: admin* (tokeny peers.json)
            if is_sync or is_fetch:
                if self._auth.has_min_role(self._auth_user, "*", ROLE_ADMIN):
                    return None
                return [{
                    "status": "error",
                    "message": "GOSSIP SYNC/FETCH (sesja) wymaga globalnej roli admin.",
                }]
            if self._auth.has_min_role(self._auth_user, "*", ROLE_WRITER):
                return None
            return [{
                "status": "error",
                "message": "GOSSIP IMPORT (sesja) wymaga globalnej roli writer.",
            }]

        world = self._world.name
        if is_export:
            if self._auth.has_min_role(self._auth_user, world, ROLE_READER):
                return None
            return [{"status": "error", "message": f"GOSSIP EKSPORT wymaga roli reader w '{world}'."}]

        # SYNC/FETCH używa konta z peers.json — próg nie spada po wejściu w świat.
        if is_sync or is_fetch:
            if self._auth.has_min_role(self._auth_user, "*", ROLE_ADMIN):
                return None
            return [{
                "status": "error",
                "message": "GOSSIP SYNC/FETCH wymaga globalnej roli admin.",
            }]

        if self._auth.has_min_role(self._auth_user, world, ROLE_WRITER):
            return None
        return [{"status": "error", "message": f"GOSSIP IMPORT wymaga roli writer w '{world}'."}]

    def _check_replicate_permission(self, stripped: str, upper: str) -> list | None:
        if not self._auth.enabled:
            return None

        if upper in ("LISTA WĘZŁÓW", "LISTA WĘZŁÓW REZONANS", "LISTA WEZLOW REZONANS"):
            if self._auth_user and self._auth.has_min_role(self._auth_user, "*", ROLE_READER):
                return None
            if not self._auth_user:
                return [{"status": "error", "message": "Wymagane logowanie: ZALOGUJ \"user\" TOKEN \"...\"."}]
            return [{"status": "error", "message": "LISTA WĘZŁÓW wymaga globalnej roli reader."}]

        if is_replicate_admin_query(stripped) and not world_from_replicate_query(stripped):
            if not self._auth_user:
                return [{"status": "error", "message": "Wymagane logowanie."}]
            if not self._auth.has_min_role(self._auth_user, "*", ROLE_ADMIN):
                return [{"status": "error", "message": "Zarządzanie węzłami wymaga globalnej roli admin."}]
            return None

        world = world_from_replicate_query(stripped)
        if world is None:
            return None

        if not self._auth_user:
            return [{"status": "error", "message": "Wymagane logowanie: ZALOGUJ \"user\" TOKEN \"...\"."}]

        if is_replicate_read_query(stripped, upper) and not is_replicate_admin_query(stripped):
            if self._auth.has_min_role(self._auth_user, world, ROLE_READER):
                return None
            return [{"status": "error", "message": f"EKSPORT wymaga roli reader w '{world}'."}]

        if self._auth.has_min_role(self._auth_user, world, ROLE_ADMIN):
            return None
        if is_replicate_admin_query(stripped):
            return [{"status": "error", "message": f"Replikacja wymaga roli admin w '{world}'."}]
        return None

    def _check_ops_permission(self, stripped: str, upper: str) -> list | None:
        if not self._auth.enabled:
            return None
        if upper in OPEN_OPS_QUERIES:
            # ZDROWIE (liveness) i TOŻSAMOŚĆ WĘZŁA (publiczny klucz) — bez logowania
            return None
        if upper == "METRYKI SERWERA":
            if self._auth_user and self._auth.has_min_role(self._auth_user, "*", ROLE_READER):
                return None
            if not self._auth_user:
                return [{"status": "error", "message": "Wymagane logowanie: ZALOGUJ \"user\" TOKEN \"...\"."}]
            return [{"status": "error", "message": "METRYKI SERWERA wymaga globalnej roli reader."}]

        world = world_from_ops_query(stripped)
        if world is None:
            return None

        if not self._auth_user:
            return [{"status": "error", "message": "Wymagane logowanie: ZALOGUJ \"user\" TOKEN \"...\"."}]

        if is_ops_admin_query(stripped):
            if not self._auth.has_min_role(self._auth_user, world, ROLE_ADMIN):
                return [{
                    "status": "error",
                    "message": f"PRZYWRÓĆ ŚWIAT wymaga roli admin w '{world}'.",
                }]
            return None

        if is_ops_write_query(stripped):
            if not self._auth.has_min_role(self._auth_user, world, ROLE_WRITER):
                return [{
                    "status": "error",
                    "message": f"KOPIA ZAPASOWA wymaga roli writer w '{world}'.",
                }]
            return None

        if is_ops_read_query(stripped, upper):
            if not self._auth.has_min_role(self._auth_user, world, ROLE_READER):
                return [{"status": "error", "message": f"Brak dostępu do świata '{world}'."}]
            return None

        return [{"status": "error", "message": f"Brak dostępu do świata '{world}'."}]

    def _check_permission(self, stripped: str, upper: str) -> list | None:
        if is_ops_query(stripped, upper) or is_replicate_query(stripped, upper):
            return None
        if not self._auth.enabled:
            return None

        if upper.startswith("ZALOGUJ") or upper in ("WYLOGUJ", "KTO JESTEM"):
            return None

        if upper.startswith(("WYBIERZ ŚWIAT", "UTWÓRZ ŚWIAT", "USUŃ ŚWIAT")):
            return self._check_world_access_command(stripped, upper)

        if self._world is None:
            if is_world_admin_command(upper):
                return self._check_world_admin_permission(upper)
            return None

        if upper == "ODŁĄCZ ŚWIAT":
            if self._auth.has_min_role(self._auth_user, self._world.name, ROLE_READER):
                return None
            return [{"status": "error", "message": "Brak uprawnień do tego świata."}]

        if is_world_admin_command(upper):
            return self._check_world_admin_permission(upper)

        if is_read_only_query(upper):
            if not self._auth.has_min_role(self._auth_user, self._world.name, ROLE_READER):
                return [{"status": "error", "message": "Brak uprawnień do odczytu tego świata."}]
            return None

        if not self._auth.has_min_role(self._auth_user, self._world.name, ROLE_WRITER):
            return [{"status": "error", "message": "Brak uprawnień do zapisu w tym świecie (wymagana rola writer)."}]
        return None

    def _check_world_access_command(self, stripped: str, upper: str) -> list | None:
        if not self._auth_user:
            return [{"status": "error", "message": "Wymagane logowanie: ZALOGUJ \"user\" TOKEN \"...\"."}]

        if upper.startswith("UTWÓRZ ŚWIAT"):
            if not self._auth.has_min_role(self._auth_user, "*", ROLE_ADMIN):
                return [{"status": "error", "message": "UTWÓRZ ŚWIAT wymaga globalnej roli admin."}]
            return None

        if upper.startswith("USUŃ ŚWIAT"):
            m = _WORLD_QUOTED.match(stripped)
            if m:
                world = validate_world_name(m.group(1))
                if not self._auth.has_min_role(self._auth_user, world, ROLE_ADMIN):
                    return [{"status": "error", "message": f"USUŃ ŚWIAT wymaga roli admin w '{world}'."}]
            return None

        if upper.startswith("WYBIERZ ŚWIAT"):
            # WYBIERZ ma własny wzorzec (opcjonalne CEL / PROMIEŃ) — NIE _WORLD_QUOTED
            # (ten obejmuje tylko UTWÓRZ|USUŃ). Zły regex = całkowity bypass ACL.
            m = _WORLD_ATTACH_RE.match(stripped)
            if not m:
                return [{"status": "error", "message": "Niepoprawna składnia WYBIERZ ŚWIAT."}]
            world = validate_world_name(m.group(1))
            kafd = self._registry.base_dir / f"{world}.kafd"
            if not kafd.is_file():
                if not self._auth.has_min_role(self._auth_user, "*", ROLE_ADMIN):
                    return [{
                        "status": "error",
                        "message": "Tworzenie nowego świata wymaga globalnej roli admin.",
                    }]
            elif not self._auth.has_min_role(self._auth_user, world, ROLE_READER):
                return [{"status": "error", "message": f"Brak dostępu do świata '{world}'."}]
            return None

        return None

    def _check_world_admin_permission(self, upper: str) -> list | None:
        if not self._auth_user:
            return [{"status": "error", "message": "Wymagane logowanie."}]
        if self._world and self._auth.has_min_role(self._auth_user, self._world.name, ROLE_ADMIN):
            return None
        if self._auth.has_min_role(self._auth_user, "*", ROLE_ADMIN):
            return None
        return [{"status": "error", "message": "Wymagana rola admin."}]

    def _try_world_command(self, stripped: str, upper: str) -> list | None:
        if upper == "LISTA ŚWIATÓW":
            worlds = self._registry.list_worlds()
            if self._auth.enabled:
                if not self._auth_user:
                    worlds = []
                else:
                    allowed = self._auth.worlds_for(self._auth_user)
                    if allowed is not None:
                        worlds = [w for w in worlds if w["name"] in allowed]
            return [{
                "status": "ok",
                "action": "LIST_WORLDS",
                "worlds": worlds,
                "worlds_dir": str(self._registry.base_dir),
                "auth_enabled": self._auth.enabled,
            }]

        if upper == "ODŁĄCZ ŚWIAT":
            if self._world is None:
                return [{"status": "error", "message": "Sesja nie jest podłączona do świata."}]
            name = self._world.name
            self._registry.release(name)
            self._world = None
            self._ephemeral = create_mazur_runtime()
            return [{"status": "ok", "action": "DETACH_WORLD", "world": name}]

        if upper == "ZAPISZ ŚWIAT":
            if self._world is None:
                return [{"status": "error", "message": "Brak aktywnego świata (użyj WYBIERZ ŚWIAT)."}]
            try:
                info = self._registry.flush(self._world.name)
                return [{"status": "ok", "action": "SAVE_WORLD", **info}]
            except ValueError as e:
                return [{"status": "error", "message": str(e)}]

        m = _UNFOLD_RE.match(stripped)
        if m:
            if self._world is None:
                return [{"status": "error", "message": "Brak aktywnego świata (użyj WYBIERZ ŚWIAT)."}]
            seed = m.group(1)
            rad = int(m.group(2)) if m.group(2) else None
            try:
                info = self._registry.unfold(self._world.name, [seed], radius=rad)
                return [{"status": "ok", "action": "UNFOLD", **info}]
            except ValueError as e:
                return [{"status": "error", "message": str(e)}]

        m = _WORLD_ATTACH_RE.match(stripped)
        if m:
            name = validate_world_name(m.group(1))
            cel = m.group(2)
            rad = int(m.group(3)) if m.group(3) else None
            try:
                return self._attach_world(
                    name,
                    create_if_missing=True,
                    unfold_seed=cel,
                    unfold_radius=rad,
                )
            except ValueError as e:
                return [{"status": "error", "message": str(e)}]

        m = _WORLD_QUOTED.match(stripped)
        if m:
            name = validate_world_name(m.group(1))
            cmd = upper.split()[0]
            try:
                if cmd == "UTWÓRZ":
                    return self._attach_world(name, create_if_missing=False, force_create=True)
                if cmd == "USUŃ":
                    return self._delete_world(name)
            except ValueError as e:
                return [{"status": "error", "message": str(e)}]

        return None

    def _attach_world(
        self,
        name: str,
        *,
        create_if_missing: bool = False,
        force_create: bool = False,
        unfold_seed: str | None = None,
        unfold_radius: int | None = None,
    ) -> list:
        if self._world is not None:
            if self._world.name == name:
                return [{
                    "status": "ok",
                    "action": "ATTACH_WORLD",
                    "world": name,
                    "already_attached": True,
                }]
            self._registry.release(self._world.name)
            self._world = None

        kafd = self._registry.base_dir / f"{name}.kafd"
        existed_before = kafd.is_file()

        if force_create:
            world = self._registry.create(name)
        else:
            if not existed_before and not create_if_missing:
                return [{
                    "status": "error",
                    "message": f"Świat '{name}' nie istnieje. Użyj UTWÓRZ ŚWIAT lub WYBIERZ z nową nazwą.",
                }]
            world = self._registry.attach(name)
            if not kafd.is_file():
                self._registry.mark_dirty(name)

        self._world = world
        bubbles = len(world.runtime.engine.api._bubble_index)
        out: dict = {
            "status": "ok",
            "action": "ATTACH_WORLD",
            "world": name,
            "bubbles": bubbles,
            # wcześniej: bubbles==0 → created=True nawet dla istniejącego pustego świata
            "created": force_create or not existed_before,
            "folded_atoms": len(world.runtime.folded_atoms),
        }
        if unfold_seed:
            try:
                unfold_info = self._registry.unfold(
                    name, [unfold_seed], radius=unfold_radius
                )
                out.update(unfold_info)
            except ValueError:
                pass
        return [out]

    def _auto_unfold_before_query(self, query: str) -> None:
        if self._world is None:
            return
        stripped = query.strip()
        for pat in _AUTO_UNFOLD_PATTERNS:
            m = pat.match(stripped)
            if m:
                try:
                    self._registry.unfold(
                        self._world.name,
                        [m.group(1)],
                        radius=1,
                    )
                except ValueError:
                    pass
                return

    def _delete_world(self, name: str) -> list:
        if self._world is not None and self._world.name == name:
            self._registry.release(name)
            self._world = None
            self._ephemeral = create_mazur_runtime()
        try:
            self._registry.delete(name)
        except ValueError as e:
            return [{"status": "error", "message": str(e)}]
        return [{"status": "ok", "action": "DELETE_WORLD", "world": name}]

    def _execute_on_runtime(self, rt, query: str, upper: str) -> list:
        bridge = rt.bridge
        if bridge.is_lambda_line(query):
            return [bridge.eval_line(query)]

        if upper == "STATYSTYKI":
            stats = bridge.store.stats()
            return [{"status": "ok", "action": "STATS", "data": {
                "total_atoms": stats["total"],
                "hot": stats["hot"],
                "cold": stats["cold"],
                "reaped": stats["reaped"],
                "bubbles": len(bridge.engine.api._bubble_index),
                "session_label": self.session_label,
                "session_isolated": self._world is None,
                "world": self.world_name,
                "persistent_worlds": self._registry.persistent_count,
                "loaded_worlds": self._registry.loaded_count,
                "active_sessions": _session_manager.active_count,
                "worlds_dir": str(self._registry.base_dir),
                "folded_atoms": len(rt.folded_atoms) if self._world else 0,
                "unfold_radius_default": default_unfold_radius(),
                "auth_enabled": self._auth.enabled,
                "auth_user": self._auth_user,
                "auth_role": self._auth.role_for(self._auth_user, self.world_name),
            }}]

        if upper.startswith("TICK"):
            parts = upper.split()
            n = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 1
            bridge.store.settle(n)
            return [{"status": "ok", "action": "TICK", "cycles": n}]

        # Mazur MRC: kontekst sesji (retention / Λ)
        if upper.startswith("USTAW KONTEKST") or upper.startswith("SET CONTEXT"):
            store = bridge.store
            if not hasattr(store, "set_context"):
                return [{"status": "error", "message": "Store bez Mazur set_context (KARMAZYN_MAZUR=0?)."}]
            m = re.match(
                r'^(?:USTAW\s+KONTEKST|SET\s+CONTEXT)\s+"([^"]+)"$',
                query.strip(),
                re.IGNORECASE,
            )
            if not m:
                return [{
                    "status": "error",
                    "message": 'Składnia: USTAW KONTEKST "atom_id" albo USTAW KONTEKST "Bąbel.Właściwość"',
                }]
            ref = m.group(1).strip()
            atom = store.get_atom(ref) if callable(getattr(store, "get_atom", None)) else None
            if atom is None and "." in ref:
                bname, key = ref.split(".", 1)
                b = bridge.engine.api._bubble_index.get(bname)
                aid = (getattr(b, "bindings", {}) or {}).get(key) if b else None
                atom = store.get_atom(aid) if aid else None
            if atom is None:
                return [{"status": "error", "message": f"Brak atomu/kontekstu „{ref}”."}]
            cid = store.set_context(atom)
            if hasattr(store, "enable_resonance_retention"):
                store.enable_resonance_retention(True)
            return [{"status": "ok", "action": "SET_CONTEXT", "context_id": cid}]

        if upper in ("POKAŻ KONTEKST", "SHOW CONTEXT"):
            store = bridge.store
            cid = getattr(store, "context_id", None)
            return [{"status": "ok", "action": "SHOW_CONTEXT", "context_id": cid}]

        if upper.startswith("ZAPISZ"):
            parts = query.split(maxsplit=1)
            path = parts[1].strip() if len(parts) > 1 else "zrzut_cynober.kafd"
            if self._world is not None and path in ("", "zrzut_cynober.kafd"):
                info = self._registry.flush(self._world.name)
                return [{"status": "ok", "action": "SAVE_WORLD", **info}]
            try:
                saved = save_runtime_to_kafd(bridge, path)
                return [{"status": "ok", "action": "SAVE", "file": path, "saved": saved}]
            except Exception as e:
                return [{"status": "error", "message": f"Błąd zapisu: {e}"}]

        if upper.startswith("WCZYTAJ"):
            parts = query.split(maxsplit=1)
            path = parts[1].strip() if len(parts) > 1 else "zrzut_cynober.kafd"
            try:
                loaded, _ = load_runtime_from_kafd(bridge, path, lazy=False)
                return [{"status": "ok", "action": "LOAD", "file": path, "loaded": loaded}]
            except Exception as e:
                return [{"status": "error", "message": f"Błąd odczytu: {e}"}]

        return bridge.engine.execute(query, strict=False)

    @staticmethod
    def _should_mark_dirty(upper: str, results: list) -> bool:
        if any(r.get("status") == "error" for r in results):
            return False
        if upper.startswith("WYJAŚNIJ") or upper.startswith("EXPLAIN"):
            return False
        if upper.startswith("POKAŻ") or upper.startswith("ZNAJDŹ") or upper.startswith("WYPISZ"):
            return False
        if upper.startswith("POLICZ") or upper == "STATYSTYKI" or upper == "OPISZ BAZĘ":
            return False
        if upper.startswith("SZUKAJ"):
            return False
        for prefix in _MUTATING_PREFIXES:
            if upper.startswith(prefix):
                return True
        for r in results:
            action = r.get("action", "")
            if action and action not in (
                "SHOW", "FIND_WHERE", "PROJECT_WHERE", "SEARCH", "DESCRIBE_DB",
                "EXPLAIN", "STATS", "AGGREGATE_COUNT", "AGGREGATE_SUM",
                "AGGREGATE_AVG", "AGGREGATE_MIN", "AGGREGATE_MAX",
            ):
                if not str(action).startswith("AGGREGATE_"):
                    return True
        return False

    def close(self) -> None:
        if self._world is not None:
            self._registry.release(self._world.name)
            self._world = None


class SessionManager:
    """Rejestr aktywnych sesji RPC — osobny CynoberFacade na połączenie."""

    def __init__(self):
        self._lock = threading.Lock()
        self._active = 0

    def create(self, session_label: str) -> CynoberFacade:
        with self._lock:
            self._active += 1
        return CynoberFacade(session_label=session_label)

    def release(self) -> None:
        with self._lock:
            if self._active > 0:
                self._active -= 1

    @property
    def active_count(self) -> int:
        with self._lock:
            return self._active


_session_manager = SessionManager()
_rate_limiter: ServerRateLimiter | None = None


def _get_rate_limiter() -> ServerRateLimiter:
    global _rate_limiter
    if _rate_limiter is None:
        from cynober_client_config import get_server_config
        _rate_limiter = ServerRateLimiter(load_rate_limit_config(get_server_config()))
    return _rate_limiter


def handle_client(conn: socket.socket, addr, query_limit: SessionQueryLimiter | None = None):
    print(f"[Cynober] Połączenie przychodzące od {addr}")
    crypto = _CryptoLayer()
    tunnel_ready = False
    crypto_mode = "?"
    session_facade: CynoberFacade | None = None
    framed = False
    media_session = None

    try:
        from cynober_media_rpc import (
            MediaSession,
            encode_kafs_data,
            encode_kafs_end,
            encode_kafs_err,
            iter_chunks,
        )
        from cynober_rpc import (
            FRAME_KAFS,
            decrypt_inbound_frame,
            kafs_negotiated,
            send_encrypted_kafs,
        )

        hs_deadline = time.monotonic() + HS_TIMEOUT_SEC
        crypto_mode, local_caps, remote_caps, hsl_link = perform_handshake(
            conn, crypto, is_server=True, deadline=hs_deadline
        )
        tunnel_ready = True
        framed = kafs_negotiated(local_caps, remote_caps)
        media_session = MediaSession()
        session_label = remote_caps.get("session_id") or f"{addr[0]}:{addr[1]}"
        session_facade = _session_manager.create(session_label)
        session_facade._media_session = media_session  # type: ignore[attr-defined]
        session_facade._kafs_enabled = framed  # type: ignore[attr-defined]
        session_facade._hsl_link = hsl_link  # type: ignore[attr-defined]
        get_server_metrics().record_connection()
        psk_note = " [PSK]" if os.environ.get("KARM_PSK") else ""
        hsl_note = " + HSL" if hsl_link else ""
        qkd_note = " + QKD" if hsl_link and hsl_link.qkd_hybrid else ""
        kafs_note = " + KAFS" if framed else ""
        kpc = getattr(hsl_link, "_kpc", None) if hsl_link else None
        kpc_note = f" + KPC(g={kpc.history.gen})" if kpc is not None else ""
        print(f"[Cynober] Tunel zabezpieczony z {addr} ({crypto_mode.upper()}) "
              f"v{remote_caps.get('version')} sesja={session_label}"
              f"{psk_note}{hsl_note}{qkd_note}{kafs_note}{kpc_note} L0=TCP")

        if query_limit is None:
            from cynober_client_config import get_server_config
            query_limit = SessionQueryLimiter(
                load_rate_limit_config(get_server_config())["max_queries_per_minute"]
            )

        while True:
            enc_req = _recv_frame(conn)
            if not enc_req:
                break

            ok, rl_msg = query_limit.allow()
            if not ok:
                print(f"[Cynober] Rate limit zapytań {addr}: {rl_msg}")
                get_server_metrics().record_rate_limit()
                send_encrypted_response(
                    conn, crypto, error_result(rl_msg, action="RATE_LIMIT"),
                    hsl_link, framed=framed,
                )
                # Nie zamykaj stałej sesji — klient może poczekać i pytać dalej
                continue

            # KAFS upload chunk (między PUT START a PUT END)
            try:
                kind, payload = decrypt_inbound_frame(
                    enc_req, crypto, hsl_link, is_request=True
                )
            except Exception as e:
                send_encrypted_response(
                    conn, crypto, error_result(str(e)), hsl_link, framed=framed,
                )
                continue

            if kind == FRAME_KAFS:
                if not framed or media_session is None:
                    send_encrypted_response(
                        conn, crypto,
                        error_result("KAFS nie wynegocjowano", action="KAFS"),
                        hsl_link, framed=framed,
                    )
                    continue
                try:
                    media_session.feed_kafs(payload)
                    # ciche ACK jako pusta RPC ok (klient put nie czyta ACK per chunk —
                    # tylko błąd). Dla prostoty: brak odpowiedzi na DATA;
                    # klient nie czeka. feed_kafs only.
                    # Jeśli błąd — wyślij error RPC.
                except ValueError as e:
                    send_encrypted_response(
                        conn, crypto,
                        error_result(str(e), action="KAFS"),
                        hsl_link, framed=framed,
                    )
                continue

            # RPC
            try:
                # re-wrap: decode_request oczekuje pełnej zaszyfrowanej ramki
                query = decode_request(enc_req, crypto, hsl_link)
                results = session_facade.execute(query)
            except ValueError as e:
                if str(e) == "KAFS_FRAME":
                    # should not reach — handled above
                    continue
                results = error_result(str(e))
            except Exception as e:
                results = error_result(f"Błąd wewnętrzny serwera: {e}", action="SERVER")

            # MEDIA GET stream: wyjmij bajty przed serializacją JSON
            stream_bytes = None
            stream_id = ""
            if results and isinstance(results[0], dict) and results[0].get("_stream_bytes") is not None:
                stream_bytes = results[0].pop("_stream_bytes", None)
                stream_id = str(results[0].get("id") or "")

            get_server_metrics().record_query(results)
            send_encrypted_response(
                conn, crypto, results, hsl_link, framed=framed,
            )

            if stream_bytes is not None and framed:
                try:
                    seq = 0
                    total = len(stream_bytes)
                    for chunk in iter_chunks(stream_bytes):
                        body = encode_kafs_data(stream_id, seq, total, chunk)
                        send_encrypted_kafs(conn, crypto, body, hsl_link)
                        if media_session is not None:
                            media_session.bytes_out += len(chunk)
                        seq += 1
                    send_encrypted_kafs(
                        conn, crypto, encode_kafs_end(stream_id), hsl_link
                    )
                except Exception as e:
                    try:
                        send_encrypted_kafs(
                            conn, crypto,
                            encode_kafs_err(stream_id, str(e)),
                            hsl_link,
                        )
                    except Exception:
                        pass

    except (ConnectionError, EOFError, TimeoutError):
        print(f"[Cynober] Klient {addr} rozłączył się.")
    except RuntimeError as e:
        if "Niezgodna wersja" in str(e):
            send_handshake_error(
                conn, "INCOMPATIBLE_VERSION", str(e),
                expected=list(SUPPORTED_VERSIONS),
            )
        print(f"[Cynober] Odrzucono handshake od {addr}: {e}")
    except Exception as e:
        if tunnel_ready:
            print(f"[Cynober] Błąd tunelu dla {addr}: {e}")
        else:
            print(f"[Cynober] Odrzucono handshake od {addr}: {e}")
    finally:
        if session_facade is not None:
            session_facade.close()
            _session_manager.release()
        conn.close()


def _warn_security_posture(*, host: str, auth_enabled: bool, hss_prof: str) -> None:
    """Ostrzeżenia przy starcie — public bind / brak PSK / toy HSS / legacy."""
    from cynober_rpc import allow_legacy_protocol, allow_simple_crypto, allow_unauth_protocol

    publicish = host in ("0.0.0.0", "::", "") or host not in (
        "127.0.0.1",
        "::1",
        "localhost",
    )
    psk = bool(os.environ.get("KARM_PSK", "").strip())
    secure_boot = os.environ.get("CYNOBER_SECURE_BOOT", "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )
    problems: list[str] = []
    if publicish and not auth_enabled:
        problems.append("auth WYŁĄCZONY przy nie-loopback bind")
    if publicish and not psk:
        problems.append("brak KARM_PSK (tunel zestawi każdy węzeł — PSK to kontrola wstępu do sieci)")
    if (hss_prof or "proto").lower() == "proto" and publicish:
        problems.append("KARM_HSS_PROFILE=proto (toy) — ustaw standard/production")
    if allow_legacy_protocol() and publicish:
        problems.append("legacy 1.0 dozwolone — CYNOBER_ALLOW_LEGACY=0 + MIN_CRYPTO=hss")
    if allow_simple_crypto() and publicish:
        problems.append("simple/XOR w caps — CYNOBER_ALLOW_SIMPLE=0 lub MIN_CRYPTO=hss")
    if allow_unauth_protocol() and publicish:
        problems.append("CYNOBER_ALLOW_UNAUTH=1 — klienci 1.1/1.2 bez tożsamości węzła")
    for msg in problems:
        print(f"  UWAGA BEZPIECZEŃSTWO: {msg}")
    if secure_boot and problems:
        raise SystemExit(
            "CYNOBER_SECURE_BOOT=1: odrzucono start — napraw posture "
            "(auth, KARM_PSK, HSS profile, legacy/simple/unauth)."
        )


def run_server(host='0.0.0.0', port=8080):
    from cynober_client_config import get_server_config
    from cynober_ops import SERVER_VERSION

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((host, port))
    srv.listen(5)
    limiter = _get_rate_limiter()
    rl = limiter.cfg
    registry = get_world_registry()
    worlds_dir = registry.base_dir
    af_cfg = load_auto_flush_config(get_server_config())
    auto_flush = AutoFlushWorker(registry, af_cfg["interval_sec"])
    auto_flush.start()
    print("=" * 60)
    auth = get_auth_store(worlds_dir)
    peers = get_peer_registry(worlds_dir)
    hss_prof = os.environ.get("KARM_HSS_PROFILE", "proto")
    print(f"  Cynober DB SECURE Server v{SERVER_VERSION} działa na porcie {port}")
    print(f"  Profil HSS: {hss_prof}")
    from karmazyn_identity import load_or_create_identity

    me = load_or_create_identity()
    print(f"  [Φ-ID] {me.fingerprint} (node_id {me.node_id}) — Cynober-Secure-1.3")
    print(f"  Polityka klientów: CYNOBER_CLIENT_AUTH="
          f"{os.environ.get('CYNOBER_CLIENT_AUTH', 'open') or 'open'}")
    print("  Nasłuch w standardzie Karmazyn Handshake RPC.")
    print("  Izolacja sesji: osobny executor na każde połączenie TCP.")
    print(f"  Trwałe światy: {worlds_dir}")
    n_peers = len(peers.list_peers())
    if n_peers:
        print(f"  Węzły replikacji: {n_peers} (peers.json)")
    if auth.enabled:
        print(f"  Auth światów: WŁĄCZONE ({auth.path})")
        if auth.load_error:
            print(f"  UWAGA BEZPIECZEŃSTWO: {auth.load_error} — logowanie zamknięte")
    else:
        print("  Auth światów: wyłączone (brak auth.json lub enabled=false)")
    if any(rl.values()):
        print(f"  Rate limit: global={rl['max_concurrent_global']} "
              f"ip={rl['max_connections_per_ip']} "
              f"conn/min={rl['max_new_connections_per_ip_per_min']} "
              f"q/min={rl['max_queries_per_minute']}")
    if auto_flush.enabled:
        print(f"  Auto-flush światów: co {af_cfg['interval_sec']}s (dirty → .kafd)")
    else:
        print("  Auto-flush światów: wyłączony (CYNOBER_AUTO_FLUSH_SEC=0)")
    _warn_security_posture(host=host, auth_enabled=bool(auth.enabled), hss_prof=hss_prof)
    print("=" * 60)

    try:
        while True:
            conn, addr = srv.accept()
            try:
                from cynober_rpc import apply_tcp_keepalive

                apply_tcp_keepalive(conn)
            except Exception:
                pass
            ip = addr[0]
            ok, msg = limiter.acquire_connection(ip)
            if not ok:
                print(f"[Cynober] Odrzucono połączenie {addr}: {msg}")
                conn.close()
                continue

            from cynober_client_config import get_server_config
            rl_cfg = load_rate_limit_config(get_server_config())
            query_limit = SessionQueryLimiter(rl_cfg["max_queries_per_minute"])

            def _serve(connection, address, q_limit):
                try:
                    handle_client(connection, address, q_limit)
                finally:
                    limiter.release_connection(address[0])

            t = threading.Thread(
                target=_serve, args=(conn, addr, query_limit), daemon=True
            )
            t.start()
    except KeyboardInterrupt:
        print("\nZamykanie serwera...")
        auto_flush.stop()
        flushed = auto_flush.flush_now()
        if flushed:
            print(f"[Cynober] Końcowy flush: {len(flushed)} światów")
        srv.close()


def main() -> None:
    import sys
    from cynober_client_config import CONFIG_PATH, resolve_server_bind

    bind_host, port, source = resolve_server_bind(sys.argv[1:])
    if source == "(config)":
        print(f"[Cynober] Konfiguracja serwera ({CONFIG_PATH}) → {bind_host}:{port}")
    run_server(host=bind_host, port=port)


if __name__ == "__main__":
    main()