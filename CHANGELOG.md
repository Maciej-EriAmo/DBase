# Changelog — cynober-db

Format: skrót dla deweloperów. Protokół wire (**Cynober-Secure-1.3**) jest wersjonowany osobno od pakietu.

## 9.0.0

**Zmiana niekompatybilna: protokół Cynober-Secure-1.3.** Serwer 9.x odrzuca klientów 1.2, a klient 1.2 nie zna napisu wersji 1.3 (serwer mówi pierwszy). Zaktualizuj serwer i wszystkich klientów razem. Spec: [`docs/CYNOBER_IDENTITY.md`](docs/CYNOBER_IDENTITY.md).

### Dlaczego
W 1.2 bez `KARM_PSK` nikt nie był uwierzytelniony: anonimowy ECDH/HSS pozwalał na MITM (dwa osobne KEM-y), commit Φ² w HSL nie był weryfikowany, a jawne caps dało się zmienić (wycięcie `hss`). PSK był jedynym uwierzytelnieniem i był wspólny dla całej sieci.

### Nowe
- **Tożsamość węzła** (`karmazyn_identity.py`): klucz Ed25519 w `{data_home}/node_key.kafx` (KAFX, klucz z `master.key`), `node_id` = skrót klucza publicznego, odcisk `k1:xxxx-…`.
- **Podpisany handshake:** obie strony podpisują transkrypt fazy 0–1 (surowe ramki caps i KEM); ramki auth idą pod AES-GCM. Klucz sesji = HKDF(sól z `KARM_PSK`, sekret KEM, transkrypt). Caps bez `node_id`, z `"auth": ["ed25519"]`.
- **Pinning serwera** (klient): kolejność — jawny pin (`server_pk` w profilu, `CYNOBER_SERVER_PK`, `KLUCZ` w `peers.json`), ten sam węzeł, `znane_wezly.json`, TOFU. Nieinteraktywnie nieznany serwer = odmowa (`CYNOBER_TOFU=accept` tylko świadomie, `CYNOBER_REQUIRE_PIN=1` wyłącza TOFU). Zmieniony klucz = twarda odmowa; serwer przypięty, który wraca do 1.2 = odmowa (downgrade).
- **Polityka klientów** (serwer): `CYNOBER_CLIENT_AUTH=open|known`.
- `CynoberClient(server_pk=…, trust_prompt=…)`; `session_info()` → `authenticated`, `server_fingerprint`, `trust_source`. `Cynober_db.py` pyta o odcisk w terminalu.
- `DODAJ WĘZEŁ … KLUCZ "<pk|node_id>"` — klucz peera dla replikacji i gossip.
- `TOŻSAMOŚĆ WĘZŁA` (bez logowania) i odcisk w linii startowej serwera; `ZDROWIE` podaje prawdziwą wersję protokołu.
- `CYNOBER_SECURE_BOOT=1` odmawia startu z `CYNOBER_ALLOW_UNAUTH=1` na publicznym bindzie.

### Migracja
1. Zaktualizuj serwer i klientów do 9.0.0 (`pip install -U "cynober-db>=9.0.0"`), także klienta natywnego KarmazynOs.
2. Pierwszy start serwera tworzy `node_key.kafx`. **Nie zmieniaj ani nie gub `master.key`** — nowa tożsamość = klienci zobaczą „Klucz serwera się zmienił” i odmówią.
3. Klienci interaktywni potwierdzą odcisk przy pierwszym połączeniu. Klienci bez terminala (skrypty, gossip, replikacja): wpisz `server_pk` do profilu albo `KLUCZ` do `DODAJ WĘZEŁ`; klient na tym samym węźle co serwer (wspólny `CYNOBER_DATA_HOME`) ufa mu bez pinu.
4. Przejściowo, tylko w labie: `CYNOBER_ALLOW_UNAUTH=1` pozwala klientowi 9.x rozmawiać z serwerem 8.x.

### Testy
- `tests/test_identity_13.py` (MITM, wycięcie `hss`, podmiana klucza, odbicie, PSK, downgrade, polityka, `peers.json`, wektory wspólne z klientem natywnym). `tests/__init__.py` daje każdemu przebiegowi świeży `CYNOBER_DATA_HOME`.

## 8.2.6

Nie wydana osobno na PyPI — zawartość weszła do 9.0.0. Wire tej wersji: **Cynober-Secure-1.2**.

