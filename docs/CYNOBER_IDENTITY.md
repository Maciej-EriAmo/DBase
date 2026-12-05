# Tożsamość węzła i podpisany handshake — Cynober-Secure-1.3

**Status:** DBase (serwer + klienci Python) i klient natywny `karmazyn_cynober` wdrożone · shell płyty (`db kim/znane/zapomnij`, TOFU w PID 1) wdrożone, bramka `boot/linux/qemu_net.ps1` · **Data:** 2026-12-05  
**Zastępuje w handshake'u:** Cynober-Secure-1.2 (faza 0–2). HSL-1.1, RPC, KAFS bez zmian formatu.  
**Dotyczy:** serwer `cynober_rpc.py` / `karmazyn_handshake.py` / `karmazyn_hsl.py`, klient Python `cynober_client.py`, klient natywny `KarmazynOs/native/karmazyn_cynober`, gossip (`peers.json`).  
**Powiązane:** [`SECURITY_CONNECTION.md`](SECURITY_CONNECTION.md), `KarmazynOs/Documents/POSTQUANTUM.pl.md`, `KarmazynOs/Documents/bubble_network_assumptions.md`

---

## 1. Problem (stan 1.2)

| # | Luka | Skutek |
|---|------|--------|
| L1 | ECDH / HSS są anonimowe; bez `KARM_PSK` nic nie wiąże klucza sesji z węzłem | MITM: dwa osobne KEM-y, pełny odczyt i podmiana ruchu |
| L2 | `KARM_PSK` jest jedynym uwierzytelnieniem i jest wspólny dla sieci | każdy posiadacz PSK może udawać dowolny serwer |
| L3 | commit Φ² w `hsl_link` nie jest weryfikowany (wchodzi tylko do `s_target`); `hsl_cap` dowodzi jedynie wspólnego klucza | HSL nie dodaje uwierzytelnienia — MITM też ma oba klucze |
| L4 | caps (faza 0) jawne i niezwiązane z kluczem | downgrade HSS → ECDH przez wycięcie `hss` z listy (blokuje tylko `CYNOBER_MIN_CRYPTO=hss`) |
| L5 | `node_id` w jawnych caps | wbrew deklaracji w `SECURITY_CONNECTION.md` tożsamość węzła widzi podsłuch |

Ta sama klasa błędu co w zgłoszeniu do `extras/crimson_network.py` (commitment z jawnych pól) — por. §11.

## 2. Cele

1. Każdy węzeł ma **prywatny klucz tożsamości**; `node_id` jest jego skrótem, nie losowym napisem.
2. Każda strona **podpisuje transkrypt** całego handshake'u (caps + wiadomości KEM). Zmiana dowolnego bajtu przez MITM = odrzucenie.
3. Klucz sesji wyprowadzany z sekretu KEM **i** transkryptu (HKDF), PSK jako sól — nie `SHA256(klucz ‖ psk)`.
4. Klient **przypina** klucz serwera (z profilu albo TOFU); niezgodność = twarda odmowa.
5. Tożsamość nie leci jawnie: klucze publiczne i podpisy idą pod AEAD.
6. PSK zostaje jako opcjonalna druga warstwa (kontrola wstępu do sieci), nie jako tożsamość.

Poza zakresem 1.3: PKI/CA, unieważnianie kluczy w sieci (gossip), podpisy postkwantowe (§9).

## 3. Model tożsamości (KANON)

Tożsamość węzła to **bąbel `tożsamość_węzła`** w Store (nieśmiertelny, `consolidated_from="__system__"`), z atomami:

| Atom | Treść | Widoczność |
|------|-------|-----------|
| `klucz_tożsamości` | ziarno Ed25519 (32 B) | tajny — zapieczętowany (KAFX, `master.key`) |
| `klucz_publiczny` | 32 B Ed25519 | jawny |
| `node_id` | `hex(SHA256("cynober-node-id-v1" ‖ pk))[:32]` | jawny |

Znane węzły (pinning) to **bąbel `znane_węzły`**: jeden atom na węzeł, id atomu = `node_id`, treść:

```json
{"pk": "<hex 32B>", "alg": "ed25519", "adresy": ["host:port", …],
 "źródło": "profil|tofu|peers", "pierwszy_kontakt": "<ISO>", "ostatni_kontakt": "<ISO>"}
```

