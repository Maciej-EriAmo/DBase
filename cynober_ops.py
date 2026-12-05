#!/usr/bin/env python3
"""
cynober_ops.py — operacje serwera v9.0.0 (metryki, zdrowie, kopie światów)
"""

from __future__ import annotations

import json
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from cynober_worlds import (
    WorldRegistry,
    _kafd_path,
    _meta_path,
    _proca_dir,
    load_runtime_from_kafd,
    validate_world_name,
)


def _load_meta(path: Path) -> dict:
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}

SERVER_VERSION = "9.0.0"

_BACKUP_WORLD_RE = re.compile(
    r'^KOPIA\s+ZAPASOWA\s+ŚWIATA\s+"([^"]+)"$',
    re.IGNORECASE,
)
_LIST_BACKUPS_RE = re.compile(
    r'^LISTA\s+KOPII\s+ŚWIATA\s+"([^"]+)"$',
    re.IGNORECASE,
)
_RESTORE_RE = re.compile(
    r'^PRZYWRÓĆ\s+ŚWIAT\s+"([^"]+)"\s+Z\s+KOPII\s+"([^"]+)"$',
    re.IGNORECASE,
)
# Id kopii z zegara (20260929T120000Z) i ręczne nazwy katalogu. Bez kropek i separatorów ścieżki.
_BACKUP_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


class ServerMetrics:
    """Licznik zapytań i sesji — thread-safe."""

    def __init__(self):
        self._lock = threading.Lock()
        self._started_at = time.time()
        self.queries_total = 0
        self.queries_ok = 0
        self.queries_error = 0
        self.rate_limited = 0
        self.connections_total = 0
        self._action_counts: Dict[str, int] = {}

    def record_connection(self) -> None:
        with self._lock:
            self.connections_total += 1

    def record_rate_limit(self) -> None:
        with self._lock:
            self.rate_limited += 1

    def record_query(self, results: list) -> None:
        with self._lock:
            self.queries_total += 1
            ok = results and all(r.get("status") != "error" for r in results)
            if ok:
                self.queries_ok += 1
            else:
                self.queries_error += 1
            if results:
                action = results[0].get("action", "QUERY")
                self._action_counts[action] = self._action_counts.get(action, 0) + 1

    def snapshot(
        self,
        *,
        active_sessions: int,
        loaded_worlds: int,
        persistent_worlds: int,
        worlds_dir: str,
        auth_enabled: bool,
    ) -> dict:
        with self._lock:
            uptime = time.time() - self._started_at
            return {
                "server_version": SERVER_VERSION,
                "uptime_sec": round(uptime, 2),
                "queries_total": self.queries_total,
                "queries_ok": self.queries_ok,
                "queries_error": self.queries_error,
                "rate_limited": self.rate_limited,
                "connections_total": self.connections_total,
                "active_sessions": active_sessions,
                "loaded_worlds": loaded_worlds,
                "persistent_worlds": persistent_worlds,
                "worlds_dir": worlds_dir,
                "auth_enabled": auth_enabled,
                "top_actions": dict(
                    sorted(self._action_counts.items(), key=lambda x: -x[1])[:12]
                ),
            }

    def health(self) -> dict:
        with self._lock:
            from karmazyn_hss import hss_use_ntt, resolve_hss_profile
            from karmazyn_qkd import qkd_source_label

            prof = resolve_hss_profile()
            from cynober_rpc import PROTO_VERSION

            kpc_ok = False
            try:
                import karmazyn_key_predict  # noqa: F401

                kpc_ok = True
            except ImportError:
                pass
            return {
                "status": "ok",
                "server_version": SERVER_VERSION,
                "uptime_sec": round(time.time() - self._started_at, 2),
                "protocol": PROTO_VERSION,
                "l0_carrier": "tcp",  # hydraulika; QKD = seed w KDF (HSL §6.4)
                "hss_profile": prof.name,
                "hss_ntt": hss_use_ntt(prof),
                "qkd_source": qkd_source_label(),
                "kpc": kpc_ok,
                "media_kafs": True,
            }


_metrics: Optional[ServerMetrics] = None
_metrics_lock = threading.Lock()


def get_server_metrics() -> ServerMetrics:
    global _metrics
    with _metrics_lock:
        if _metrics is None:
            _metrics = ServerMetrics()
        return _metrics


def reset_server_metrics_for_tests() -> ServerMetrics:
    global _metrics
    with _metrics_lock:
        _metrics = ServerMetrics()
        return _metrics


def backups_root(worlds_dir: Path) -> Path:
    root = worlds_dir / "backups"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _backup_id_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