### Audyt ACL, kopii i id atomu
- Skuteczna rola = wyższa z wpisu świata i `"*"`. `LISTA ŚWIATÓW` przy grancie globalnym pokazuje wszystkie światy. `MEDIA` używa tej samej roli co zapis atomów.
- `GOSSIP SYNC` / `FETCH` wymaga globalnego admina także po wybraniu świata (token z `peers.json`).
- Uszkodzony `auth.json` zamyka logowanie.
- `PRZYWRÓĆ ŚWIAT` przyjmuje tylko id kopii wewnątrz `backups/{świat}/`.
- `NativeStore.get_atom("1")` nie zwraca atomu o rdzeniu 1.
- Urwany odbiór KAFS (`get_media`) zamyka tunel. Następne pobranie nie dostaje bajtów poprzedniego transferu.
- Tunel do peera obsługuje jedno zapytanie naraz (wspólne gniazdo z cache).
- Po wysłaniu ramki timeout nie powtarza tego samego polecenia.
- Czysty `KAFS ERR` zostawia tunel. Zerwany strumień przy liście mediów wstaje raz (login i świat) i powtarza to jedno pobranie.
- Pierwsze połączenie z peerem: jeden handshake na `host:port`, także z kilku wątków.
- `with` na już otwartej sesji nie robi drugiego handshake. `close()` czyści tryb tunelu.
- `ZAPISZ ŚWIAT` zostawia media adresowane po id i segmenty żywego strumienia. `MEDIA PUT` z bąblem wpina wiązanie w indeks zapytań.

## 8.2.5

### Packaging hotfix (PyPI)
- **`cynober_paths` w wheel** — brakowało w `py-modules`; PyPI 8.2.4 psuło `import cynober_worlds` / serwer / lore-editor.
- Opublikowane na PyPI (wheel + sdist). Docs: [`docs/SECURITY_CONNECTION.md`](docs/SECURITY_CONNECTION.md), README wersje → 8.2.5.
- Konsumenci: `pip install -U "cynober-db>=8.2.5"` (lore-editor **0.7.9**).

## 8.2.4

### HSL wire + auth hardening (+ backlog)
- `hsl_link` / `hsl_cap` → **HSL1‖AEAD** (nie cleartext JSON); AAD `cynober-hsl-link/cap-v1`.
- Tokeny `auth.json`: **scrypt** (stdlib); legacy SHA256 akceptowane + upgrade przy loginie.
- Lockout: 5 fails / 5 min → 60 s (`LOGIN_LOCKOUT`).
- E2E: `tests.test_peer_tunnel_e2e` (cache tuneli + `SYNC/PULL … Z "@"`).
- Artefakty: `dist/cynober_db-8.2.4*` (twine check OK); upload PyPI wymaga tokenu (`scripts/publish_pypi.ps1`).

### Bezpieczeństwo połączenia
- Gate legacy 1.0 / `simple`: `CYNOBER_ALLOW_LEGACY`, `CYNOBER_ALLOW_SIMPLE`, `CYNOBER_MIN_CRYPTO` (MIN_CRYPTO nie omijane przez shortcut 1.0).
- Gossip ACL na sesji efemerycznej (EXPORT→global reader; SYNC/FETCH→global admin) — bez confused deputy na `peers.json`.
- `METRYKI SERWERA` wymaga global reader gdy auth ON; `ZDROWIE` zostaje liveness.
- Anty-replay: prune po czasie zamiast `clear()` całej pamięci.
- Ostrzeżenia posture + opcjonalny `CYNOBER_SECURE_BOOT=1`.
- Audit `LOGIN` / `LOGIN_FAIL` bez surowego tokenu.
- Suite: `python -m unittest tests.test_security_audit` (mapa 1:1 do audytu).

### GOSSIP FETCH MEDIA + MRC
- `GOSSIP FETCH MEDIA ["id"] Z "peer"` — dociąga blob po `media_ref` (KAFS/MEDIA GET).
- `USTAW KONTEKST` / `POKAŻ KONTEKST`; tracery przy insert gdy kontekst ustawiony.

### Mazur Crystal / Lorentz (standard KarmazynOs)
- Pakiet `mazur_crystal/` — most na Store (+ MRC); `create_mazur_runtime` / `open_mazur_store`.
- **Wheel:** `mazur_crystal*` w `setuptools.packages.find` (wcześniej silent fallback bez mostu).
- Światy i sesje efemeryczne serwera owinięte mostem (`KARMAZYN_MAZUR=0` wyłącza).
- `search_resonance` → Lorentz \(R\), fallback HRR.
- Docs: [`docs/MAZUR_CRYSTAL.md`](docs/MAZUR_CRYSTAL.md), diagram w [`docs/DB_KARMIN_NATIVE.md`](docs/DB_KARMIN_NATIVE.md).

