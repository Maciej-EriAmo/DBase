# Cynober DB — Podręcznik Użytkownika i Składnia KarminQL (v9.0.0)

Cynober DB to relacyjno-grafowa baza danych na termodynamicznym rdzeniu **KarmazynOS**, z transportem **Cynober-Secure-1.3** i warstwą **HSL** (Holographic Session Links). Trzy autorskie elementy — silnik, baza, protokół — opierają się na jednej zasadzie: **struktura wynika z rezonansu stanu sesji**, a nie z zewnętrznych etykiet (adres, certyfikat, ACL).

**Numeracja:** `9.0.0` = wersja **pakietu / serwera** (`pyproject.toml`, `SERVER_VERSION`).  
**Cynober-Secure-1.3** = wersja **protokołu wire** (nie mylić z 9.x). Klient 8.x (1.2) nie połączy się z serwerem 9.x.  
**Tożsamość węzła i podpisany handshake:** [`docs/CYNOBER_IDENTITY.md`](docs/CYNOBER_IDENTITY.md).  
**Bezpieczeństwo tunelu (env, ACL, HSL1, scrypt):** [`docs/SECURITY_CONNECTION.md`](docs/SECURITY_CONNECTION.md).

| Komponent | Wersja | Plik |
|-----------|--------|------|
| KarminQL (silnik zapytań) | v6.9 | `cynober_query_engine.py` |
| Most pandas | — | `cynober_pandas_bridge.py` |
| Klient CLI | v1.8.0 | `Cynober_db.py` |
| Serwer / pakiet | **9.0.0** | `cynober_server.py` / `cynober_ops.SERVER_VERSION` / `pyproject.toml` |
| Klient SDK | **9.0.0** | `cynober_client.py` (`session_info`, `put_media`, reconnect) |
| Protokół transportu | Cynober-Secure-1.3 | `cynober_rpc.py`, `karmazyn_identity.py` |
| HSL (sesje sieciowe) | HSL-1.1 + KPC + **HSL1** AEAD | `karmazyn_hsl.py`, `karmazyn_key_predict.py` |
| Mazur Crystal | LorentzBridge + MRC | `mazur_crystal/` · `docs/MAZUR_CRYSTAL.md` |
| Predykcja interferencji | — | `karmazyn_qpredict.py` (EriAmo J, fidelity) |
| Handshake / szyfrowanie | KSH-1.2 | `karmazyn_handshake.py` |
| Ring-LWE (HSS KEM) | v2.5 profiles | `karmazyn_hss.py` |
| Jądro KarmazynOS | v1.1.0 | `karmazyn_kernel.py` / `karmazyn_substrate.py` |
| Specyfikacja HSL (paper) | v1.1.0 | `HSL_Paper_v1_1_0_EN.md` · L0/KPC: `docs/SESSION_L0_KPC.md` |
| GameStore (adapter aplikacyjny) | — | `game_store.py` |

---

## 1. Architektura

```
┌─────────────────┐     L0 = TCP :8080      ┌──────────────────┐
│  Cynober_db.py  │ ◄──────────────────────► │ cynober_server.py│
│  cynober_client │   Cynober-Secure-1.3     │  (serwer RPC)    │
│  lore-editor    │   (Carrier wymienny)     │  v9.0.0          │
└────────┬────────┘                          └────────┬─────────┘
         │                                            │
         │  HSS/ECDH → podpisy → QKD-slot? → HSL+KPC  │
         │  → RPC+AAD (+ KAFS media)                  │
         │  (dziś TCP; QKD = seed w KDF, paper §6.4)  │
         │                                            │
         └──────────────────┬─────────────────────────┘
                            ▼
                   ┌─────────────────┐
                   │  KarminEngine   │  KarminQL v6.9
                   └────────┬────────┘
                            ▼
                   ┌─────────────────┐
                   │ karmazyn_kernel │  atomy, bąble, T, reach-GC
                   └─────────────────┘
```

**Start (Windows / PATH):** preferuj `python -m cynober_server` jeśli `cynober-server` nie jest rozpoznawane.

### Jedna zasada — trzy warstwy

| Poziom | Komponent | Zasada rezonansu |
|--------|-----------|------------------|
| Pamięć | **KarmazynOS** | Dane „żyją” termodynamicznie; nieosiągalne zimne atomy znikają (reach-GC). |
| Zapytania | **Cynober / KarminQL** | Operacje na bąblach i grafie w tym samym modelu co jądro — nie na zewnętrznym schemacie SQL. |
| Sieć | **HSL** | Warstwa sesji **post-quantum oriented** (Φ², PrismMask, QKD-seed): bez właściwego stanu pakiet nie daje sensownego JSON — kolaps do szumu (GCM). Uzupełnia HSS (Ring-LWE KEM), nie zastępuje go. |

### Warstwy

* **Klient** (`Cynober_db.py`) — interaktywna powłoka z tabelami i opcjonalnymi wykresami (`WYKRES` + plotly).
* **Serwer** (`cynober_server.py`) — nasłuch TCP na porcie **8080** (domyślnie `0.0.0.0`). Każde zapytanie to ramka JSON `{"query": "..."}` w tunelu HSL.
* **RPC** (`cynober_rpc.py`) — negocjacja wersji, anty-replay, handshake, faza HSL, kodeki ramek.
* **HSL** (`karmazyn_hsl.py`) — tożsamość Φ², PrismMask, AAD, slot `KARM_QKD_SEED`; w praktyce **warstwa sesji post-kwantowej** (wiązanie kluczy HSS z kontekstem węzła i opcjonalnym źródłem QKD).
* **Silnik zapytań** (`cynober_query_engine.py`) — parser i executor KarminQL.
* **Jądro** (`karmazyn_kernel.py` → `karmazyn_substrate.py` → `karmazyn_atom.py`) — atomy z temperaturą, bąble, reach-GC.
* **Trwałość** (`karmazyn_store.py`, `karmazyn_kafd.py`, `karmazyn_cipher.py`) — `.kafd` v2.1 + dziennik KAFS + koperta KAFX. Klatki termiczne: `karmazyn_thermal.py`. Spec: [`docs/KAFD.md`](docs/KAFD.md).
* **GameStore** (`game_store.py`) — cienki adapter nad KarminQL/RPC: NPC, questy, wyszukiwanie pamięci, termodynamika.

> **Uwaga:** Serwer **nie** udostępnia HTTP ani ODBC. **Jeden protokół łączności:** TCP + Cynober-Secure-1.3 (HSS + podpis węzła + HSL + RPC). Integracja zespołu = klienty na tym samym wire (CLI, SDK, bindingi), nie równoległy REST.

### Izolacja sesji (v7.0) i trwałe światy (v7.1)

**Tryb domyślny (sandbox):** każde połączenie TCP dostaje **własny** efemeryczny `Store` + `KarminEngine`. Dane jednego klienta nie są widoczne dla innego. Po rozłączeniu stan jest zwalniany.

**Tryb świata (v7.1):** po `WYBIERZ ŚWIAT "nazwa"` sesja dołącza do **współdzielonego**, **trwałego** stanu zapisanego na dysku (`~/.cynober_worlds/nazwa.kafd`). Wiele klientów może pracować na tym samym świecie; po reconnect dane nadal są dostępne.

| Polecenie | Opis |
|-----------|------|
| `LISTA ŚWIATÓW` | Katalog światów (dysk + załadowane) |
| `UTWÓRZ ŚWIAT "nazwa"` | Nowy pusty świat (błąd gdy istnieje) |
| `WYBIERZ ŚWIAT "nazwa"` | Dołącz do świata (tworzy pusty, jeśli brak na dysku) |
| `ODŁĄCZ ŚWIAT` | Powrót do efemerycznego sandboxa |
| `ZAPISZ ŚWIAT` | Wymuszenie zapisu aktywnego świata |
| `USUŃ ŚWIAT "nazwa"` | Usuwa pliki świata (gdy brak aktywnych sesji) |

Katalog światów: zmienna `CYNOBER_WORLDS_DIR` lub domyślnie `~/.cynober_worlds/`.

**Layout dysku (v8.0, sharding włączony):**

```
~/.cynober_worlds/
  nazwa.kafd                  # manifest: nagłówki wszystkich atomów + bąble + payload HOT
  nazwa.meta.json             # query_indexes, user_indexes, shard_index, folded_atoms
  shards/nazwa/
    index.json                # regiony grafu rel:* → lista bąbli, atomów, plik
    region_0.kafd             # payload atomów COLD przypisanych do regionu
  proca/nazwa/*.pfld          # współdzielone payloady COLD (deduplikacja Proca)
  backups/nazwa/{id}/         # kopia: .kafd + .meta.json + shards/ + proca/
  peers.json                  # rejestr węzłów replikacji
```

### Persystencja i indeksy (v7.8)

| Element | Opis |
|---------|------|
| Auto-flush | Co 60s zapisuje światy z flagą `dirty` (`CYNOBER_AUTO_FLUSH_SEC`, domyślnie 60) |
| `query_indexes` | `inv_index` / `atom_index` utrwalone w `.meta.json` — szybsze `ZNAJDŹ` po restarcie |
| Proca COLD | Payloady nie-HOT mogą być deduplikowane w `proca/<świat>/` (współdzielone między atomami) |
| `ZAPISZ ŚWIAT` | Wymusza natychmiastowy zapis; przy rozłączeniu sesji dirty świat też jest zapisywany |

### Lazy load i ROZWIJ (v7.9)

Przy `WYBIERZ ŚWIAT` (gdy `CYNOBER_LAZY_LOAD=1`, domyślnie włączone) serwer wczytuje **manifest** — nagłówki wszystkich atomów, pełny payload tylko dla HOT i `__bubble__`. Atomy COLD są **zwinięte** w RAM (bez `data`).

| Polecenie | Opis |
|-----------|------|
| `ROZWIJ "bąbel" PROMIEŃ N` | Dociąga payload zwiniętych atomów w bąblu i sąsiedztwie grafu `rel:*` (domyślnie N=2) |
| `WYBIERZ ŚWIAT "w" CEL "bąbel" PROMIEŃ N` | Dołącza do świata i od razu rozwija region wokół celu |
| Auto-unfold | `POKAŻ`, `WSTRZYKNIJ DO`, `UTRWAL`, `ZAKTUALIZUJ W` automatycznie rozwijają potrzebne atomy |

Zmienne: `CYNOBER_LAZY_LOAD` (1/0), `CYNOBER_UNFOLD_RADIUS` (domyślnie 2).

`GameStore`: `select_world(name, cel=…, promien=…)`, `unfold(bubble, promien=…)`.

### Shardy per region grafu (v8.0)

Spójny składnik grafu relacji (`rel:*`) = **region** → osobny plik `region_<n>.kafd`. Manifest `{świat}.kafd` trzyma nagłówki i payload HOT; ciężkie COLD lądują w shardach.

| Zmienna | Efekt |
|---------|-------|
| `CYNOBER_SHARDED` | `1` (domyślnie) — zapis manifest + shardy; `0` — jeden monolityczny `.kafd` |

Przy lazy load atomy COLD ze shardów są zwijane; `ROZWIJ` czyta z właściwego pliku wg `shard_index` w meta.

### Auth na światach (v7.2)

Plik `{worlds_dir}/auth.json` z `"enabled": true` włącza kontrolę dostępu. Bez pliku lub z `enabled: false` — zachowanie jak v7.1 (otwarte światy).

| Polecenie | Opis |
|-----------|------|
| `ZALOGUJ "user" TOKEN "sekret"` | Logowanie sesji |
| `WYLOGUJ` | Wylogowanie |
| `KTO JESTEM` | user, world, role, auth_enabled |
| `NADAJ "user" ROLĘ "writer" W ŚWIECIE "nazwa"` | Nadanie roli (admin) |
| `ODEBIERZ "user" Z ŚWIATA "nazwa"` | Odebranie dostępu (admin) |
| `LISTA UPRAWNIEŃ` | Wszystkie ACL (admin globalny) |
| `LISTA UPRAWNIEŃ ŚWIATA "nazwa"` | ACL jednego świata |