Atom pinningu **nie stygnie** do śmierci (reach z bąbla tożsamości): zapomnienie klucza to jawne polecenie (§8), nie rozpad termiczny — inaczej rozpad otwierałby drogę ponownemu TOFU dla atakującego.

**Nośnik (szczegół, nie model):** dopóki DBase poza płytą nie trzyma tych bąbli w Store, serwer i klient Python zapisują je w `data_home` obok `master.key` (`node_key.kafx` — świat KAFX `_tozsamosc_wezla`, `znane_wezly.json`), a natywny klient na płycie — w tym samym katalogu `/data/cynober/`. Zmiana nośnika nie zmienia protokołu.

**Migracja `node_id`:** stary losowy `node_id` (plik `node_id`) przestaje być tożsamością. Przy pierwszym starcie 1.3 węzeł generuje klucz, a stary napis zostaje jako alias w `metadata` bąbla (tylko do logów i `LISTA WĘZŁÓW`).

## 4. Przebieg handshake'u 1.3

```text
S → C   F0s  caps serwera (jawne)                 version, crypto[], hsl, ts, session_id, features, auth:["ed25519"]
C → S   F0c  caps klienta (jawne)                 j.w.  — BEZ node_id
C → S   F1c  KEM klienta                          {"mode":"hss"|"ecdh", "pubkey":…, ["hss_profile":…]}
S → C   F1s  KEM serwera                          {"ack":…} | {"pubkey":…}

        obie strony: shared = KEM(…)  (jak w 1.2: ecdh_key(·) albo HSS finalize)
                     th     = transkrypt(F0s, F0c, F1c, F1s)            §5.1
                     prk    = HKDF-Extract(salt_psk, shared)            §5.2
                     k_auth = HKDF-Expand(prk, "cynober-1.3 auth" ‖ th)

S → C   A_s  AEAD(k_auth, AAD="cynober-auth-v1|server", auth serwera)
        C: weryfikuje podpis, pinning (§6)
C → S   A_c  AEAD(k_auth, AAD="cynober-auth-v1|client", auth klienta)
        S: weryfikuje podpis, polityka klientów (§7)

        th_final  = SHA256(th ‖ len‖A_s_plain ‖ len‖A_c_plain)
        k_session = HKDF-Expand(prk, "cynober-1.3 session" ‖ th_final)

        faza 2 HSL-1.1 jak dziś, z key := k_session
```

Serwer mówi pierwszy w obu fazach jawnych i w uwierzytelnieniu — klient nie ujawnia swojej tożsamości, zanim nie sprawdzi serwera.

### 4.1 Ramka uwierzytelnienia (plaintext przed AEAD)

```json
{"type": "auth", "role": "server", "alg": "ed25519",
 "pk": "<hex 32B>", "node_id": "<hex 32 zn.>", "sig": "<hex 64B>"}
```

`sig = Ed25519.Sign(sk, "cynober-auth-v1\0" ‖ role ‖ "\0" ‖ th)`, gdzie `role ∈ {"server","client"}`.

Odbiorca sprawdza kolejno, odrzucając przy pierwszym błędzie:
1. `type == "auth"`, `role` = oczekiwana rola drugiej strony (blokuje odbicie własnej ramki),
2. `alg` ∈ algorytmów ogłoszonych w `auth` obu caps,
3. `node_id == hex(SHA256("cynober-node-id-v1" ‖ pk))[:32]`,
4. podpis nad `th` obliczonym **lokalnie** (nigdy nie przesyłanym),
5. pinning / polityka (§6, §7).

Szyfrowanie: istniejące `seal()/open()` (nonce 12 B ‖ AES-256-GCM) z kluczem `k_auth`. Ramka na drucie: `"AUT1" ‖ nonce ‖ AES-GCM`. JSON ramki: `sort_keys`, separatory `(",", ":")` — ale odbiorca go tylko parsuje, do `th_final` wchodzą bajty, jak przyszły.

## 5. Kryptografia

### 5.1 Transkrypt