### HSL Faza 6 — wybór peera
- `rank_peers` / `select_peer` / `connect_plan` w `karmazyn_hsl.py` (\(R\) ∉ KDF).
- `resolve_peer`: alias `@` / `AUTO`; `LISTA WĘZŁÓW REZONANS`.
- peers.json: `label`, `energy`; `DODAJ WĘZEŁ … ETYKIETA/ENERGIA`.
- ACL: `LISTA WĘZŁÓW REZONANS` = ta sama bramka co `LISTA WĘZŁÓW` (global reader+).

### Stałe połączenia
- TCP keepalive (klient/serwer); rate-limit nie zamyka sesji.
- Cache tuneli peer (PULL/SYNC/gossip) + liveness/`fileno` + 1× reconnect na `_PeerRpc`.
- `CynoberClient.ensure_connected` sprawdza żywy sock; mid-PUT abort przy padnięciu transportu.
- Testy: `test_persistent_session_many_queries`, `test_query_reconnects_after_dead_sock`.

### Native substrat × światy
- Hydrate KAFD / rollback TX: `apply_bubble_bindings` → `Bubble.bind` (Rust reach-GC).
- `NativeStore._install_extra_cb`: sid→aid przez `_aid` (Mazur `extra_reach` działa na native).
- Test: `test_kafd_hydrate_bindings_survive_settle`.

### Demo / GameStore
- `seed_demo_world(reset=True)` idempotentny; RpcBackend pokazuje prawdziwy błąd (nie sam ROLLBACK).
- `game_memory_demo --world` → `ZAPISZ ŚWIAT` + poprawione podsumowanie trwałości.

## 8.2.3

- **MEDIA LIST "bąbel"** — lista bindingów mediów przy encji (lore-editor `lista_mediow` po RPC).
- **KAFD v2.1 + dziennik KAFS** — append na tick, recovery urwanej klatki, `seal` → tabela w stopce + indeks tick/T (`KTIX`). CRC nagłówka i CAS przy odczycie = błąd. `KAFDReader.from_path` mmap na plain `.kafd`.
- **KAFX** — AES-256-GCM na `.kafd` (HKDF, klucz per świat). Payload dziennika: KX1. Stary XOR ze seedem **tylko odczyt**. `KARMAZYN_KAFD_PLAIN=1` wyłącza kopertę. Moduł `karmazyn_cipher.py`.
- **ThermalLog** (`karmazyn_thermal.py`) — klatki `ThermalFrame` GOP key/delta, `as_of_tick`, `verify_chain`. Memvid / `.mv2` usunięte.
- `Store.tick_count`. Docs: [`docs/KAFD.md`](docs/KAFD.md). Testy: `tests/test_kafd_p15.py`, `tests/test_kafd_p6.py`.

## 8.2.2

### Sesja / bezpieczeństwo
- **KPC** (`karmazyn_key_predict`) — exact ratchet + historia; hook w HSL przy bootstrap i rotacji epoki (nie per-frame).
- **qpredict** (`karmazyn_qpredict`) — interferencja EriAmo, fidelity \(F\); soft **nie** w KDF.
- **L0** — TCP jako Carrier (dziś); QKD = ten sam slot KDF (`karmazyn_qkd`, HSL Paper §6.4). Docs: `docs/SESSION_L0_KPC.md`.

### Klient / serwer
- `CynoberClient.session_info()` — L0, KAFS, HSL, KPC gen/residual.
- `put_media` — czytelne błędy bez KAFS / bez connect.
- Serwer: log `+ KPC(g=…) L0=TCP`; facade `_hsl_link`.
- `ZDROWIE`: `protocol`, `l0_carrier`, `kpc`, `media_kafs`, `server_version=8.2.2`.

### Dystrybucja
- PyPI `cynober-db==8.2.2`.
- Windows: gdy brak PATH do Scripts → `python -m cynober_server`.

## 8.0.x (skrót)

- 8.0.3 — baseline przed KPC (media, ACL, gossip fixes).
- 8.0 — shardy KAFD, manifest-first.
- 8.0.1 / 8.0.2 — poprawki ACL / GOSSIP.

## 7.7

- Gossip PHI, PyPI, capability tokens, QKD adapter slot.