**Role:** `reader` (odczyt), `writer` (+ zapis), `admin` (+ zarządzanie światem i ACL).

**ACL:** sekcja `"acl"` w `auth.json` — klucz `"*"` = rola globalna, klucz nazwy świata = rola na tym świecie. Obowiązuje wyższa z tych dwóch. Grant na `"*"` pokazuje wszystkie światy na `LISTA ŚWIATÓW`. Plik `auth.json`, który jest, ale nie daje się odczytać, zamyka logowanie.

Audyt: `{worlds_dir}/audit.log` (JSON lines) — zapis przy operacjach na świecie.

`STATYSTYKI` zwraca m.in. `session_isolated`, `world`, `auth_user`, `auth_role`, `auth_enabled`, `persistent_worlds`, `worlds_dir`.

### Operacje serwera (v7.3)

Metryki i kopie zapasowe trwałych światów. Kopie trafiają do `{worlds_dir}/backups/{świat}/{backup_id}/`.

| Polecenie | Opis | Auth (gdy włączone) |
|-----------|------|---------------------|
| `ZDROWIE` | Status serwera, wersja, uptime | publiczne |
| `METRYKI SERWERA` | Liczniki zapytań, sesji, światów, top_actions | globalny reader, gdy auth włączone |
| `KOPIA ZAPASOWA ŚWIATA "nazwa"` | Snapshot `.kafd` + meta + `shards/` + `proca/` | writer+ w świecie |
| `LISTA KOPII ŚWIATA "nazwa"` | Katalog kopii | reader+ w świecie |
| `PRZYWRÓĆ ŚWIAT "nazwa" Z KOPII "id"` | Przywrócenie z kopii | admin w świecie |

Id kopii: pierwszy znak to litera lub cyfra, dalej litery, cyfry, `_` i `-`, najwyżej 64 znaki. Plik zostaje w `backups/{świat}/`.

`GameStore`: `health()`, `server_metrics()`, `backup_world()`, `list_backups()`, `restore_world()`.

Przykład seedu świata CRPG: `python examples/crpg_world_setup.py --world dungeon --create-world`

### Replikacja światów (v7.4 + manifest-first v8.0)

Synchronizacja trwałych światów między serwerami Cynober (ten sam tunel HSS+HSL). Rejestr węzłów: `{worlds_dir}/peers.json`.

| Polecenie | Opis | Auth (gdy włączone) |
|-----------|------|---------------------|
| `LISTA WĘZŁÓW` | Katalog peerów | globalny reader+ |
| `LISTA WĘZŁÓW REZONANS` | Ranking peerów Lorentz \(R\) (label/energy; \(R\) ∉ KDF) | globalny reader+ |
| `DODAJ WĘZEŁ "n" HOST "h" PORT 8080` | Rejestracja węzła | globalny admin |
| `… ETYKIETA "role" ENERGIA 1.2` | Opcjonalnie label/energy pod AUTO/`@` | globalny admin |
| `USUŃ WĘZEŁ "n"` | Usunięcie węzła | globalny admin |
| `PULL ŚWIAT "w" Z "peer"` | Manifest-first: manifest + meta, potem shardy | admin w świecie |
| `PUSH ŚWIAT "w" DO "peer"` | Pełny export (manifest + shardy) na węzeł | admin w świecie |
| `SYNC ŚWIAT "w" Z "peer"` | Sync wg `modified_at` (nowszy wygrywa) | admin w świecie |
| `EKSPORT ŚWIATA "w"` | Pełny export (monolit lub manifest + wszystkie shardy) | reader+ |
| `EKSPORT MANIFEST ŚWIATA "w"` | Tylko manifest + meta + indeks shardów | reader+ |
| `EKSPORT SHARD ŚWIATA "w" REGION "region_0"` | Pojedynczy plik regionu | reader+ |
| `IMPORT ŚWIATA "w" DANE "…"` | Import pełnego payloadu | admin |
| `IMPORT SHARD ŚWIATA "w" REGION "region_0" DANE "…"` | Import jednego sharda | admin |
| `PULL SHARD ŚWIATA "w" Z "peer" REGION "region_0"` | Pobranie sharda z węzła | admin w świecie |

**Manifest-first (v8.0):** `PULL ŚWIAT` najpierw pobiera manifest i `index.json`, następnie każdy `region_<n>.kafd` osobno — mniejszy pierwszy transfer, shardy na żądanie. `EKSPORT ŚWIATA` nadal zwraca komplet (kompatybilność z v7.4).

Opcjonalnie przy dodawaniu węzła: `UŻYTKOWNIK "repl" TOKEN "sekret"` — logowanie przy połączeniu replikacji.
Opcjonalnie rezonans: `ETYKIETA "scout" ENERGIA 0.8` (aliasy `LABEL` / `ENERGY`) — zapis w `peers.json`.
Wybór peera bez nazwy: `PULL/SYNC … Z "@"` / `"AUTO"` / `"REZONANS"` (HSL Faza 6). Env lokalne: `KARM_PEER_LABEL`, `KARM_PEER_ENERGY`.

Duże media po GOSSIP SOUL (`media_ref`):
- `GOSSIP FETCH MEDIA "atom_id" Z "peer"` — jeden blob (MEDIA GET/KAFS)
- `GOSSIP FETCH MEDIA Z "peer"` — wszystkie lokalne atomy z `media_ref` bez `data`
- albo `PULL ŚWIAT` + `sync_missing_media`

Mazur / MRC (gdy `KARMAZYN_MAZUR=1`): `USTAW KONTEKST "atom_id"` lub `"Bąbel.Właściwość"`; `POKAŻ KONTEKST`; `TICK` karmi MRC.

Bezpieczeństwo tunelu (produkcja):
- `CYNOBER_MIN_CRYPTO=hss` + `CYNOBER_ALLOW_LEGACY=0` + `CYNOBER_ALLOW_SIMPLE=0`
- `KARM_PSK=…`, `KARM_HSS_PROFILE=standard|production`, auth.json `enabled`
- `CYNOBER_SECURE_BOOT=1` — odmawia startu przy złej posture na public bind
- HSL Faza 2: ramki `hsl_link`/`hsl_cap` szyfrowane (`HSL1`); auth tokeny = scrypt (+ lockout ZALOGUJ)
- Publish: `.\scripts\publish_pypi.ps1` (wymaga `TWINE_PASSWORD` / `.pypirc`)

`GameStore`: `list_peers()`, `add_peer()`, `pull_world()`, `push_world()`, `sync_world()`.

### Gossip PHI / SOUL (v7.7 + v8.1)

Lżejsza synchronizacja **aktywnego Store** (sandbox lub wybranego świata) po tym samym RPC — bez pełnego exportu `.kafd`.

| Polecenie | Opis |
|-----------|------|
| `GOSSIP EKSPORT PHI` | Snapshot atomów (id, S, E, T) → base64 |
| `GOSSIP IMPORT PHI DANE "…"` | Merge: wyższe T wygrywa; **id zachowane** |
| `GOSSIP SYNC PHI Z "peer"` | Export PHI z węzła `peers.json` + import lokalnie |
| `GOSSIP EKSPORT SOUL` | **v8.1:** atomy + bąble + bindings (+ meta `v` / `data`) |
| `GOSSIP IMPORT SOUL DANE "…"` | Merge SOUL (atomy + bąble w `_bubble_index`) |
| `GOSSIP SYNC SOUL Z "peer"` | Sync SOUL z peerem |

**PHI** = temperatura/tożsamość atomów. **SOUL** = BubbleVFS-lite (graf bąbli). Pełne pliki `.soul` / Proca COLD — kolejny krok.

Gdy auth jest włączone: `EKSPORT` wymaga reader, `IMPORT` wymaga writer, `SYNC` i `FETCH` wymagają globalnego admina (logowanie do peera idzie kontem z `peers.json`).

**SOUL a multimedia (Faza 0):** domyślnie `data_b64` tylko dla payloadów **≤ 64 KiB**. Większe atomy dostają `media_ref` (`size`, `mime`, `cas`) zamiast base64 — duże media nie puchną gossip. Jawne pełne bloby: `serialize_soul(..., include_blobs=True)`.

### Multimedia lokalne (Faza 0 — `karmazyn_media`)

Plik / bajty → atom `S="media"` + bind w bąblu → `.kafd` → z powrotem. **Bez HTTP, bez sieci KAFS** (KAFS w tunelu = Faza 3).

```python
from karmazyn_kernel import Store, attach_file, get_bytes, export_to_path
from karmazyn_media import save_store, load_store

store = Store(thermal=True)
ref = attach_file(store, "Anna", "portret", "anna.png")  # MIME z rozszerzenia
data, mime = get_bytes(store, ref.atom_id)
save_store(store, "swiat.kafd")

store2 = Store(thermal=True)
load_store(store2, "swiat.kafd")          # + restore bąbli z atomów __bubble__
export_to_path(store2, ref.atom_id, "out.png")
```

API: `attach_bytes`, `attach_file`, `get_bytes`, `export_to_path`, `list_bindings`, `sync_bubble_record`, `restore_bubbles`.

**Duże media lokalnie (Faza 4):** powyżej `stream_threshold` (domyślnie 8 MiB) lub `force_stream=True` → head `S=media` (`_stream`, `v.segments`) + atomy `S=media_seg`. Odczyt: `get_bytes` (reassemble) / `iter_bytes` / `pipe_to` po segmentach. Head **nie** trzyma monolit `data`.

**Podgląd / płótno atomów (Faza 5, model Luneta):**  
- `karmazyn_media_canvas` — PNG/GIF/klatki wideo jako **atomy na płótnie**; `ThermalFramePump` grzeje tylko **widoczne**; `pump()` → zbiór **dirty** (maluj tylko zmiany).  
- `open_preview` domyślnie otwiera płótno; audio → zewnętrzny player.  
- API: `MediaAtomCanvas`, `open_atom_canvas_window`, `open_preview`.

**Odtwarzacz / demo (sprawdzenie zdjęcia i „filmu”):**

```bat
python -m karmazyn_media_canvas demo
python -m karmazyn_media_canvas play sciezka\do\foto.png
python -m karmazyn_media_canvas play anim.gif
python -m karmazyn_media_canvas play film.mp4
python -m karmazyn_media play foto.png
python -m karmazyn_media_canvas play foto.png --dry-run
python -m unittest tests.test_media_canvas_player -v
```

`demo` = okno ze **zdjęciem + GIF + sekwencją klatek** (tanie wideo bez mpv).

**MP4 inkrementalnie (domyślnie):** nie ładuje 180 PNG — `imageio` czyta **następną klatkę** gdy atom jest gorący (`pip install imageio imageio-ffmpeg`).  
Plan dekoderów substratu: `docs/PLAN_DEKODERY_SUBSTRAT.md`.

**Replikacja mediów (Faza 6):** manifest EKSPORT zawiera `media_index` (id/mime/size/cas, bez blobów). `pull_world` woła `sync_missing_media` (KAFS `get_media` braków).

```python
ref = attach_bytes(store, "Film", "klip", big, mime="video/mp4",
                   force_stream=True, segment_size=1024*1024)
assert is_stream_atom(store.get_atom(ref.atom_id))
data, mime = get_bytes(store, ref.atom_id)
```

**Podgląd lokalny (Faza 2):** `pipe_to`, `materialize_temp`, `open_with_system`, `try_external_player`, `open_media` — bez HTTP.

```python
from karmazyn_media import pipe_to, open_media
# pipe_to(store, atom_id, sys.stdout.buffer)  # | mpv -
ok, msg, path = open_media(store, atom_id)     # system / mpv / ffplay
```

```bash
python -m karmazyn_media extract swiat.kafd a0 out.png
python -m karmazyn_media list swiat.kafd
python -m karmazyn_media list swiat.kafd Anna
python -m karmazyn_media open swiat.kafd a0
python -m karmazyn_media pipe swiat.kafd a0 | mpv -
```