`th` liczony z **surowych bajtów ramek** dokładnie tak, jak przeszły przez gniazdo (ciało ramki bez 4-bajtowego nagłówka długości) — bez ponownej serializacji JSON, więc Python i Rust nie muszą się zgadzać co do kanonicznej formy.

```text
th = SHA256( "cynober-1.3-th\0"
           ‖ u32be(len F0s) ‖ F0s
           ‖ u32be(len F0c) ‖ F0c
           ‖ u32be(len F1c) ‖ F1c
           ‖ u32be(len F1s) ‖ F1s )
```

Implementacje muszą zachować odebrane i wysłane bajty tych czterech ramek. Python: `_TranscriptRecorder` owija gniazdo i zapisuje wszystko, co przez nie przejdzie w fazach 0–1 — protokół idzie krok po kroku, więc obie strony zapisują ten sam ciąg.

**Uwaga:** `k_auth` zależy od `th`, więc zmieniony transkrypt (np. wycięty `hss`) wychodzi już jako błąd AEAD ramki `A_s` („PSK albo transkrypt niezgodny”), zanim dojdzie do weryfikacji podpisu. Podpis jest drugą linią: chroni przed MITM, który zna `shared` (dwa osobne KEM-y).

### 5.2 Harmonogram kluczy

```text
salt_psk  = SHA256("cynober-psk-v1\0" ‖ KARM_PSK)   gdy PSK ustawiony
          = 32 × 0x00                                gdy brak
prk       = HKDF-Extract(SHA-256, salt = salt_psk, ikm = shared)
k_auth    = HKDF-Expand(prk, "cynober-1.3 auth\0"    ‖ th,       32)
k_session = HKDF-Expand(prk, "cynober-1.3 session\0" ‖ th_final, 32)
```

Rozjazd PSK objawia się błędem AEAD na `A_s` (klient) — komunikat: „PSK albo transkrypt niezgodny”.

### 5.3 Co to zamyka

| Luka | Mechanizm |
|------|-----------|
| L1, L2 | podpis kluczem prywatnym węzła nad `th`, który zawiera klucze KEM obu stron |
| L3 | HSL dostaje `k_session` już uwierzytelniony; commit Φ² zostaje kontekstem pryzmatu (nie dowodem) — zgodne z HSL-1.1 |
| L4 | `F0s`/`F0c` w `th` → wycięcie `hss` z caps psuje podpis |
| L5 | `node_id` i `pk` tylko w `A_s`/`A_c` pod AEAD |

Pozostaje: aktywny MITM przy **pierwszym** kontakcie TOFU (§6) i ujawnienie `pk` serwera aktywnemu atakującemu (serwer odpowiada każdemu — akceptowane).

## 6. Pinning po stronie klienta

Źródła klucza serwera, w kolejności:

0. **Jawny pin** (`server_pk` z wywołania / `peers.json`, potem `CYNOBER_SERVER_PK` z profilu) — sprawdzany przed wszystkim innym.
0. **Ten sam węzeł**: serwer podpisał się kluczem tego węzła (wspólny `data_home`) → zaufany bez pinu (`source: "self"`). Tylko właściciel klucza prywatnego może tak się podpisać.
1. **Profil** (`client.json`, aktywny profil): `"server_pk": "<hex>"` albo `"server_node_id": "<hex>"`. Niezgodność = odmowa.
2. **Bąbel `znane_węzły`**: wpis z adresem `host:port` lub `node_id`. Niezgodność = odmowa.
3. **TOFU**: brak wpisu.
   - interaktywnie (shell płyty, `cynober_client.py` w terminalu): pokaż odcisk (§8) i zapytaj `[t/N]`; tak → zapisz atom ze `źródło: "tofu"`,
   - nieinteraktywnie (agent, skrypt, gossip): **odmowa**, chyba że `CYNOBER_TOFU=accept`.
   - `CYNOBER_REQUIRE_PIN=1` wyłącza TOFU całkowicie.

Komunikat przy niezgodności (nigdy automatyczne nadpisanie):

```text
[!!] Klucz serwera 10.0.2.2:8080 się zmienił.
     Znany:    k1:7f3a-91c2-…  (tofu, 2026-12-01)
     Odebrany: k1:0b44-e2d9-…
     Możliwy atak albo reinstalacja serwera. Połączenie odrzucone.
     Jeśli zmiana jest zamierzona: db zapomnij 10.0.2.2:8080
```