class WorldBackupManager:
    def __init__(self, registry: WorldRegistry):
        self._registry = registry
        self._root = backups_root(registry.base_dir)

    def create(self, world_name: str) -> dict:
        name = validate_world_name(world_name)
        with self._registry._lock:
            world = self._registry._worlds.get(name)
            if world is not None:
                if world.dirty:
                    self._registry._persist(world)
                    world.dirty = False
        kafd = _kafd_path(self._registry.base_dir, name)
        if not kafd.is_file():
            raise ValueError(f"Świat '{name}' nie ma zapisu na dysku.")
        backup_id = _backup_id_now()
        dest = self._root / name / backup_id
        dest.mkdir(parents=True, exist_ok=False)
        shutil.copy2(kafd, dest / f"{name}.kafd")
        meta = _meta_path(self._registry.base_dir, name)
        if meta.is_file():
            shutil.copy2(meta, dest / f"{name}.meta.json")
        proca_src = self._registry.base_dir / "proca" / name
        if proca_src.is_dir():
            shutil.copytree(proca_src, dest / "proca", dirs_exist_ok=True)
        shards_src = self._registry.base_dir / "shards" / name
        if shards_src.is_dir():
            shutil.copytree(shards_src, dest / "shards", dirs_exist_ok=True)
        manifest = {
            "world": name,
            "backup_id": backup_id,
            "created_at": time.time(),
            "source_kafd": str(kafd),
        }
        (dest / "manifest.json").write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return manifest

    def list_backups(self, world_name: str) -> List[dict]:
        name = validate_world_name(world_name)
        world_dir = self._root / name
        if not world_dir.is_dir():
            return []
        out: List[dict] = []
        for entry in sorted(world_dir.iterdir(), reverse=True):
            if not entry.is_dir():
                continue
            manifest_path = entry / "manifest.json"
            if manifest_path.is_file():
                try:
                    data = json.loads(manifest_path.read_text(encoding="utf-8"))
                    out.append(data)
                    continue
                except (OSError, json.JSONDecodeError):
                    pass
            out.append({
                "world": name,
                "backup_id": entry.name,
                "created_at": entry.stat().st_mtime,
            })
        return out

    def _backup_src(self, name: str, backup_id: str) -> Path:
        bid = backup_id.strip()
        if not _BACKUP_ID_RE.fullmatch(bid):
            raise ValueError(
                "Nieprawidłowy identyfikator kopii "
                "(dozwolone: litery, cyfry, _, -, max 64 znaki)."
            )
        base = (self._root / name).resolve()
        src = (base / bid).resolve()
        if src == base or not src.is_relative_to(base):
            raise ValueError("Identyfikator kopii wychodzi poza katalog kopii.")
        return src

    def restore(self, world_name: str, backup_id: str) -> dict:
        name = validate_world_name(world_name)
        bid = backup_id.strip()
        src = self._backup_src(name, bid)
        if not src.is_dir():
            raise ValueError(f"Kopia '{bid}' nie istnieje dla świata '{name}'.")
        src_kafd = src / f"{name}.kafd"
        if not src_kafd.is_file():
            raise ValueError("Uszkodzona kopia: brak pliku .kafd.")
        with self._registry._lock:
            world = self._registry._worlds.get(name)
            if world is not None and world.refs > 0:
                new_rt = self._registry._create_runtime()
                proca_backup = src / "proca"
                proca_live = _proca_dir(self._registry.base_dir, name)
                if proca_backup.is_dir():
                    shutil.copytree(proca_backup, proca_live, dirs_exist_ok=True)
                shards_backup = src / "shards"
                shards_live = self._registry.base_dir / "shards" / name
                if shards_backup.is_dir():
                    if shards_live.is_dir():
                        shutil.rmtree(shards_live, ignore_errors=True)
                    shutil.copytree(shards_backup, shards_live, dirs_exist_ok=True)
                from cynober_world_shards import atom_shard_paths

                new_rt.kafd_path = src_kafd
                new_rt.proca_dir = proca_live
                new_rt.shard_index = atom_shard_paths(self._registry.base_dir, name)
                load_runtime_from_kafd(
                    new_rt.bridge,
                    src_kafd,
                    proca_dir=proca_live,
                    query_indexes=_load_meta(src / f"{name}.meta.json").get("query_indexes"),
                    lazy=False,
                    shard_paths=new_rt.shard_index,
                )
                with world.runtime.lock:
                    world.runtime = new_rt
                world.dirty = True
                self._registry._persist(world)
                world.dirty = False
            else:
                shutil.copy2(src_kafd, _kafd_path(self._registry.base_dir, name))
                src_meta = src / f"{name}.meta.json"
                if src_meta.is_file():
                    shutil.copy2(src_meta, _meta_path(self._registry.base_dir, name))
                proca_backup = src / "proca"
                if proca_backup.is_dir():
                    shutil.copytree(
                        proca_backup,
                        _proca_dir(self._registry.base_dir, name),
                        dirs_exist_ok=True,
                    )
                shards_backup = src / "shards"
                shards_live = self._registry.base_dir / "shards" / name
                if shards_backup.is_dir():
                    if shards_live.is_dir():
                        shutil.rmtree(shards_live, ignore_errors=True)
                    shutil.copytree(shards_backup, shards_live, dirs_exist_ok=True)
                if world is not None:
                    self._registry._worlds.pop(name, None)
        return {"world": name, "backup_id": bid, "restored": True}