Plan: `docs/PLAN_MULTIMEDIA_WDROZENIE.md`.

### Multimedia w sieci — KAFS over RPC (Faza 3)

Negocjacja w caps handshake: `features` zawiera `kafs-stream`, `media:put`, `media:stream`.  
**RPC** zostaje legacy (zlib JSON, bez prefiksu). **Dane mediów** = ramki z bajtem `0x02` (KAFS) po odszyfrowaniu.

```text
MEDIA PUT START "id" MIME "image/png" SIZE n [BĄBEL "Anna" JAKO "portret"]
  → klient: KAFS DATA chunks (≤ 1 MiB)
MEDIA PUT END "id"

MEDIA GET "id" [OFFSET n] [LIMIT m]
  → RPC meta + KAFS DATA… + END

MEDIA STAT "id"
```

```python
from cynober_client import connect

with connect("127.0.0.1", 8080) as c:
    assert c.kafs_enabled
    c.put_media("pic1", open("a.png", "rb").read(), mime="image/png",
                bubble="Anna", binding="portret")
    data, mime, meta = c.get_media("pic1")
    print(mime, len(data), c.media_stat("pic1"))
```

Bez `kafs-stream`: PUT odrzucony; GET małych plików (≤ 64 KiB) może wrócić `data_b64`.

`ZAPISZ ŚWIAT` zostawia atom medium pod id z `MEDIA GET` oraz segmenty, które wskazuje żywy nagłówek strumienia. `BĄBEL … JAKO …` wpina wiązanie w indeks zapytań.

### Klient SDK (v9.0.0)

Oficjalny klient Python — ten sam tunel HSS+HSL+RPC co CLI, bez HTTP.

```python
from cynober_client import connect, CynoberClient

with connect() as c:                    # aktywny profil ~/.karmazyn_client.json
    print(c.query_line("ZDROWIE"))

c = connect(profile="zespol")           # nazwany profil
c = connect("192.168.1.42", 8080)       # host + port
```

| API | Opis |
|-----|------|
| `connect(host, port)` / `connect(profile=…)` | Handshake + profil z JSON |
| `CynoberClient.query(text)` | Pełna odpowiedź RPC (`results`, `status`) |
| `CynoberClient.query_line(text)` | Ostatni wiersz z `results` |
| Context manager | `with connect() as c:` — auto `close()` |
| `get_media` / `put_media` | KAFS. Urwany strumień zamyka tunel. Czysty `KAFS ERR` zostawia go otwarty |
| `get_media_resilient` | Jedno wstanie: login, ten sam świat, powtórka tego jednego pobrania |
| `CynoberClient(server_pk=…, trust_prompt=…)` | 1.3: oczekiwany klucz serwera (pk hex / node_id) i pytanie TOFU `(adres, odcisk, node_id) → bool`; bez nich nieznany serwer = odmowa (`CYNOBER_TOFU=accept` tylko świadomie) |
| `session_info()` | m.in. `authenticated`, `server_fingerprint`, `trust_source` (`self` / `profil` / `znany` / `tofu`) |

Martwy socket przed wysłaniem ramki otwiera się od nowa, jeden raz. Po wysłaniu timeout zamyka tunel i nie powtarza polecenia. `close()` czyści tryb tunelu. `with` na już otwartej sesji nie robi drugiego handshake.

Szybki test zespołu: `python examples/team_connect.py` (lub `--profile nazwa`).

Profil w `~/.karmazyn_client.json` może zawierać `hss_profile` (jak sekcja `server`) — ustawiane w `cynober_konfigurator.py`. `GameStore.connect_rpc()` korzysta z tego samego klienta.

---

## 2. Szybki start

### Instalacja z PyPI

```bash
pip install -U "cynober-db>=9.0.0"   # serwer i klienci razem: Cynober-Secure-1.3
python -m cynober_server        # serwer (gdy Scripts nie ma PATH)
python -m Cynober_db            # klient CLI
```

Skróty po dodaniu `Scripts` do PATH: `cynober-server`, `cynober-cli`, `cynober-konfigurator`.

### Uruchomienie serwera

```bash
python cynober_server.py
# lub: python -m cynober_server
```

Serwer nasłuchuje na porcie 8080. Zatrzymanie: `Ctrl+C`.

### Uruchomienie klienta

W drugim terminalu:

```bash
python Cynober_db.py
```

Domyślny adres: `127.0.0.1:8080`. Po nawiązaniu tunelu pojawi się prompt `Cynober>`.

Przykładowy komunikat po połączeniu:

```
  [Φ-ID] Serwer k1:7f3a-91c2-0e5b-44d1-a8f0 (tofu)
Tunel zabezpieczony (HSS + HSL) — protokół Cynober-Secure-1.3.
```

Przy pierwszym połączeniu z nieznanym serwerem CLI pokazuje odcisk i pyta `Zaufać? [t/N]`; odpowiedź „t” przypina klucz w `znane_wezly.json`.

Z opcjonalnym PSK i seedem QKD:

```
Tunel zabezpieczony (HSS + PSK + HSL + QKD) — protokół Cynober-Secure-1.3.
```

### Konfigurator (klient + serwer)

Interaktywny kreator — profile klienta **i** sekcja serwera w jednym pliku:

```bash
python cynober_konfigurator.py
```

Zapisuje `~/.karmazyn_client.json`:

| Sekcja | Zawartość |
|--------|-----------|
| `profiles` | Profile klienta (host, port, PSK, QKD) |
| `server` | `bind_host`, `port`, PSK, QKD dla `cynober_server.py` |

**Serwer (na PC):** opcje 6–10 — edycja `bind 0.0.0.0`, limity rate-limit, IP LAN, uruchomienie, **firewall Windows** (`scripts/cynober_firewall_windows.ps1`).

**Klient (Termux / lokalnie):** opcje 1–5 — profil z IP z opcji 8, test, uruchomienie CLI.

```bash
python cynober_server.py              # wczytuje sekcję server z JSON
python cynober_server.py 0.0.0.0 8080   # nadpisuje argv

python Cynober_db.py                  # aktywny profil klienta
python Cynober_db.py --profile termux
python Cynober_db.py 192.168.1.42 8080
```

Zmienne środowiskowe (gdy brak argv): `CYNOBER_SERVER_BIND` / `CYNOBER_SERVER_PORT` (serwer), `CYNOBER_HOST` / `CYNOBER_PORT` (klient).

### Telefon (Termux) → komputer (serwer)

Typowy układ: **serwer na PC**, **klient na telefonie** w tym samym Wi‑Fi.

| Co | Telefon | Komputer |
|----|---------|----------|
| Rola | `Cynober_db.py` / konfigurator | `cynober_server.py` |
| `~/.karmazyn_node_id` | własny | własny — **różne OK** |
| `~/.karmazyn_phi2` | własny | własny — **różne OK** |
| `KARM_PSK` / `KARM_QKD_SEED` | identyczne | identyczne — **jeśli używasz** |
| Adres w profilu | IP komputera w LAN | nasłuch `0.0.0.0:8080` |

**Krok 1 — PC (serwer)**

```powershell
# Windows: zezwól na port 8080 (jednorazowo)
New-NetFirewallRule -DisplayName "Cynober" -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow

cd C:\Users\drwis\DBase
python cynober_konfigurator.py
# 7 → serwer: bind 0.0.0.0, port 8080, KARM_PSK (opcjonalnie)
# 8 → adres IP LAN do wpisania w Termux
# 9 → uruchom serwer
```

**Krok 2 — Termux (klient)**

```bash
pkg install python numpy
cd ~/DBase    # skopiowany projekt (git / scp / zip)

python cynober_konfigurator.py
# 2 → nowy profil: host=192.168.1.42, port=8080, PSK jak na PC
# 4 → test połączenia
# 5 → uruchom klienta
```

Bez konfiguratora:

```bash
export KARM_PSK="haslo-sieci"
python Cynober_db.py 192.168.1.42 8080
```

**Poza domem (internet):** użyj VPN (np. Tailscale) — w profilu wpisz IP VPN komputera (`100.x.x.x`), nie publiczne IP routera bez zabezpieczeń. Minimum: `KARM_PSK` + VPN.

**Typowe błędy**

| Objaw | Rozwiązanie |
|-------|-------------|
| Timeout | Zły IP, firewall PC, telefon w innym Wi‑Fi |
| `rozjazd seeda QKD` | Ten sam `KARM_QKD_SEED` na obu stronach |
| `różnica zegarów` | Włącz automatyczny czas (NTP) na telefonie |
| `rozjazd trybu QKD` | QKD seed tylko na jednej stronie |

### Bezpośrednie użycie silnika (bez sieci)

```python
import karmazyn_kernel as kernel
from cynober_query_engine import KarminEngine

store = kernel.Store(thermal=True)
engine = KarminEngine(store)
results = engine.execute('UTRWAL "Test"\nWSTRZYKNIJ "X" = 1 DO "Test"')
```

**Jądro v1.1.0 — publiczna powierzchnia `Store` (bez `Store.reg`):**

| API | Rola |
|-----|------|
| `atoms()` / `get_atom` / `has_atom` / `delete_atom` / `heat` | Odczyt i usuwanie atomów (reach-safe) |
| `snapshot_atoms()` / `restore_atoms(...)` | Snapshot / rollback rejestru (transakcje) |
| `tick()` / `settle(n)` | Stygnięcie + reach-GC; zagnieżdżony `tick` = no-op |
| `stats()` | m.in. `retained_tomb` (alias `archived`), `reaped` |

**Eventy ticka** (`Store(tick_event_mode=...)`):

| Tryb | Emisja |
|------|--------|
| `"both"` (domyślne) | `tick` per atom **oraz** jeden `tick_batch` (okres przejściowy) |
| `"batch"` | tylko `tick_batch` `{atoms, reaped, retained}` |
| `"per_atom"` | tylko `emit("tick", atom)` (słuchacze progowe) |

Prawo GC: temperatura mówi *kiedy*, osiągalność mówi *czy* — zimny+nieosiągalny → vacuum; zimny+osiągalny → retencja TOMB. Nie wołaj `reg.tick()` + `reg.gc()` na silniku ze scope'ami (P6).

### Praca analityczna (pandas)

Most `cynober_pandas_bridge.read_karmin()` wykonuje zapytanie i zwraca `pandas.DataFrame` — przydatne w pipeline'ach analitycznych i raportach.

```bash
python examples/analyst_demo.py
```

```python
import karmazyn_kernel as kernel
from cynober_query_engine import KarminEngine
from cynober_pandas_bridge import read_karmin

engine = KarminEngine(kernel.Store(thermal=True))
engine.execute('UTRWAL "Zam" ...')  # dane startowe
df = read_karmin(engine, 'WYPISZ "BĄBEL", "Qty" GDZIE "Qty" > 0')
```

### Pamięć gry (GameStore)

`game_store.py` opakowuje KarminQL w API pod gry i prototypy narracyjne. Dwa backendy:

| Backend | Użycie |
|---------|--------|
| `connect_local()` | Testy, dev bez serwera (in-process `KarminEngine`) |
| `connect_rpc(host, port, world=…)` | RPC; opcjonalnie `WYBIERZ ŚWIAT` przy połączeniu (v7.1) |

```bash
python cynober_server.py                              # terminal 1
python examples/game_memory_demo.py                     # sandbox RPC (efemeryczny)
python examples/game_memory_demo.py --world rivendell --create-world  # trwały świat
python examples/game_memory_demo.py --local           # bez serwera
python examples/game_memory_demo.py --host IP --port 8080
```

Główne metody `GameStore`:

| Metoda | Opis |
|--------|------|
| `seed_demo_world()` | NPC, gracz, quest, relacje, JSON w cechach |
| `find_npcs()` / `find_players()` | Filtrowanie po roli |
| `npc_stats_table()` | Projekcja JSON (`JSON_WARTOŚĆ`) |
| `quest_givers(quest)` | Graf: `ZNAJDŹ POŁĄCZONE JAKO …` |
| `search_memory(query)` | Tekst narracji: `ZNAJDŹ` + `ILIKE` na `Pamięć` / `Opis` / `Tytuł` |
| `search_resonance(query)` | HRR: `SZUKAJ` — najlepiej na krótkich etykietach atomów (`Klucz`) |
| `excite(bubble, energy)` | `WZBUDŹ` — podbija temperaturę atomów |
| `tick(cycles)` | Cykle termodynamiczne (serwer: `TICK`; lokalnie: emulacja w `LocalBackend`) |
| `list_worlds()` / `select_world(cel=, promien=)` / `detach_world()` | Światy v7.1; lazy unfold przy `cel` (v7.9) |
| `unfold(bubble, promien=)` | `ROZWIJ` — dociągnięcie payloadu ze shardów (v7.9/v8.0) |
| `health()` / `server_metrics()` | Zdrowie i metryki serwera (v7.3) |
| `backup_world()` / `list_backups()` / `restore_world()` | Kopie zapasowe światów (v7.3) |
| `list_peers()` / `add_peer()` / `pull_world()` / `push_world()` / `sync_world()` | Replikacja (v7.4) |
| `stats()` | `STATYSTYKI` (`world`, `session_isolated`, `session_label`) |

Przykład integracji w aplikacji:

```python
from game_store import connect_rpc, connect_local

store = connect_rpc("127.0.0.1", 8080, world="rivendell", create_world=True)
try:
    store.seed_demo_world()
    print(store.find_npcs())           # ['Gandalf']
    print(store.search_memory("smok")) # ['Gandalf', 'Quest_Smok']
finally:
    store.close()
```

> **Uwaga:** `search_memory()` szuka w tekście cech (ILIKE). `search_resonance()` używa HRR na `E` atomu — dobrze działa na krótkich etykietach, słabiej na długich opisach narracyjnych.

---

## 3. Protokół Cynober-Secure-1.3 (tożsamość węzła + HSL)

Logika negocjacji: `cynober_rpc.py`; tożsamość węzła i pinning: `karmazyn_identity.py`; kryptografia: `karmazyn_handshake.py`, `karmazyn_hss.py`; warstwa HSL: `karmazyn_hsl.py`. Pełna specyfikacja 1.3: [`docs/CYNOBER_IDENTITY.md`](docs/CYNOBER_IDENTITY.md).

### Stos post-quantum oriented (jeden transport)

Cynober **nie** dokłada osobnego TLS/HTTP obok tunelu — bezpieczeństwo jest w jednym łańcuchu:

| Warstwa | Plik | Rola |
|---------|------|------|
| **HSS** | `karmazyn_hss.py` | Handshake **post-kwantowy** (Ring-LWE KEM, domyślnie N=15 prototyp) |
| **Tożsamość** | `karmazyn_identity.py` | Klucz Ed25519 węzła; obie strony podpisują transkrypt handshake'u, klient przypina klucz serwera |
| **HSL** | `karmazyn_hsl.py` | **Sesja post-kwantowa** — Φ², PrismMask, epoka, AAD; opcjonalna hybryda QKD w KDF |
| **RPC** | `cynober_rpc.py` | KarminQL w ramkach AES-GCM z kluczem pochodzącym z HSL |

HSL to nie „certyfikat X.509”, lecz **rezonans sesji**: bez poprawnego Φ² / seeda / kontekstu odszyfrowanie kończy się błędem. HSL nie dowodzi jednak, **kim** jest druga strona — w 1.2 węzeł, który zrobił dwa osobne KEM-y (MITM), przechodził HSL. Od 1.3 tożsamość daje podpis kluczem węzła nad transkryptem (bez PKI: klucz przypięty w profilu albo przy pierwszym kontakcie), a HSL wiąże z nią kontekst sesji.

### Fazy połączenia

1. **Powitanie (capabilities)** — wymiana JSON:
   ```json
   {
     "version": "Cynober-Secure-1.3",
     "crypto": ["hss", "ecdh", "simple"],
     "hsl": "HSL-1.1",
     "auth": ["ed25519"],
     "ts": 1738848000.0,
     "session_id": "a1b2c3d4e5f67890"
   }
   ```
   Od 1.3 caps nie niosą `node_id` — tożsamość idzie podpisana i zaszyfrowana w fazie 3.
2. **Negocjacja klucza** — wybór najsilniejszego wspólnego trybu (priorytet: **hss → ecdh → simple**).
3. **Uwierzytelnienie (1.3)** — serwer, potem klient wysyłają `AUT1 ‖ AES-GCM({type: auth, role, alg, pk, node_id, sig})`. `sig` = Ed25519 nad skrótem transkryptu (surowe ramki caps i KEM obu stron), `node_id` = skrót klucza publicznego. Klient sprawdza podpis i przypina klucz serwera (profil `server_pk` / `znane_wezly.json` / pytanie TOFU), serwer stosuje `CYNOBER_CLIENT_AUTH` (`open` / `known`). Klucz sesji = HKDF(sól z `KARM_PSK`, sekret KEM, transkrypt + oba podpisy). Zmiana dowolnej ramki (np. wycięcie `hss` z caps) = brak tunelu.
4. **HSL link (1.2+)** — wymiana `commit(Φ²)` + potwierdzenie rezonansu (`link_cap`):
   ```json
   {"type": "hsl_link", "version": "HSL-1.1", "epoch": 12345,
    "node_id": "node_…", "commit": "<hex 32 B>", "qkd_fp": "<opcjonalnie>"}
   ```
   Następnie obie strony wysyłają `{"type": "hsl_cap", "cap": "<HMAC>"}`. Brak rezonansu → `RuntimeError`, tunel zamknięty.
5. **RPC** — `zlib` → AES-256-GCM z kluczem z PrismMask i AAD (`req` / `resp`) → ramka 4-bajtowa (length prefix).

Odpowiedź serwera: `{"results": [...]}`. Błędy transportu: `{"error": {"code": "...", "message": "..."}}`.

#### HSL — łańcuch kluczy (skrót)

```
Φ² (per węzeł)     →  commit = SHA256(Φ² ‖ link_nonce)
KEM + PSK? + podpisany transkrypt  →  shared_key (k_session)
KARM_QKD_SEED?     →  link_seed = HKDF(k_QKD ‖ shared_key)
PrismMask          →  s_target = HKDF(link_seed, commit_A, commit_B, epoch, task, prisms)
Ramka RPC          →  frame_key = HKDF(s_target, AAD)
KPC (bootstrap / rotacja epoki) → exact ratchet + tor |Ψ⟩ (fidelity); nie per-frame
```

Domyślny kontekst PrismMask dla Cynober: `task=cynober-rpc`, `prisms=["karminql"]`.

#### L0 Carrier vs sesja (TCP dziś → docelowo QKD)

**Dziś (opis połączenia, które robisz w CLI / lore `--rpc`):**

```text
L0 = TCP :8080
  → powitanie + HSS KEM (główne źródło shared_key na klasycznym kanale)
  → opc. PSK / KARM_QKD_SEED (symulacja slotu QKD)
  → HSL (Φ², epoch, PrismMask, KPC) → RPC / KAFS
```

`session_info()` i log serwera raportują `l0_carrier: "tcp"`. To jest **nakładka na TCP** (Carrier), nie ontologia łącza.

**Gdy L0 zostanie zmienione na docelowe (sieć kwantowa / QKD — HSL Paper §6.4):**

| Co się **zmieni** | Co **zostanie** (klient i lore bez przepisania) |
|-------------------|--------------------------------------------------|
| Źródło seeda łącza: link QKD → \(k_{\mathrm{QKD}}\) (IT-secure), adapter zamiast (lub obok) HSS-KEM na TCP | Fazy **HSL** (commit Φ², `hsl_cap`, epoch, PrismMask, AAD) |
| HSS KEM na TCP schodzi na drugi plan / opcjonalny fallback klasyczny | **KarminQL-RPC**, MEDIA/KAFS, światy, auth, gossip |
| `l0_carrier` w ZDROWIE / diagnostyce → np. `qkd` (lub hybryda) | API: `connect()`, `query()`, `put_media()`, lore `--rpc` |
| Weryfikacja `qkd_fp` w `hsl_link` staje się regułą produkcyjną (rozjazd seeda = brak tunelu) | **KPC** (bootstrap/epoch) i kontrakt ciągłości |
| Metropolitalny hardware QKD (Berlin / Paderborn itd.) zamiast env `KARM_QKD_SEED` | Semantyka bąbla / Surface — nie zależy od TCP |

```text
Docelowo:
  L0 ≈ QKD link  →  k_QKD  →  ten sam slot KDF (hybrid_link_seed)
       (+ opc. klasyczny kanał tylko do bitów RPC, jeśli nadal potrzebny)
  → HSL + KPC  →  RPC  (identyczne zapytania, ten sam lore-editor --rpc)
```

**Dla pisarza / operatora:** nie zmieniasz KarminQL ani panelu lore — zmieniasz **skąd bierze się zaufany seed sesji**. Dziś seed = HSS po TCP (+ opc. seed z env); docelowo seed = **pole / łącze kwantowe**, a HSL dalej robi tożsamość, sesję i aplikację.

L0 jest **wymienne** (A6). Pełny opis: [`docs/SESSION_L0_KPC.md`](docs/SESSION_L0_KPC.md) · HSL Paper §1.5 / §6.4.

Env KPC: `KARM_KPC_SOFT_GATE` (domyślnie off), `KARM_KPC_SOFT_THETA` (ε=1−F; domyślnie 0.08 ⇔ F≥0.92). Soft **nie** wchodzi do KDF klucza wire.

### Tryby kryptograficzne

| Tryb | Mechanizm | Kiedy |
|------|-----------|-------|
| **hss** | Ring-LWE KEM (domyślnie N=15, Q=256 — prototyp) + AES-256-GCM | Domyślny, gdy `numpy` + `karmazyn_hss.py` |
| **ecdh** | X25519 + HKDF + AES-256-GCM | Gdy brak HSS, jest `cryptography` |
| **simple** | PBKDF2 + XOR/SHAKE | Fallback dev; klient legacy 1.0 |

#### Ring-LWE KEM (HSS) — skrót techniczny

* Macierz publiczna **A** (symetryczna, deterministyczna z seedu protokołu).
* Inicjator: `pk_a = A·sk_a`, responder: `pk_b = A·sk_b`.
* Wspólny klucz z kwantyzacji iloczynu skalarnego `sk_b·pk_a` (hint w `ack`).
* Inicjator weryfikuje `sk_a·pk_b` w tolerancji rekonsyliacji (ochrona MITM).