**Ochrona przed downgrade wersji:** jeśli dla serwera istnieje wpis w `znane_węzły`, klient **odmawia** połączenia w wersji < 1.3 (serwer, który już raz się podpisał, nie może „zapomnieć” jak).

## 7. Polityka po stronie serwera

Klient zawsze wysyła `A_c` (każdy węzeł ma klucz). Serwer decyduje, co z nim zrobić:

| `CYNOBER_CLIENT_AUTH` | Skutek |
|----|----|
| `open` (domyślnie) | podpis musi być poprawny; dowolny `pk` przyjęty; `node_id` trafia do audytu i `LISTA WĘZŁÓW` |
| `known` | `pk` musi być w `znane_węzły` serwera (dodawane poleceniem admina) |

`auth.json` może przypisać użytkownikowi listę `pk`; wtedy `ZALOGUJ` jest wymagane **i** musi pochodzić z jednego z tych kluczy (drugi czynnik). Bez wpisu `pk` — jak dziś.

`CYNOBER_SECURE_BOOT=1` na publicznym bindzie dodatkowo odmawia startu, gdy `CYNOBER_ALLOW_UNAUTH=1` (§10).

## 8. Odcisk i polecenia

Odcisk: `"k1:" + grupy po 4 znaki hex z SHA256("cynober-fp-v1" ‖ pk)[:10]` → `k1:7f3a-91c2-0e5b-44d1-a8f0`.

| Gdzie | Polecenie | Działanie |
|-------|-----------|-----------|
| serwer, KarminQL | `TOŻSAMOŚĆ WĘZŁA` | `node_id`, odcisk, alg — bez logowania (publiczne) |
| serwer, start | linia startowa | `[Φ-ID] k1:… (node_id …)` |
| shell płyty | `db kim` | odcisk własny i serwera bieżącej sesji |
| shell płyty | `db znane` | lista atomów `znane_węzły` |
| shell płyty | `db zapomnij <host:port\|node_id>` | usuwa atom pinningu (jawnie, z potwierdzeniem) |
| klient Python | `--server-pk`, `trust`, `forget` | j.w. |

## 9. Postkwantowość

KEM w trybie HSS już jest postkwantowy; podpis Ed25519 nie. Uwierzytelnienie musi się bronić **w chwili połączenia** (nagrany ruch nie pozwala później podszyć się pod sesję, która już się odbyła), więc klasyczny podpis jest akceptowalny w 1.3, a poufność chroni HSS.

Pole `alg` i lista `auth` w caps są przygotowane na hybrydę **`ed25519+mldsa65`** (oba podpisy nad tym samym `th`, oba muszą przejść) — realizacja punktu „Dilithium” z `POSTQUANTUM.pl.md` w 1.3.x, gdy obie strony mają ML-DSA (Rust: crate `ml-dsa`; Python: `oqs`, gdy dostępny). Wybór: najsilniejszy `alg` wspólny dla obu `auth[]`; lista jest w `th`, więc nie da się jej obniżyć.

## 10. Zgodność i wdrożenie

- Caps 1.3: `"version": "Cynober-Secure-1.3"`, nowe pole `"auth": ["ed25519"]`, brak `node_id`.
- **Klient 1.2 nie połączy się z serwerem 1.3:** serwer mówi pierwszy, a klient 1.2 odrzuca nieznany napis wersji. Zgodność wstecz po stronie serwera jest więc martwa — każdy klient (w tym natywny `karmazyn_cynober`) musi przejść na 1.3.
- Klient 1.3 → serwer 1.2/1.1/1.0: tylko przy `CYNOBER_ALLOW_UNAUTH=1` (lab) i nigdy dla adresu z wpisem w `znane_węzły` (§6, „możliwy downgrade”).
- Serwer 1.3 ← caps 1.1/1.2 (klient wymuszający starszą wersję): tylko przy `CYNOBER_ALLOW_UNAUTH=1`; `CYNOBER_SECURE_BOOT=1` na publicznym bindzie odmawia startu z tą flagą.
- 1.0 (legacy) — bez zmian: tylko `CYNOBER_ALLOW_LEGACY`.
- Gossip: `peers.json` dostaje `pk` przy każdym peerze (`DODAJ WĘZEŁ "n" HOST "h" PORT p … KLUCZ "<pk hex | node_id>"`); replikacja i gossip przekazują go jako jawny pin. Peer bez `pk` → odmowa (nieinteraktywne TOFU), chyba że to ten sam węzeł albo `CYNOBER_TOFU=accept`.