def try_ops_command(
    stripped: str,
    upper: str,
    registry: WorldRegistry,
    *,
    active_sessions: int,
    auth_enabled: bool,
) -> Optional[list]:
    metrics = get_server_metrics()

    if upper == "ZDROWIE":
        return [{"status": "ok", "action": "HEALTH", "data": metrics.health()}]

    if upper in NODE_IDENTITY_QUERIES:
        # Publiczne: to samo widzi każdy klient w fazie auth handshake'u 1.3.
        from karmazyn_identity import ALG_ED25519, load_or_create_identity

        me = load_or_create_identity()
        return [{
            "status": "ok",
            "action": "NODE_IDENTITY",
            "data": {
                "node_id": me.node_id,
                "fingerprint": me.fingerprint,
                "pk": me.pk.hex(),
                "alg": ALG_ED25519,
                "alias": me.alias or None,
            },
        }]

    if upper == "METRYKI SERWERA":
        return [{
            "status": "ok",
            "action": "SERVER_METRICS",
            "data": metrics.snapshot(
                active_sessions=active_sessions,
                loaded_worlds=registry.loaded_count,
                persistent_worlds=registry.persistent_count,
                worlds_dir=str(registry.base_dir),
                auth_enabled=auth_enabled,
            ),
        }]

    mgr = WorldBackupManager(registry)

    m = _BACKUP_WORLD_RE.match(stripped)
    if m:
        try:
            info = mgr.create(m.group(1))
            return [{"status": "ok", "action": "BACKUP_WORLD", **info}]
        except (ValueError, OSError) as e:
            return [{"status": "error", "message": str(e)}]

    m = _LIST_BACKUPS_RE.match(stripped)
    if m:
        backups = mgr.list_backups(m.group(1))
        return [{
            "status": "ok",
            "action": "LIST_BACKUPS",
            "world": validate_world_name(m.group(1)),
            "backups": backups,
        }]

    m = _RESTORE_RE.match(stripped)
    if m:
        try:
            info = mgr.restore(m.group(1), m.group(2))
            return [{"status": "ok", "action": "RESTORE_WORLD", **info}]
        except (ValueError, OSError) as e:
            return [{"status": "error", "message": str(e)}]

    return None


NODE_IDENTITY_QUERIES = ("TOŻSAMOŚĆ WĘZŁA", "TOZSAMOSC WEZLA")
OPEN_OPS_QUERIES = ("ZDROWIE",) + NODE_IDENTITY_QUERIES


def is_ops_query(stripped: str, upper: str) -> bool:
    return (
        upper in ("ZDROWIE", "METRYKI SERWERA") + NODE_IDENTITY_QUERIES
        or bool(_BACKUP_WORLD_RE.match(stripped))
        or bool(_LIST_BACKUPS_RE.match(stripped))
        or bool(_RESTORE_RE.match(stripped))
    )


def is_ops_read_query(stripped: str, upper: str) -> bool:
    return upper in ("ZDROWIE", "METRYKI SERWERA") + NODE_IDENTITY_QUERIES or bool(
        _LIST_BACKUPS_RE.match(stripped)
    )


def is_ops_admin_query(stripped: str) -> bool:
    return bool(_RESTORE_RE.match(stripped))


def is_ops_write_query(stripped: str) -> bool:
    return bool(_BACKUP_WORLD_RE.match(stripped))


def world_from_ops_query(stripped: str) -> Optional[str]:
    for pat in (_BACKUP_WORLD_RE, _LIST_BACKUPS_RE, _RESTORE_RE):
        m = pat.match(stripped)
        if m:
            return validate_world_name(m.group(1))
    return None