**Profile HSS (v2.5).** Parametry kraty LPR — [HSS Paper v2.5.0 PL](https://github.com/Maciej-EriAmo/holonOs/blob/main/HSS_Paper_v2.5.0_PL.md). Wybór: `KARM_HSS_PROFILE` (obie strony muszą mieć ten sam profil; negocjacja w handshake pole `hss_profile`).

| Profil | N | Q | Zastosowanie |
|--------|---|---|--------------|
| `proto` (domyślny) | 15 | 256 | Termux / dev, kompatybilność wsteczna |
| `standard` | 128 | 3329 | Zespół / LAN (modulus jak Kyber) |
| `production` | 512 | 12289 | Serwer zespołowy, wysoka siła |

Warstwy HSL, Cynober-RPC i KarminQL bez zmian — skaluje się wyłącznie KEM. Przy `production` rozważ NTT (paper §2.3); obecna implementacja używa macierzy symetrycznej A (prototyp kompatybilny z handshake).

### Anty-replay (1.1+)

* **`ts`** — różnica zegarów ≤ 300 s (jak KSH-1.2).
* **`session_id`** — jednorazowy identyfikator sesji (pamięć RAM serwera/klienta).
* Klient **1.0** (legacy) nie wysyła pełnych caps — anty-replay jest pomijany.
* Wersje **1.1** i **1.2** wymagają `ts` + `session_id`.

### Hasło sieci (PSK)

```bash
# Windows PowerShell — oba procesy MUSZĄ mieć to samo hasło
$env:KARM_PSK = "twoje-haslo-sieci"
python cynober_server.py
# drugi terminal:
$env:KARM_PSK = "twoje-haslo-sieci"
python Cynober_db.py
```

Klient wyświetli: `Tunel zabezpieczony (HSS + PSK + HSL)`.

### Hybryda QKD + HSL (`KARM_QKD_SEED`)

Slot na seed z sieci kwantowej (paper HSL §6.4). **Dziś:** symulacja przez zmienną środowiskową; **przyszłość:** ten sam punkt w KDF, inne źródło (daemon QKD z testbedu metropolitalnego).

```powershell
# Obie strony — identyczny seed (jak PSK)
$env:KARM_QKD_SEED = "twoj-wspolny-seed-symulujacy-splatanie"
python cynober_server.py
# drugi terminal:
$env:KARM_QKD_SEED = "twoj-wspolny-seed-symulujacy-splatanie"
python Cynober_db.py
```

Łańcuch KDF:

```
link_seed = HKDF(k_QKD ‖ klucz_handshake)   # gdy KARM_QKD_SEED ustawiony
s_target  = HKDF(link_seed, commit_A, commit_B, epoch, task, prisms)
```

Klient wyświetli: `Tunel zabezpieczony (HSS + HSL + QKD)`. Rozjazd seeda między stronami → błąd rezonansu przy `hsl_link` (pole `qkd_fp`).

**Przyszła podmiana (bez zmiany protokołu):** `load_qkd_seed()` w `karmazyn_hsl.py` czyta z adaptera QKD zamiast ze zmiennej — reszta HSL bez zmian.

### Zmienne środowiskowe

| Zmienna | Efekt |
|---------|-------|
| `KARM_PSK` | Miesza hasło sieci w klucz sesji (obie strony) |
| `KARM_QKD_SEED` | Seed hybrydowy QKD+HSL (hex 64 zn. lub hasło→SHA-256); obie strony muszą być identyczne |
| `KARM_PHI2` | Nadpisuje trwałą tożsamość węzła Φ² (domyślnie `~/.karmazyn_phi2`) |
| `KARM_HSL_EPOCH_SEC` | Długość epoki HSL w sekundach (domyślnie 3600) |
| `KARM_HSS_PROFILE` | Profil Ring-LWE KEM: `proto` (N=15), `standard` (N=128), `production` (N=512) |
| `CYNOBER_HOST` / `CYNOBER_PORT` | Adres serwera — klient (gdy brak profilu / argv) |
| `CYNOBER_SERVER_BIND` / `CYNOBER_SERVER_PORT` | Nasłuch serwera (gdy brak sekcji server / argv) |
| `CYNOBER_MAX_CONCURRENT` | Max równoczesnych połączeń (nadpisuje config) |
| `CYNOBER_MAX_CONN_PER_IP` | Max połączeń z jednego IP |
| `CYNOBER_MAX_CONN_RATE` | Max nowych połączeń/IP na minutę |
| `CYNOBER_MAX_QUERIES_PER_MIN` | Max zapytań RPC na sesję na minutę |
| `CYNOBER_MIN_CRYPTO=ecdh` | Odrzuć tryb `simple` w negocjacji |
| `CYNOBER_FORCE_CRYPTO=hss` | Wymuś konkretny tryb (debug/testy) |
| `CYNOBER_WORLDS_DIR` | Katalog trwałych światów (domyślnie `~/.cynober_worlds`) |
| `CYNOBER_LAZY_LOAD` | `1` — manifest przy `WYBIERZ ŚWIAT`; `0` — pełny load |
| `CYNOBER_UNFOLD_RADIUS` | Domyślny promień `ROZWIJ` w grafie relacji (domyślnie 2) |
| `CYNOBER_SHARDED` | `1` — zapis manifest + shardy; `0` — jeden plik `.kafd` |
| `CYNOBER_AUTO_FLUSH_SEC` | Okres auto-flush dirty światów w sekundach (domyślnie 60) |

### Kompatybilność wsteczna

| Klient | Serwer | Tryb |
|--------|--------|------|
| 1.2 | 1.2 | hss + HSL (+ opcjonalnie QKD) |
| 1.1 | 1.2 | hss / ecdh / simple, bez HSL |
| 1.0 | 1.2 | simple |
| * | — | Odrzucenie przy złej wersji |

### Bezpieczeństwo — co chroni, a co nie

**Chronione:**

* Treść zapytań KarminQL — **stos post-quantum oriented**: HSS (Ring-LWE KEM) + klucze ramek HSL (Φ², PrismMask, AAD) + opcjonalna hybryda QKD.
* Fałszywy kontekst (zła epoka, zły seed QKD, sfałszowany `link_cap`) — brak rezonansu, odrzucenie ramki.
* Replay handshake — `session_id` + okno `ts` (1.1/1.2).
* Konta na światach (v7.2) — `auth.json`, role reader/writer/admin, audyt (osobna warstwa od PSK sieci).

**Nie chronione (świadome ograniczenia prototypu):**

* **Metadane TCP** — port :8080, rozmiar pakietów, timing (podsłuch widzi ruch, nie KarminQL).
* Brak klasycznego PKI (X.509 / TLS) — **świadomy wybór jednego protokołu**; zaufanie z HSL + PSK/QKD, nie z CA. Wzmocnienie w v7.5 (profile, N=256).
* PSK/QKD to hasło **sieci**; konta użytkowników wymagają `auth.json` (opcjonalne).
* **DoS** — częściowa ochrona: rate limit połączeń i zapytań (sekcja `server.rate_limit`); flood TCP nadal możliwy przy wielu IP.
* Sandbox bez świata — po rozłączeniu dane znikają; trwałe światy (`WYBIERZ ŚWIAT`) przetrwają na dysku.
* Zrzuty `.kafd` — **KAFX AES-256-GCM**, klucz HKDF per świat (master węzła: `CYNOBER_MASTER_KEY` albo `{data_home}/master.key`). To nie jest hasło logowania KarminQL. Stary XOR-Phi tylko przy odczycie legacy. `KARMAZYN_KAFD_PLAIN=1` wyłącza kopertę. Spec: [`docs/KAFD.md`](docs/KAFD.md).
* HSS w tej wersji domyślnie ma **N=15** (prototyp); można podnieść N/Q w `karmazyn_hss.py` bez zmiany protokołu — obecna wartość nie jest równoważna pełnemu Kyber-256.

---

## 4. Zależności

### Wymagane (stdlib)

Python 3.10+ — rdzeń i KarminQL działają **bez pip**.

### Opcjonalne

| Pakiet | Po co |
|--------|-------|
| `numpy` | **HSS Ring-LWE KEM**, HRR, rezonans (`SZUKAJ`), Proca |
| `cryptography` | **ECDH/X25519** (fallback) + AES-GCM w tunelu |
| `plotly`, `pandas` | Komenda `WYKRES` w kliencie CLI |

Instalacja opcjonalnych pakietów:

```bash
pip install -r requirements.txt
```

---

## 5. Polecenia serwera (poza KarminQL)

Dostępne tylko przez tunel (klient lub RPC), obsługiwane w `cynober_server.py`:

| Polecenie | Opis |
|-----------|------|
| `STATYSTYKI` | Atomy, bąble; `world`, `session_isolated`, `persistent_worlds`, `worlds_dir` |
| `LISTA ŚWIATÓW` | Katalog trwałych światów (v7.1) |
| `UTWÓRZ / WYBIERZ / ODŁĄCZ / USUŃ ŚWIAT` | Zarządzanie trwałymi światami (v7.1) |
| `ZDROWIE` / `METRYKI SERWERA` | Operacje serwera (v7.3) |
| `KOPIA ZAPASOWA / LISTA KOPII / PRZYWRÓĆ ŚWIAT` | Backup i restore światów (v7.3) |
| `ROZWIJ "bąbel" PROMIEŃ N` | Lazy unfold — dociągnięcie payloadu COLD (v7.9) |
| `WYBIERZ ŚWIAT "w" CEL "b" PROMIEŃ N` | Dołączenie + unfold regionu (v7.9) |
| `LISTA WĘZŁÓW / PULL / PUSH / SYNC ŚWIAT` | Replikacja między serwerami (v7.4) |
| `EKSPORT MANIFEST / EKSPORT SHARD / PULL SHARD` | Replikacja manifest-first (v8.0) |
| `ZAPISZ ŚWIAT` | Zapis aktywnego świata na dysk |
| `TICK [n]` | `n` cykli termodynamicznych (domyślnie 1) |
| `ZAPISZ [ścieżka]` | Zapis do `.kafd`; w świecie bez ścieżki → `ZAPISZ ŚWIAT` |
| `WCZYTAJ [ścieżka]` | Wczytanie z `.kafd` do bieżącego kontekstu (sandbox lub świat) |

Przykład sesji:

```
Cynober> UTRWAL "Serwer_A"
Cynober> WSTRZYKNIJ "RAM" = 8192 DO "Serwer_A"
Cynober> ZAPISZ baza_test.kafd
Cynober> STATYSTYKI
```

---

## 6. Typy danych KarminQL

| Typ | Składnia | Przykład |
|-----|----------|----------|
| Tekst | w cudzysłowie | `"Wartość"` |
| Liczba całkowita | bez cudzysłowu | `1024` |
| Liczba zmiennoprzecinkowa | kropka dziesiętna | `3.14` |
| Logiczne | słowa kluczowe | `PRAWDA`, `FAŁSZ` |
| Puste | słowo kluczowe | `NIC` |

Aktualizacja liczbowa z operatorem względnym: `ZAKTUALIZUJ "RAM" = +50 W "Encja"` (dodaje 50 do bieżącej wartości).

---

## 7. Zarządzanie przestrzeniami (Namespaces)

Izolacja danych logicznych. Domyślna przestrzeń: `DEFAULT`.

```
UTRWAL PRZESTRZEŃ "NazwaProjektu"
WYBIERZ PRZESTRZEŃ "NazwaProjektu"
```

Bąble i indeksy w jednej przestrzeni nie są widoczne w innej.

---

## 8. KarminQL: CRUD (Bąble i Cechy)

| Operacja | Składnia |
|----------|----------|
| Tworzenie bąbla | `UTRWAL "Encja_1"` |
| Dodanie cechy | `WSTRZYKNIJ "Zmienna" = 100 DO "Encja_1"` |
| Wiele cech naraz | `WSTRZYKNIJ WIELE "RAM" = 8192, "Typ" = "Prod" DO "Encja_1"` |
| Wiele bąbli | `UTRWAL WIELE "A", "B", "C"` |
| Bąble z cechami | `UTRWAL WIELE "A" Z "RAM"=100 ORAZ "B" Z "RAM"=200` |
| Aktualizacja | `ZAKTUALIZUJ "Zmienna" = +50 W "Encja_1"` |
| Masowa aktualizacja | `ZAKTUALIZUJ "Zmienna" = "Wartość" GDZIE "Typ" = "Serwer"` |
| Usunięcie cechy | `USUŃ "Zmienna" Z "Encja_1"` |
| Usunięcie bąbla | `USUŃ BĄBEL "Encja_1"` |

Alternatywna składnia wstrzykiwania: `WSTRZYKNIJ "Klucz" -> "Wartość" DO "Bąbel"`.

---

## 9. KarminQL: Wyszukiwanie i filtrowanie

Operatory: `=`, `!=`, `>`, `<`, `>=`, `<=`, `ZAWIERA`, `W`, `NIE W`, `JEST NIC`, `NIE JEST NIC`, `MIĘDZY … DO …`.  
Logika: `ORAZ`, `LUB`, `NIE`, nawiasy `( … )` — dowolna długość łańcucha.

Podzapytania w `W` / `NIE W` (odpowiednik SQL `IN` / `NOT IN`):

```
ZNAJDŹ GDZIE "BĄBEL" W (ZNAJDŹ GDZIE "Typ" = "Serwer")
ZNAJDŹ GDZIE "Typ" W (WYPISZ "Typ" GDZIE "RAM" > 500)
ZNAJDŹ GDZIE "RAM" MIĘDZY 100 DO 500
```

| Operacja | Przykład |
|----------|----------|
| Podgląd | `POKAŻ "Encja_1"` |
| Projekcja (jeden bąbel) | `WYPISZ "Kolumna1", "Kolumna2" Z "Encja_1"` |
| Tabela wyników (SELECT) | `WYPISZ "BĄBEL", "RAM", "Typ" GDZIE "Typ" = "Serwer"` |
| DISTINCT | `WYPISZ UNIKALNE "Typ" GDZIE "RAM" > 0` lub `... GDZIE ... UNIKALNE` |
| Wyszukiwanie | `ZNAJDŹ GDZIE "Typ" = "Proces" ORAZ "RAM" > 500` |
| JOIN po relacji | `ZNAJDŹ POŁĄCZONE JAKO "syn" Z "Dziecko" GDZIE "RAM" > 1000` |
| Zliczanie | `POLICZ BĄBLE GDZIE "Typ" = "Aplikacja"` |
| Masowe usuwanie | `USUŃ BĄBLE GDZIE "Zmienna" < 0` |
| Rezonans (HRR) | `SZUKAJ "koncepcja"` *(wymaga numpy)* |

Klauzula `POŁĄCZONE JAKO "relacja" Z "cel"` ogranicza kandydatów do bąbli wskazujących na cel daną relacją (JOIN 1-hop). Działa z `WYPISZ … GDZIE`, `ZNAJDŹ … GDZIE`, `ZAKTUALIZUJ … GDZIE` i agregacjami.

### JOIN relacyjny (v6.0–v6.1)

Łączenie bąbli po **wartości cech** (jak SQL JOIN po kluczu), nie po grafie:

```
WYPISZ "BĄBEL", "Qty", Katalog.Cena GDZIE "Qty" > 0
  DOŁĄCZ Z "Katalog" GDZIE "Sku" = "Sku"
```

| SQL | KarminQL |
|-----|----------|
| INNER JOIN | `DOŁĄCZ Z "Alias" GDZIE "Klucz" = "Klucz"` |
| LEFT JOIN | `LEWY DOŁĄCZ Z "Alias" GDZIE …` |
| JOIN z filtrem | `DOŁĄCZ Z (ZNAJDŹ GDZIE "Typ"="Katalog") JAKO "Katalog" GDZIE …` |

Kolumny z prefiksem (`Katalog.Cena`) biorą wartości z dopasowanego bąbla po prawej. Wiele JOIN-ów można łańcuchować.

### Katalog, UPSERT, pandas (v6.0)

| Operacja | Składnia |
|----------|----------|
| Katalog bazy | `OPISZ BAZĘ` (`DESCRIBE DATABASE`) |
| UPSERT po nazwie | `SCAL "Bąbel" Z "Cecha" = Wartość` |
| UPSERT po kluczu | `SCAL PO "Sku" = "X" Z "RAM" = 16` |
| DataFrame | `read_karmin(engine, "WYPISZ … GDZIE …")` — `cynober_pandas_bridge.py` |

Demo: `examples/analyst_demo.py`.

### Wyrażenia w SELECT (v6.0)

- `LIKE` → `PODOBNE` (wzorzec z `%` i `_`)
- `CASE WHEN … THEN … ELSE … END AS "Kolumna"`
- Arytmetyka: `"Cena" * "Ilość" AS "Suma"`

### CTE, widoki i constraints (v6.2)

**CTE (Common Table Expression):**

```
Z $serwery JAKO (ZNAJDŹ GDZIE "Typ" = "Serwer")
ZNAJDŹ GDZIE "BĄBEL" W $serwery
```

Angielski alias: `WITH $x AS (query)`.

**Widoki zapisane:**

```
UTRWAL WIDOK "Aktywne" JAKO (WYPISZ "BĄBEL", "RAM" GDZIE "RAM" > 0)
WYPISZ Z WIDOKU "Aktywne"
```

**Constraints (jakość danych):**

```
WYMAGAJ UNIKALNE "Sku"
WYMAGAJ NIE NULL "Sku"
```

**IMPORT CSV z UPSERT:**

```
IMPORT CSV "dane.csv" SCAL PO "Sku"
```

### Wyrażenia NULL, widoki i CHECK (v6.3)

**COALESCE / NULLIF w projekcji:**

```
WYPISZ COALESCE("RAM", 0) JAKO "RAM_eff", NULLIF("Sku", "") JAKO "Sku_clean" GDZIE ...
```

**Usuwanie widoku:**

```
USUŃ WIDOK "Aktywne"
```

Angielski alias: `DROP VIEW "Aktywne"`.

**CHECK constraint (warunek na cechę):**

```
WYMAGAJ SPRAWDŹ "RAM" > 0
WYMAGAJ SPRAWDŹ GDZIE "Cena" >= 0
```

Angielski alias: `REQUIRE CHECK "RAM" > 0`. Naruszenie przy `WSTRZYKNIJ` / `ZAKTUALIZUJ` zwraca błąd `SPRAWDŹ`.

**Sortowanie wielokolumnowe:**

```
WYPISZ "BĄBEL", "Grp", "Score" GDZIE ... SORTUJ WEDŁUG "Grp", "Score" MALEJĄCO
ZNAJDŹ GDZIE ... SORTUJ WEDŁUG "A", "B" ROSNĄCO
```

### EXISTS, CAST, CONCAT i DROP CONSTRAINT (v6.4)

**EXISTS / NOT EXISTS:**

```
ZNAJDŹ GDZIE "Typ" = "Serwer" ORAZ ISTNIEJE (ZNAJDŹ GDZIE "RAM" > 1000)
ZNAJDŹ GDZIE NIE ISTNIEJE (ZNAJDŹ GDZIE "RAM" < 0)
```

Aliasy EN: `EXISTS (…)`, `NOT EXISTS (…)`. Korelacja z bąblem zewnętrznym przez `$BĄBEL` w podzapytaniu.

**CAST i CONCAT w projekcji:**

```
WYPISZ CAST("Qty" AS INT) JAKO "Qty_num", CONCAT("Imie", " ", "Nazwisko") JAKO "Pełna" GDZIE ...
```

Typy CAST: `INT`, `FLOAT`, `TEXT`, `BOOL` (oraz polskie: `LICZBA`, `TEKST`, `LOGICZNE`).

**Usuwanie constraints:**

```
USUŃ WYMAGANIE UNIKALNE "Sku"
USUŃ WYMAGANIE NIE NULL "Sku"
USUŃ WYMAGANIE SPRAWDŹ "RAM"
```

Aliasy EN: `DROP CONSTRAINT UNIQUE "Sku"`, `DROP CONSTRAINT NOT NULL "Sku"`, `DROP CONSTRAINT CHECK "RAM"`.

### Funkcje stringowe i podzapytania skalarne (v6.5)

**Funkcje stringowe w projekcji:**

```
WYPISZ TRIM("Nazwa") JAKO "Czyste", UPPER("Kod") JAKO "Wielkie", LOWER("Kod") JAKO "Male" GDZIE ...
WYPISZ LENGTH("Kod") JAKO "Len", SUBSTRING("Kod", 2, 3) JAKO "Frag" GDZIE ...
```

Obsługiwane: `TRIM`, `LTRIM`, `RTRIM`, `UPPER`, `LOWER`, `LENGTH`, `SUBSTRING(tekst, start [, długość])` — indeks `SUBSTRING` od 1 (jak w SQL).

**Podzapytania skalarne w `WYPISZ`:**

```
WYPISZ "BĄBEL", (SUMA "RAM" GDZIE "Typ" = "Serwer") JAKO "Suma_srv" GDZIE "Typ" = "Serwer"
WYPISZ "BĄBEL", (WYPISZ "RAM" GDZIE "BĄBEL" W $BĄBEL) JAKO "Self_ram" GDZIE "Typ" != "NIC"
```

Wyrażenie w nawiasach zwraca pojedynczą wartość: agregat, pierwszy wynik `ZNAJDŹ`, pierwszą komórkę `WYPISZ`. Korelacja z bąblem zewnętrznym przez `$BĄBEL`.

### Funkcje okienkowe i ALL/ANY (v6.6)

**Funkcje okienkowe w `WYPISZ`:**

```
WYPISZ "BĄBEL", "Typ", "Score",
  ROW_NUMBER() OVER (PODZIEL NA "Typ" SORTUJ WEDŁUG "Score" MALEJĄCO) JAKO "Rn"
  GDZIE "Typ" != "NIC"

WYPISZ "BĄBEL", RANK() OVER (SORTUJ WEDŁUG "Score" ROSNĄCO) JAKO "R" GDZIE ...
```

Obsługiwane: `ROW_NUMBER()`, `RANK()`, `DENSE_RANK()` z klauzulą `OVER (…)`. Opcjonalne `PODZIEL NA "Cecha1", "Cecha2"` (odpowiednik `PARTITION BY`), wymagane `SORTUJ WEDŁUG "Cecha" [MALEJĄCO|ROSNĄCO]`. Aliasy EN: `PARTITION BY`, `ORDER BY`, `DESC`/`ASC`.

**Kwantyfikatory ALL / ANY z podzapytaniem:**

```
ZNAJDŹ GDZIE "RAM" > WSZYSTKIE (WYPISZ "RAM" GDZIE "RAM" < 1000)
ZNAJDŹ GDZIE "RAM" > DOWOLNE (WYPISZ "RAM" GDZIE "RAM" < 600)
```

Aliasy EN: `ALL (…)`, `ANY (…)`. Semantyka SQL: `> WSZYSTKIE` = większe od każdej wartości podzapytania; `> DOWOLNE` = większe od co najmniej jednej.

### Rozszerzone okna, agregaty OVER i ILIKE (v6.7)

**Offset i wartości okienkowe:**

```
WYPISZ "BĄBEL", "Score",
  LAG("Score", 1) OVER (PODZIEL NA "Typ" SORTUJ WEDŁUG "Score" ROSNĄCO) JAKO "Prev",
  LEAD("Score", 1) OVER (PODZIEL NA "Typ" SORTUJ WEDŁUG "Score" ROSNĄCO) JAKO "Next"
  GDZIE "Typ" = "X"

WYPISZ FIRST_VALUE("Score") OVER (PODZIEL NA "Typ" SORTUJ WEDŁUG "Score" ROSNĄCO) JAKO "First" GDZIE ...
WYPISZ NTILE(4) OVER (SORTUJ WEDŁUG "Score" ROSNĄCO) JAKO "Bucket" GDZIE ...
```

**Agregaty okienkowe:**

```
WYPISZ SUM("Score") OVER (SORTUJ WEDŁUG "Score" ROSNĄCO) JAKO "RunSum" GDZIE ...     — suma bieżąca
WYPISZ SUM("Score") OVER (PODZIEL NA "Typ") JAKO "PartSum" GDZIE ...                  — suma w partycji
```

Obsługiwane: `LAG`, `LEAD`, `FIRST_VALUE`, `LAST_VALUE`, `NTILE(n)`, `SUM`/`AVG`/`MIN`/`MAX` (oraz `SUMA`/`ŚREDNIA`). Partycja i sortowanie czytają cechy z bąbla nawet bez kolumny w projekcji.

**ILIKE (bez rozróżniania wielkości liter):**

```
ZNAJDŹ GDZIE "Nazwa" ILIKE "serwer%"
ZNAJDŹ GDZIE "Nazwa" NIE ILIKE "plik%"
```

Alias jawny dla `PODOBNE` / `NIE PODOBNE` (obie formy dopasowują wzorzec `%`/`_` bez rozróżniania wielkości liter).

### COUNT OVER, ramki okien i PRZEMIANUJ (v6.8)

**COUNT w oknie:**

```
WYPISZ COUNT(*) OVER (PODZIEL NA "Typ") JAKO "Cnt" GDZIE ...
WYPISZ COUNT("Score") OVER (SORTUJ WEDŁUG "Score" ROSNĄCO) JAKO "Run" GDZIE ...
```

**Ramka `WIERSZE MIĘDZY` (alias: `ROWS BETWEEN`):**

```
SUM("Score") OVER (
  SORTUJ WEDŁUG "Score" ROSNĄCO
  WIERSZE MIĘDZY 1 POPRZEDZAJĄCE A 1 NASTĘPUJĄCE
) JAKO "WinSum"
```

Granice: `NIESKOŃCZONA POPRZEDZAJĄCE`, `BIEŻĄCY WIERSZ`, `N NASTĘPUJĄCE` / `N POPRZEDZAJĄCE`, `NIESKOŃCZONA NASTĘPUJĄCE`.

**REGEXP (wyrażenia regularne POSIX):**

```
ZNAJDŹ GDZIE "Kod" PASUJE DO "^item_\\d+"
ZNAJDŹ GDZIE "Kod" ~ "^other$"
ZNAJDŹ GDZIE "Kod" NIE PASUJE DO "test"
```

Aliasy EN: `REGEXP`, `~`, `NOT REGEXP`, `!~`.

**Zmiana nazw (DDL):**

```
PRZEMIANUJ BĄBEL "Stary" NA "Nowy"
PRZEMIANUJ CECHĘ "Sku" NA "SKU" W "Bąbel"
```

Aliasy EN: `RENAME BUBBLE "A" TO "B"`, `RENAME COLUMN "x" TO "y" IN "Bubble"`. Aktualizuje też relacje wskazujące na przemianowany bąbel.

### Indeksy jawne, EXPLAIN, RANGE BETWEEN i JSON (v6.9)

**CREATE / DROP INDEX** — przypięcie odwrotnego indeksu do cechy:

```
UTWÓRZ INDEKS NA "Sku"
USUŃ INDEKS NA "Sku"
```

Aliasy EN: `CREATE INDEX ON "Sku"`, `DROP INDEX ON "Sku"`. `UTWÓRZ INDEKS` przebudowuje `inv_index` dla cechy i oznacza ją w katalogu (`OPISZ BAZĘ` → `indexes`).

**EXPLAIN** — plan bez mutacji danych:

```
WYJAŚNIJ ZNAJDŹ GDZIE "Sku" = "X1"
WYJAŚNIJ WYPISZ "BĄBEL", "RAM" GDZIE "Typ" = "Serwer"
```

Alias EN: `EXPLAIN`. Zwraca `index_lookup` (szacowana liczba wierszy z `inv_index`) lub `full_scan`.

**Ramka `ZAKRES MIĘDZY` (alias: `RANGE BETWEEN`)** — granice po wartości kolumny sortowania (peery):

```
COUNT(*) OVER (
  SORTUJ WEDŁUG "Score" ROSNĄCO
  ZAKRES MIĘDZY BIEŻĄCY WIERSZ A BIEŻĄCY WIERSZ
) JAKO "Peers"
```

Dla wartości liczbowych: `N POPRZEDZAJĄCE` oznacza zakres `[wartość−N, bieżąca]`.

**JSON i ścieżki do cech:**

```
WSTRZYKNIJ "Stats" = {"hp": 100, "mp": 50} DO "Bohater"
WYPISZ JSON_WARTOŚĆ("Stats", "$.hp") JAKO "HP" GDZIE "BĄBEL" = "Bohater"
ZNAJDŹ GDZIE "Stats.hp" = 100
```

Aliasy EN: `JSON_VALUE`. Literały `{...}` / `[...]` są parsowane jako JSON. Ścieżki: `$.pole`, `$.zagnieżdżone.pole`, `$.tab[0]`.

### Optymalizacja substratu (v6.1)

Silnik utrzymuje w przestrzeni nazw:

- **`inv_index`** — odwrotny indeks `cecha → wartość → bąble`; przyspiesza `GDZIE "Typ" = "X"` i hash-join przy pojedynczym kluczu równości.
- **`atom_index`** — mapa `atom_id → bąble`; przyspiesza `SZUKAJ` (rezonans HRR) bez skanowania wszystkich bąbli.

Indeksy są aktualizowane przy `WSTRZYKNIJ` / `ZAKTUALIZUJ` / `USUŃ` i objęte rollbackiem transakcji.

### Operacje zbiorów (UNION / INTERSECT / EXCEPT)

| SQL | KarminQL | Przykład |
|-----|----------|----------|
| UNION | `ZŁĄCZ` | `ZNAJDŹ GDZIE "Typ"="X" ZŁĄCZ ZNAJDŹ GDZIE "Typ"="Y"` |
| INTERSECT | `PRZECIĘCIE` | `ZNAJDŹ GDZIE "A"=1 PRZECIĘCIE ZNAJDŹ GDZIE "B"=2` |
| EXCEPT | `RÓŻNICA` | `ZNAJDŹ GDZIE "Typ"="X" RÓŻNICA ZNAJDŹ GDZIE "BĄBEL"="A"` |

Na zmiennych skryptowych: `ZŁĄCZ $lista_a $lista_b`. Działa też z `WYPISZ … GDZIE` (łączenie wierszy). `PRZECIĘCIE` wiąże mocniej niż `ZŁĄCZ` / `RÓŻNICA` (jak w SQL). Modyfikatory `SORTUJ`, `LIMIT`, `PRZESUNIĘCIE` na końcu całego wyrażenia.

### Zmienne skryptowe

```
NIECH $lista = ZNAJDŹ GDZIE "Typ" = "Serwer"
ZNAJDŹ GDZIE "BĄBEL" W $lista ORAZ "RAM" > 1024
```

Zmienne obowiązują w obrębie jednego wywołania `execute()` (jednej ramki RPC lub jednego skryptu wieloliniowego).

---

## 10. Modyfikatory zapytań

Na końcu zapytań wyszukujących lub agregujących:

1. `SORTUJ WEDŁUG "Cecha" [MALEJĄCO|ROSNĄCO]` lub `SORTUJ WEDŁUG "Cecha1", "Cecha2" [MALEJĄCO|ROSNĄCO]`
2. `LIMIT X`
3. `PRZESUNIĘCIE Y`
4. `POGRUPUJ "Cecha"` lub `POGRUPUJ "Cecha1", "Cecha2"` *(tylko agregacje)*

Przykład:

```
ZNAJDŹ GDZIE "Typ" = "Plik" SORTUJ WEDŁUG "Rozmiar" MALEJĄCO LIMIT 5
```

---

## 11. Agregacje i grupowanie

Funkcje: `SUMA`, `ŚREDNIA`, `MIN`, `MAX`, `POLICZ`, `POLICZ RÓŻNE`.

```
SUMA "RAM" GDZIE "Stan" = "Aktywny"
ŚREDNIA "RAM" GDZIE "Stan" != "NIC" POGRUPUJ "Typ"
SUMA "RAM" GDZIE "RAM" > 0 POGRUPUJ "Typ", "Region"
POLICZ "RAM" GDZIE "RAM" > 0
POLICZ RÓŻNE "Typ" GDZIE "Typ" != "NIC"
SUMA "RAM" GDZIE "Typ" != "NIC" POGRUPUJ "Typ" MAJĄCE SUMA > 150
```

`MAJĄCE` to odpowiednik SQL `HAVING` — filtruje grupy po agregacji.

W kliencie CLI — wizualizacja:

```
WYKRES SUMA "RAM" GDZIE "Typ" != "NIC" POGRUPUJ "Typ"
```

*(Wymaga `plotly` i `pandas`.)*

---

## 12. Graf i propagacja ciepła

Spreading Activation — energia spada o 50% na każdym przeskoku relacji.

| Operacja | Składnia |
|----------|----------|
| Łączenie | `POŁĄCZ "A" Z "B" JAKO "Relacja"` |
| Rozłączanie | `ROZŁĄCZ "A" Z "B" JAKO "Relacja"` |
| Kto wskazuje na cel | `ZNAJDŹ POŁĄCZONE JAKO "syn" Z "Dziecko"` *(po `POŁĄCZ "Rodzic" Z "Dziecko" JAKO "syn"` zwraca `Rodzic`)* |
| Wzbudzenie fali | `WZBUDŹ "Start" ENERGIĄ 100 PO RELACJI "Zależność"` |
| Odczyt temperatury | `ZNAJDŹ GDZIE "TEMPERATURA" > 1 SORTUJ WEDŁUG "TEMPERATURA" MALEJĄCO` |

---

## 13. Historia i transakcje

### Historia cechy

```
HISTORIA "Stan" W "Encja_1"
```

Zwraca wpisy `CURRENT`, `ARCHIVE`, `DELETED` z timestampami.

### Transakcje ręczne

```
BEGIN
WSTRZYKNIJ "RAM" = 9999 DO "Encja_1"
ROLLBACK
```

lub `COMMIT` zamiast `ROLLBACK`.

### Auto-transakcja

Skrypt **wieloliniowy** (więcej niż jedna komenda, bez wiodącego `BEGIN`) jest automatycznie owijany transakcją — przy błędzie wykonywany jest rollback.

> Transakcja obejmuje **aktywną przestrzeń** w momencie `BEGIN`. Zmiana przestrzeni (`WYBIERZ PRZESTRZEŃ`) wewnątrz transakcji nie jest objęta rollbackiem.

---

## 14. Testy

Projekt zawiera **~400+ testów** w katalogu `tests/` (stan na serwer **9.0.0** + Cynober-Secure-1.3 `test_identity_13` + security audit + HSL1 + KPC/qpredict + jądro v1.1.0 + KarminQL v6.9). Część wymaga harnessu serwera w procesie (`test_server_rpc.py`). Audyt połączenia: `tests.test_security_audit` · docs: `docs/SECURITY_CONNECTION.md`.

### Uruchomienie wszystkich testów

```bash
python -m unittest discover -s tests -v
```

### Uruchomienie wybranej grupy

```bash
python -m unittest tests.test_karminql -v
python -m unittest tests.test_kernel -v
python -m unittest tests.test_parser -v
python -m unittest tests.test_hsl_session -v
python -m unittest tests.test_server_rpc -v
python -m unittest tests.test_cynober_rpc -v
python -m unittest tests.test_hss_handshake -v
python -m unittest tests.test_client_config -v
python -m unittest tests.test_game_store -v
python -m unittest tests.test_v69 -v
python -m unittest tests.test_v70 -v
```

### Co jest testowane

| Plik | Zakres |
|------|--------|
| `tests/test_kernel.py` | `Store`: atomy/bąble, statystyki, tick/settle |
| `tests/test_parser.py` | Parser KarminQL, operatory `>=`/`<=`, błędy składni |
| `tests/test_karminql.py` | CRUD, wyszukiwanie, agregacje, transakcje, przestrzenie, graf |
| `tests/test_sql_closure.py` | Domknięcie SQL v6.0 (JOIN, LIKE, CASE, OPISZ BAZĘ) |
| `tests/test_v62.py` … `tests/test_v69.py` | Rozszerzenia KarminQL v6.2–v6.9 (CTE, okna, JSON, EXPLAIN…) |
| `tests/test_hss_handshake.py` | Ring-LWE KEM: init/respond/finalize, odrzucenie złego tokena |
| `tests/test_hss_profiles.py` | Profile HSS proto/standard/production (N=15/128/512) |
| `tests/test_cynober_rpc.py` | Kodeki RPC, caps 1.2, PSK, anty-replay, wybór trybu hss |
| `tests/test_hsl_session.py` | Φ², PrismMask, HSL link, AAD, QKD seed, kolaps przy złym kluczu |
| `tests/test_server_rpc.py` | Tunel TCP end-to-end: HSS+HSL, PSK, QKD, legacy 1.0 |
| `tests/test_v70.py` | Izolacja sandbox per połączenie RPC (v7.0) |
| `tests/test_v71.py` | Trwałe światy: współdzielenie, reconnect, LISTA/USUŃ (v7.1) |
| `tests/test_v72.py` | Auth: ZALOGUJ, role reader/writer/admin, ACL (v7.2) |
| `tests/test_v73.py` | Ops: ZDROWIE, METRYKI, backup/restore światów (v7.3) |
| `tests/test_v74.py` | Replikacja: peers, PUSH/PULL/SYNC E2E (v7.4) |
| `tests/test_v78.py` | Auto-flush, indeksy w meta, Proca COLD (v7.8) |
| `tests/test_v79.py` | Lazy manifest, ROZWIJ, WYBIERZ CEL (v7.9) |
| `tests/test_v80.py` | Shardy per region, manifest-first replikacja (v8.0) |
| `tests/test_media_local.py` | Media Faza 0/2: attach, KAFD, SOUL limit, pipe/CLI |
| `tests/test_media_kafs_rpc.py` | Media Faza 3: KAFS mux, PUT/GET PNG + chunked |
| `tests/test_packaging.py` | Weryfikacja listy modułów PyPI (`py-modules`) |
| `tests/test_cynober_client.py` | Oficjalny klient SDK: connect, health, session_info (v8.2) |
| `tests/test_key_predict.py` | KPC exact ratchet + accuracy |
| `tests/test_qpredict.py` | Interferencja EriAmo, fidelity |
| `tests/test_game_store.py` | GameStore: lokalnie + RPC, trwały świat, izolacja sandbox |
| `tests/test_client_config.py` | Profile połączeń, argv/env, zapis JSON |
| `tests/test_rate_limit.py` | Limity połączeń i zapytań na serwerze |
| `tests/rpc_client.py` | Re-export `cynober_client` (kompatybilność testów) |

### Czego testy **nie** obejmują (na razie)

* Prawdziwy adapter QKD / sprzęt kwantowy (tylko `KARM_QKD_SEED`).
* TLS / certyfikaty X.509.
* `WCZYTAJ` przez RPC end-to-end (implementacja w serwerze jest; brak dedykowanych testów integracyjnych).
* Wizualizacja `WYKRES` (plotly).
* Uwierzytelnienie użytkownika (konta, ACL poza PSK sieci).
* Auth per użytkownik na współdzielonych światach (planowane).

### Dodawanie nowych testów

1. Utwórz klasę dziedziczącą po `unittest.TestCase` w `tests/`.
2. W `setUp()` zbuduj świeży `kernel.Store()` i `KarminEngine(store)`.
3. Wywołuj `engine.execute(...)` i sprawdzaj pola `status`, `action`, `matches`, `result`.
4. Uruchom: `python -m unittest discover -s tests -v`.

Przykład minimalnego testu:

```python
import karmazyn_kernel as kernel
from cynober_query_engine import KarminEngine

store = kernel.Store(thermal=True)
engine = KarminEngine(store)
r = engine.execute('UTRWAL "A"\nWSTRZYKNIJ "X" = 1 DO "A"')
assert r[-1]["action"] == "ADD_PROP"
```

---

## 15. Struktura plików projektu

```
DBase/
├── README.md                  ← szybki start i status projektu
├── cynober_manual.md          ← ten podręcznik
├── HSL_Paper_v1_1_0_EN.md     ← specyfikacja HSL (teoria)
├── cynober_server.py          ← serwer TCP v9.0.0 (sesje + światy + ops + repl + KPC + ACL)
├── cynober_client.py          ← oficjalny klient SDK (v9.0.0, session_info, media, reconnect, pinning)
├── karmazyn_key_predict.py    ← KPC (exact + |Ψ⟩)
├── karmazyn_qpredict.py       ← predykcja interferencji EriAmo
├── cynober_auto_flush.py      ← okresowy zapis dirty światów (v7.8)
├── cynober_ops.py             ← metryki, zdrowie, backup światów (v7.3+)
├── cynober_replicate.py       ← replikacja manifest-first, peers.json (v7.4/v8.0)
├── cynober_worlds.py          ← rejestr światów, lazy load, ROZWIJ (v7.9)
├── cynober_world_shards.py    ← shardy KAFD per region grafu (v8.0)
├── pyproject.toml             ← pakiet PyPI cynober-db
├── scripts/publish_pypi.ps1   ← publikacja na pypi.org
├── cynober_world_auth.py      ← auth.json, role, ACL, audyt (v7.2)
├── Cynober_db.py              ← klient CLI v1.8.0
├── game_store.py              ← adapter aplikacyjny (gry / RPC)
├── cynober_konfigurator.py    ← kreator profili połączenia
├── cynober_client_config.py   ← wczytywanie ~/.karmazyn_client.json
├── cynober_pandas_bridge.py   ← read_karmin() → DataFrame
├── cynober_lambda_bridge.py   ← most lambda na serwerze
├── cynober_rate_limit.py      ← limity połączeń i zapytań (serwer)
├── cynober_firewall.py        ← generator skryptu zapory Windows
├── scripts/cynober_firewall_windows.ps1
├── cynober_rpc.py             ← Cynober-Secure-1.3 (handshake + podpisy + HSL + RPC)
├── karmazyn_identity.py       ← klucz Ed25519 węzła, odcisk, znane_wezly.json, polityka klientów
├── cynober_query_engine.py    ← KarminQL v6.9
├── karmazyn_kernel.py         ← publiczna fasada jądra (+ re-export media)
├── karmazyn_atom.py           ← model atomu + FSM temperatury
├── karmazyn_substrate.py      ← Store + reach-GC
├── karmazyn_hss.py            ← Ring-LWE KEM (post-quantum handshake)
├── karmazyn_hsl.py            ← HSL: Φ², PrismMask, QKD seed, AAD
├── karmazyn_hrr.py            ← operacje wektorowe HRR (opcjonalne)
├── karmazyn_handshake.py      ← KSH-1.2: transport i szyfrowanie ramek
├── karmazyn_store.py          ← serializacja dokumentów (kinds: media)
├── karmazyn_media.py          ← Faza 0/2: attach/get/export + pipe/CLI
├── cynober_media_rpc.py       ← Faza 3: MEDIA PUT/GET + KAFS chunki
├── karmazyn_kafd.py           ← KAFD v2.0/v2.1, dziennik KAFS, compact/seal
├── karmazyn_cipher.py         ← KAFX / KX1 AES-256-GCM
├── karmazyn_thermal.py        ← ThermalFrame + ThermalLog (klatki na KAFD)
├── karmazyn_proca.py          ← deduplikacja semantyczna
├── karmazyn_atomstore.py      ← kontrakt AtomStore
├── examples/
│   ├── analyst_demo.py        ← pandas + JOIN (analityka)
│   ├── game_memory_demo.py    ← pamięć gry przez RPC / --local
│   └── team_connect.py        ← szybki test połączenia zespołu (v7.6)
├── requirements.txt           ← zależności opcjonalne
├── tests/                     ← 322 testy
│   ├── test_kernel.py … test_karminql.py
│   ├── test_sql_closure.py, test_v62.py … test_v69.py
│   ├── test_v70.py, test_v71.py, test_game_store.py
│   ├── test_hss_handshake.py, test_hsl_session.py
│   ├── test_cynober_rpc.py, test_server_rpc.py
│   ├── test_client_config.py, test_rate_limit.py
│   └── rpc_client.py
└── baza_test.kafd             ← przykładowy zrzut
```

---

## 16. Stan projektu i ograniczenia

### Faza użytkowa — co jest gotowe

| Obszar | Opis |
|--------|------|
| **Silnik** | KarminQL v6.9 — bogaty dialekt zapytań, transakcje, JSON, EXPLAIN, indeksy |
| **Sieć** | Tunel HSS + HSL, profile klienta, rate limit, sandbox v7.0, trwałe światy v7.1 |
| **Persystencja** | Auto-flush v7.8, lazy unfold v7.9, shardy KAFD v8.0, replikacja manifest-first |
| **Dystrybucja** | **9.0.0** na PyPI (`pip install -U "cynober-db>=9.0.0"`); serwer i klienci razem (Cynober-Secure-1.3) |
| **Analityka** | pandas, CSV, `.kafd`, `examples/analyst_demo.py` |
| **Aplikacje** | `GameStore` + demo gry przez RPC lub lokalnie |
| **Jakość** | 322 testy jednostkowe i integracyjne |

### Ograniczenia (prototyp → produkcja)

| Ograniczenie | Wpływ |
|--------------|-------|
| Sandbox = efemeryczna baza | Bez `WYBIERZ ŚWIAT` rozłączenie kasuje stan |
| Auth opcjonalne | Bez `auth.json` światy są otwarte; z auth — role w ACL |
| PSK/QKD = hasło sieci | Brak kont użytkowników i ról |
| Jeden protokół (świadomy wybór) | Brak HTTP/REST/ODBC — integracja przez klienty na Cynober-Secure-1.3 |
| HSS N=15 (domyślny) | Profile `standard`/`production` dostępne; NTT w v7.5+ |
| SDK | PyPI ✓; opcjonalnie bindingi Go/TypeScript |

### Mapa drogowa (jeden protokół)

**Zasada:** nie mnożymy transportów (REST, ODBC, HTTP). Adopcja zespołu = **więcej klientów na tym samym tunelu** HSS+HSL+RPC, nie drugi port nasłuchu.

| Wersja | Obszar | Zakres |
|--------|--------|--------|
| v7.4 ✓ | Replikacja | `PULL`/`PUSH`/`SYNC`, `peers.json` — ten sam RPC między węzłami |
| v7.5 ✓ (część) | Bezpieczeństwo | Profile HSS `proto`/`standard`/`production`, negocjacja w handshake |
| v7.6 ✓ | Klient SDK | `cynober_client.py`, `team_connect.py`, `hss_profile` w konfiguratorze |
| v7.7 ✓ | Pro | Gossip phi-space, PyPI, capability tokens |
| v7.8 ✓ | Persystencja | Auto-flush, indeksy w meta, Proca COLD |
| v7.9 ✓ | Lazy load | Manifest, `ROZWIJ`, `WYBIERZ CEL` |
| **v8.0** ✓ | **Shardy** | Regiony grafu → `shards/`; `EKSPORT MANIFEST`, `PULL SHARD` |
| **v8.1** ✓ (slice) | Gossip SOUL | `GOSSIP EKSPORT/IMPORT/SYNC SOUL` — bąble + bindings + atomy (id zachowane); pełne BubbleVFS `.soul` — dalej |
| **v8.2.2** ✓ | **KPC + L0 docs** | KPC w HSL (bootstrap/epoch), qpredict fidelity, `session_info`, ZDROWIE `l0`/`kpc`, media errors; L0=TCP dziś / QKD seed jutro |
| **v8.2.4** ✓ | **Sieć + security** | HSL1 AEAD, MIN_CRYPTO/legacy gates, gossip ACL, scrypt+lockout, FETCH MEDIA, Mazur KONTEKST, NativeStore bind |
| **v8.2.5** ✓ | **Packaging** | `cynober_paths` w wheel (8.2.4 PyPI broken); docs `SECURITY_CONNECTION.md` |
| **v8.2.6** ✓ | **ACL + klient** | rola max(świat, `*`), `SYNC`/`FETCH` = global admin, id kopii, media przy `ZAPISZ`, tunel bez powtórki po wysłaniu |
| **v9.0.0** ✓ | **Cynober-Secure-1.3** | tożsamość węzła Ed25519, podpisany transkrypt, pinning serwera (TOFU / profil / `peers.json` `KLUCZ`), `CYNOBER_CLIENT_AUTH`, `TOŻSAMOŚĆ WĘZŁA`; klient 8.x nie łączy się z serwerem 9.x |

**Czego nie planujemy:** REST gateway, ODBC, równoległy TLS/HTTP — rozproszyłyby adopcję i osłabiły model HSL jako jedynej warstwy sesji post-kwantowej.

### Pliki tożsamości węzła (poza repozytorium)

| Plik | Zawartość |
|------|-----------|
| `~/.karmazyn_node_id` | Identyfikator węzła w caps (`node_…`) |
| `~/.karmazyn_phi2` | Sekret Φ² (generowany przy pierwszym HSL) |
| `~/.karmazyn_client.json` | Profile połączeń klienta (host, port, opcjonalnie PSK/QKD) |