Kolejność prac:

1. ✅ **DBase (Python):** `karmazyn_identity.py` (tożsamość, odcisk, pinning, polityka), transkrypt i faza auth w `cynober_rpc.perform_handshake`, HKDF zamiast `apply_psk` (1.3), polecenie `TOŻSAMOŚĆ WĘZŁA`, odcisk w linii startowej serwera, posture `CYNOBER_ALLOW_UNAUTH`.
2. ✅ **Klienci Python:** `cynober_client.CynoberClient(server_pk=, trust_prompt=)`, `session_info()` z `authenticated` / `server_fingerprint` / `trust_source`; `Cynober_db.py` pyta o TOFU w terminalu; profil `server_pk` → `CYNOBER_SERVER_PK`.
3. ✅ **Klient natywny** `karmazyn_cynober`: `src/identity.rs` (KAFX bajt w bajt z `karmazyn_cipher`, Ed25519 `ed25519-dalek`, `znane_wezly.json` w tym samym formacie), `Client::connect_with(…, &Trust)`, `SessionInfo.server: Option<PeerIdentity>`; wektory z `VECTORS` w testach crate'a; `cross/live_check.py` — 15 scenariuszy na żywym serwerze Python. Shell: `db connect` pyta o odcisk tylko na terminalu (bez niego odmowa), `db kim/znane/zapomnij`, odcisk i źródło zaufania w `db info`; `agent` nie łączy się sam (używa otwartego `db`). Bramka QEMU `qemu_net.ps1`: TOFU → przypięty → zapomnij.
4. ✅ **Gossip / replikacja:** `pk` w `peers.json`, `KLUCZ` w `DODAJ WĘZEŁ`.
5. Aktualizacja `SECURITY_CONNECTION.md` (postawa produkcyjna: `CYNOBER_REQUIRE_PIN=1` u klientów, `CYNOBER_CLIENT_AUTH=known` dla gossip).

## 11. Testy (bramka)

Python: `tests/test_identity_13.py` (wektory w `VECTORS`, sprawdzone niezależnie przez `cryptography` HKDF). Natywnie: te same wektory w `native/karmazyn_cynober` + cross z serwerem Python:

| Test | Oczekiwanie |
|------|-------------|
| uczciwa para, ECDH i HSS, z PSK i bez | handshake OK, `k_session` równe po obu stronach |
| MITM-proxy (dwa KEM-y, przekazuje auth) | klient odrzuca: podpis nad innym `th` |
| proxy wycina `hss` z `F0s` | odrzucenie podpisu (downgrade) |
| podmiana `pk` serwera przy wpisie w `znane_węzły` | odmowa, wpis nietknięty |
| `node_id` niezgodny z `pk` | odmowa |
| odbicie: klient dostaje własną `A_c` jako `A_s` | odmowa (`role`) |
| rozjazd PSK | błąd AEAD na `A_s`, czytelny komunikat |
| serwer 1.2 po wcześniejszym pinningu 1.3 | odmowa |
| `CYNOBER_CLIENT_AUTH=known`, obcy klient | odmowa |
| nieinteraktywny TOFU bez `CYNOBER_TOFU=accept` | odmowa |
| wektory: `th`, `prk`, `k_auth`, `k_session`, odcisk dla stałych wejść | identyczne w Pythonie i Rust |

## 12. Crimson (KarmazynOs `extras/`)

`extras/crimson_network.py` / `crimson_diag.py` mają ten sam błąd (commitment z jawnych `phi2_bytes`, KEM niezwiązany z tożsamością). Nie są używane przez natywny system. Decyzja: przenieść na ten sam schemat (klucz z bąbla `tożsamość_węzła`, podpis transkryptu) albo oznaczyć jako archiwum i usunąć z `extras/`. Do czasu decyzji `crimson_diag` nie może raportować „Φ-ID autentyczny”.
