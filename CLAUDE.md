# Projektkontext für Claude Code

Home-Assistant-Add-on (ein einziges), das die HACS-Integration
homeassistant-stellantis-vehicles und deren Playwright-OAuth-Worker in einem
Container zusammenfasst. Fahrzeuge kommen per MQTT Discovery nach HA.

## Regeln
- `stellantis_vehicles/app/stellantis_vehicles/` ist unveränderter Upstream-Code
  (siehe UPSTREAM.md dort). Nicht editieren — fehlende HA-Symbole in
  `app/hass_shim/` nachrüsten. Ausnahme: `base.py` ist eigen.
- Kein Code aus `homeassistant-stellantis-vehicles-worker-v2` übernehmen (keine Lizenz);
  `app/oauth_browser/` ist Clean-Room und bleibt es.
- Inline-Kommentare im Code auf Englisch. Nutzerseitige Doku (README.md, DOCS.md, CHANGELOG.md,
  config.yaml-Beschreibung) auf Englisch; interne Doku (CLAUDE.md, docs/PLANUNG.md) auf Deutsch.
- Base-Image Debian (Playwright braucht glibc), Images werden per CI vorgebaut.

## Weitere Doku
- `docs/PLANUNG.md`: vollständiges Planungsprotokoll mit Analyse, Entscheidungen, Risiken
- `stellantis_vehicles/DOCS.md`: Nutzerdoku (englisch) inkl. MQTT-Topic-Schema

## Aufbau der Bridge (Schritt 1, fertig)
- `app/stellantis_vehicles/base.py`: Port der allgemeinen Hälfte des Upstream-Coordinators (Polling,
  updatedAt-Vergleich, Leerantworten, Command-History, `send_command`, ABRP). Kein HA. Seit 0.3.0 beerbt der
  **unveränderte** `client/psa/coordinator.py` diese Klasse (Kommandos, Wartung, Ladelimit, letzte Fahrt, MQTT-Events)
  — Signaturen und Hooks müssen zu Upstreams `base.py` passen (Liste im Docstring).
  `_sensors` ist der gemeinsame Zustand mit der Bridge — gleiche Ein-Zyklus-Verzögerung wie Upstream.
  Stand Upstream 2026.12.1 (3c21832). Befehlssperre `pending_action` 180 s, nicht gesendete Befehle werfen
  `HomeAssistantError`, `async_request_refresh` entprellt (10 s) nach Einstellungsänderungen.
  Bewusste Abweichung: unerwartete Fehler in `after_async_update_data` (außer Auth) werden nur geloggt, sonst ginge der
  abgerufene Status verloren und jeder weitere Abruf scheiterte erneut.
- `app/bridge/client.py`: `AddonVehicles`, alle Abweichungen vom Upstream-Client: Fehler der Wartungsabfrage behalten die
  alten Werte; Klimaprogramme werden aus `preconditionning` nach `preconditioning` übernommen (Upstream liest seit 391a8d8
  nur noch Letzteres, sonst würden Klima-Befehle die Programme im Auto mit Leerwerten überschreiben); MQTT-Live-Updates aus
  (`mqtt_live_updates: False`, Event-Topic nicht abonniert); `sys.modules`-Alias für `stellantis_vehicles.otp.*`, weil
  OTP-Pickles von vor 0.3.0 diesen Modulpfad enthalten. Alias nicht entfernen, sonst brauchen Nutzer eine neue SMS.
- `app/bridge/entities.py`: Ersatz für die Upstream-Plattformdateien. Jede Entity kennt Discovery-
  Felder, `update()` (Wert aus `coordinator.data`, schreibt `_sensors`) und `handle_command()`.
  Reihenfolge = Upstream-PLATFORMS (binary_sensor vor sensor!), sonst hinkt `last_charge` nach.
- `app/bridge/mqtt_bridge.py`: paho-Client, Discovery pro Entity, State/Attribute/Availability,
  Command-Dispatch (seriell). paho-Callbacks laufen im Netzwerk-Thread → `run_coroutine_threadsafe`.
  `on_coordinator_update` macht vor dem ersten erfolgreichen Abruf (`coordinator.data` leer) keine Entity-Updates:
  Upstream legt Entities erst nach dem ersten Refresh an, bei uns kämen sonst Listener-Aufrufe mit leeren Daten an
  (fehlgeschlagener erster Abruf; seit 7f75d7d auch der MQTT-Connect, den der erste Abruf selbst auslöst) und
  würden z. B. einen gespeicherten laufenden `last_charge` beenden.
- Abweichungen zu Upstream, durch MQTT erzwungen: keine `time`-Plattform → `battery_charging_start`
  ist ein `text` mit `HH:MM`; number/switch/text/last_charge persistieren in der Stored Config
  (`/data/config_entry.json`, Knoten `vehicles.<vin>`); Topics/unique_ids enthalten die Komponente,
  weil `battery_charging_limit` als number *und* switch existiert. `default_entity_id` braucht HA ≥ 2025.10.
- Offline-Test: `cd stellantis_vehicles && ../.venv/Scripts/python tests/smoke_bridge.py`
  (Fake-Client + Recorder statt paho, 96 Checks). Vor jeder Änderung an Bridge/Coordinator laufen lassen.
- `tests/smoke_client.py`: OAuth-Tausch/-Refresh, MQTT-Token-Fallback, UTC-Zeiten, altes OTP-Pickle
  (`tests/fixtures/otp_0.2.8.pickle`, mit 0.2.8 erzeugt, ohne Kontodaten).

## Ingress-UI (Schritt 2, fertig)
- `app/web/setup.py`: `SetupFlow` = Ersatz für die Upstream-`config_flow.py`, ohne HTML. Schritte
  `login` → `otp` → `done`, abgeleitet aus der Stored Config (`_derive_step`). Lange Aktionen
  (Chromium-Login, Token-Requests) laufen als Task, die Seite pollt (`meta refresh`, solange `busy`).
  Speichert exakt die Upstream-Entry-Felder (`oauth`, `mqtt`, `customer_id`, `remote_commands`,
  `notifications`, `anonymize_logs`, `mobile_app`, `country_code`) über `_store()` = `save_config` +
  `update_stored_config`. Fehlertexte aus `translations/<lang>.json` (`config.error.*`).
- `app/web/server.py`: eine Seite `/`, rendert je nach Schritt; POST-Endpunkte `login`, `otp`, `sms`,
  `remote/disable`, `remote/reconfigure`, `reauth`, `notifications/dismiss`; `GET /api/state`, `/health`.
  Nur relative URLs (Ingress-Proxy). `state["vehicles"]` erwartet Dicts `{vin, type, ok, updated_at}`.
- Stolpersteine: `hass_notify()` schweigt ohne `notifications: true` in der Stored Config → Flow persistiert
  die Defaults im Konstruktor; `get_otp_code()` macht `os.mkdir` auf `<config>/.storage/<domain>` →
  `.storage` wird vor dem OTP-Schritt angelegt; `reconfigure` setzt `remote_commands=False`, daher `_force_otp`.
- Offline-Test: `tests/smoke_web.py` (aiohttp-TestClient, Fake-Client, 46 Checks).

## Runtime (Schritt 3, fertig)
- `app/runtime.py`: `Runtime.start()` = Rest von Upstream-`async_setup_entry`: `scheduled_tokens_refresh` →
  `get_user_vehicles` → `prune_stored_vehicle_configs` → Coordinator je Fahrzeug → `bridge.attach` →
  `stagger_first_poll` → `coordinator.start()`. Idempotent; API-Fehler → Retry nach 60 s; Auth-Fehler
  (`coordinator.on_auth_failed`) → `flow.reauth()` + Notification, nach Neu-Login startet `on_configured`
  die gestoppten Coordinators wieder (`coordinator.start()` startet beendete Loops neu).
  `_auth_failed` meldet nur einmal (`_login_required`), bis `start()` Tokens + Fahrzeugliste wieder erfolgreich holt:
  Upstream versucht ein abgelehntes Refresh-Token alle 30 min erneut und ruft jedes Mal `async_start_reauth`
  (in HA ein einziger offener Flow, bei uns sonst ERROR + Notification alle 30 min, live gesehen 13.–15.10.2026).
  Auslöser dort: Refresh-Request lief nach 60 s in den Timeout, der Retry bekam `invalid_grant` — vermutlich hat
  der IdP das Refresh-Token beim ersten Request schon rotiert (Antwort verloren). Upstream-Verhalten, nur Neu-Login hilft.
  Seit 0.2.6 automatischer Neu-Login: `flow.can_relogin` (browser-Modus + E-Mail/Passwort in den Optionen) →
  `flow.relogin()` (unbeaufsichtigt, ohne SMS-Schritt, ruft `on_complete` → `runtime.start()`), Backoff
  `RELOGIN_DELAYS` (0, 15 min, 1 h, 6 h, dann täglich). `OauthLoginRejected` (dokumentierte Gigya-Codes, in beiden
  `login.py`-Kopien) stoppt die Versuche (Kontosperre vermeiden). Erfolg: `start()` löscht `_login_required`,
  bricht den Timer ab, entfernt die Notification. Fernbefehle, die Upstream wegen des Auth-Fehlers abgeschaltet hat,
  bleiben aus (SMS nötig). Seit 0.2.7: Zähler, Zeitpunkt des letzten Versuchs und abgelehnte Zugangsdaten
  (`flow.credentials_id`, SHA-256) liegen in `/data/relogin_state.json` — Neustart wiederholt weder einen abgelehnten
  Login noch beginnt der Backoff neu (Reset erst nach `RELOGIN_RESET_S` = 2 Tage ohne Versuch; Wartezeit zählt ab
  dem letzten Versuch). `OauthLoginRejected.permanent` nur für 403041/403042/403044 (`LOGIN_PERMANENT_CODES`) →
  Ergebnis `rejected` (Stopp); alle anderen Ablehnungen inkl. `#failedLogin` → `blocked` (weiter ab 6-h-Stufe).
  `start()` löscht `_login_required` nicht, wenn der eigene Token-Refresh gerade einen Auth-Fehler gemeldet hat
  (`_auth_failures`-Zähler). Login `ok` + API-Fehler → kein weiterer Browser-Login, `start()`-Retry genügt.
  `flow.reauth(required=True)` nur aus der Runtime; der Button „Neu anmelden“ setzt `_reauth_pending` nicht.
  `_finish_login` fragt die SMS nur an, wenn `_derive_step()` OTP ergibt (gespeichertes `remote_commands: false` → fertig).
  Offen aus dem Review: MQTT/OTP-Auth-Fehler laufen über denselben `_auth_failed`-Pfad und lösen einen (nutzlosen)
  OAuth-Login aus. `SetupFlow._reauth_pending` hält den Login-Schritt offen, bis ein Login gelingt
  (sonst fiel ein fehlgeschlagener Versuch wegen des noch gespeicherten toten Tokens auf „done“ zurück).
- `app/main.py`: MQTT-Zugang aus `options.mqtt` oder `STELLANTIS_MQTT_*` (Supervisor-Service via `run`);
  ohne Broker läuft alles, nur ohne Publishing. `ADDON_VERSION` kommt aus `BUILD_VERSION` (Dockerfile).
- Offline-Test: `tests/smoke_runtime.py`.

## Erkenntnisse aus dem echten Login (05.09.2026)
- Die Playwright-Headless-Shell wird vom Stellantis-IdP erkannt: Gigya-Login klappt, aber der
  ForgeRock-Schritt `POST /am/json/authenticate` endet nach 30 s auf `#failedLogin`. Mit echtem
  Chromium im neuen Headless-Modus (`channel="chromium"`, kein gefälschter UA) kommt der Code.
- `browser.close()` hängt unter Windows/Python 3.14 grundsätzlich → alle Teardown-Schritte sind auf
  10 s begrenzt, `pw.stop()` räumt auf. Im Linux-Container nicht beobachtet.
- Diagnose ohne Add-on: `python app/oauth_browser/login.py --email …` (fragt Passwort ab, listet URLs).

## Docker (Schritt 4, lokal verifiziert 05.09.2026)
- Lokaler Build (Docker Desktop, amd64): `docker build --build-arg BUILD_VERSION=0.1.0 -t stellantis-vehicles:dev stellantis_vehicles`
  (`BUILD_FROM` hat einen amd64-Default; der HA-Builder überschreibt ihn). Build ~2 min, Image **1,92 GB**
  (volles Chromium + Headless-Shell + X11/GTK-Libs; die 600 MB aus der Planung waren zu optimistisch).
- Im Container: `channel="chromium"` startet (151.0.7922.34), s6-Start liefert nach ~7 s `/health`.
  Ohne Supervisor meckert bashio im `run`-Skript („Could not resolve host: supervisor") — harmlos.
- Test-Setup: temporäres `/data` mit `options.json` mounten, `docker run -d -p 8099:8099 -v <dir>:/data …`;
  Chromium-Check per `docker run --rm --entrypoint python3 … /data/chromium_check.py`.
- `.dockerignore` hält `data/` (Tokens, OTP-Pickle) und `tests/` aus dem Build-Kontext.

## CI / GHCR (Schritt 5, 05.09.2026)
- Repo `ktaubmann/StellantisHAAddon`, `origin` gesetzt, GitHub-CLI (`C:\Program Files\GitHub CLI\gh.exe`)
  ist als Repo-Owner angemeldet (Scopes repo/workflow, **kein** read:packages → Paketliste per API geht nicht;
  Sichtbarkeit stattdessen per anonymem `docker manifest inspect ghcr.io/ktaubmann/stellantis-vehicles-<arch>:0.1.0` prüfen).
- Erster Workflow-Lauf (Run 33984930360) grün: amd64 2 min, aarch64 7 min. Images:
  `ghcr.io/ktaubmann/stellantis-vehicles-{amd64,aarch64}:0.1.0` (+ `latest`).
- Repo und beide Pakete sind seit 05.09.2026 **public** (anonymer Manifest-Zugriff verifiziert, ~540/573 MB
  komprimiert). Paket-Sichtbarkeit ist eine eigene Einstellung je Paket:
  `https://github.com/users/ktaubmann/packages/container/<paket>/settings` → Change visibility.
- Der GitHub-Account hieß früher `taubenhorst`. GHCR leitet nicht um: die alten Pakete unter
  `ghcr.io/taubenhorst/…` liefern anonym 403, `image:` in den config.yaml zeigt deshalb auf `ghcr.io/ktaubmann/…`
  (0.2.0 dort anonym abrufbar, geprüft 08.10.2026).

## Mehrsprachigkeit
- Alle 15 Upstream-Übersetzungen sind vendored (seit da32364 inkl. `sl`); der Shim-Loader (`hass_shim/.../translation.py`) legt
  die gewählte Sprache über die englische Basis (fehlende Schlüssel → Englisch, nicht → Schlüsselname),
  kennt Aliase (`cs`→`cz`, `nb-NO`, `pt-BR`) und Regionalcodes (`fr-FR`→`fr`). `config.yaml` bietet alle 15 an.
- Der Chromium-Login nutzt das Locale der App-Konfiguration (`stellantis.get_config("locale")`, z. B. `de-DE`).
- Eigene UI-Texte (`web/server.py`, `web/setup.py`) sind weiterhin nur de/en; andere Sprachen sehen Englisch.
- Test: `tests/smoke_i18n.py`.

## Zweites Add-on: stellantis_login_worker
Schlanker Login-Dienst für alle, die die HACS-Integration behalten und nur deren
"Login service URL" auf die eigene Box zeigen lassen wollen. Bewusst ein zweites Add-on im
selben Repository (eine Store-URL für beides), kein eigenes Repo.
- `app/server.py`: aiohttp, spricht das Wire-Format des Community-Dienstes `worker-v2`
  (`POST /` → `{"code": …}`, `GET /health`) und ist damit ein Drop-in-Ersatz. Vertrag verifiziert
  gegen `stellantis.py:get_oauth_code` der Integration: Body `{url, email, password}`, Timeout 300 s,
  die Antwort muss `code` enthalten.
- `app/login.py`: **Kopie** von `stellantis_vehicles/app/oauth_browser/login.py` ohne Diagnose-CLI.
  Kein gemeinsames Modul, weil der HA-Builder je Add-on-Ordner einen eigenen Build-Context nutzt.
  Bei Änderungen am Login-Flow beide Kopien pflegen.
- Aus `worker-v2` stammt **kein** Code — das Repo hat keine Lizenzdatei, also alle Rechte vorbehalten.
- `boot: manual`, Port 3000, ein Login zur Zeit (Lock), Chromium pro Request auf und wieder zu.
- Ab 0.2.0 Supervisor-Discovery (`app/discovery.py`): beim Start `GET /addons/self/info` → `hostname`,
  dann `POST /discovery` mit `service: stellantis_vehicles`, `config: {host, port: 3000}`. Braucht nur
  `discovery:` in der config.yaml (kein `hassio_api`, `/discovery` und `/addons/self/*` sind freigegeben;
  der Supervisor prüft Service-Namen nicht mehr gegen eine Liste). HA macht daraus einen Config-Flow
  `source=hassio` für die Domain; die Upstream-Integration braucht dafür `async_step_hassio` (eigener PR).
  Der Supervisor listet Meldungen nur für gestartete Add-ons. Host-Port 3000 ist seit 0.2.0 standardmäßig
  aus (`null`), HA erreicht den Worker intern.
  Live auf dem Pi verifiziert (24.09.2026): Meldung kommt an, Flow `hassio_confirm` erscheint, Bestätigen setzt
  `oauth_code_url` im Entry, erneutes Melden nach Worker-Neustart wird vom Supervisor dedupliziert (gleiche UUID).
  Ohne installierte Integration loggt HA `IntegrationNotFound` als ERROR (HA-Verhalten, in DOCS dokumentiert).
  Review MoellerDi zu PR #645 (25.09.2026): `flow_title` ist `{name}` (gilt für alle Flow-Karten der Domain, Reauth
  liefert nur `name` → `{addon}` gab „Translation Error“); Bestätigen stellt nur Accounts mit Standard-Dienst
  (`oauth_code_url` fehlt oder = `OAUTH_CODE_URL`) um, eigene Worker bleiben. Kein Account mehr umzustellen →
  `already_configured`, damit die Karte beim Discovery-Replay nach jedem Neustart nicht wiederkommt.
- Test: `stellantis_login_worker/tests/smoke_worker.py` (28 Checks, ohne Netz, inkl. Fake-Supervisor).
- CI-Matrix ist jetzt zweidimensional (arch × addon), Image `stellantis-login-worker-{arch}`.

## Stand
Schritte 1–5 umgesetzt: Bridge, UI, Runtime, lokaler Build, CI-Build für beide Architekturen, Review-Fixes.
Echter Login + Statusabruf des e-Rifters verifiziert. Repo/Pakete public.
Add-on 0.2.0 (25.09.2026): Upstream auf develop da32364 gehoben (Schritte 1–4: Vendor+Shim, base.py, Bridge,
Release). Offline-Tests grün, live auf dem Pi noch nicht gelaufen.
Zweites Add-on `stellantis_login_worker` 0.2.0 (mit Supervisor-Discovery) — HTTP-Vertrag getestet, live noch nicht gelaufen.
0.2.1 (08.10.2026, beide Add-ons): nur Image-Pfad/Links auf `ktaubmann` (Nutzer bekam 403 von `ghcr.io/taubenhorst`).
0.2.2 (09.10.2026, beide Add-ons): PRs #1/#2 von FiraSenax plus eigene Review-Fixes. Abhängigkeiten mit Hashes
(`requirements.in` → `requirements.txt`, `docs/DEPENDENCIES.md`), Playwright 1.63, Build per `build-image`-Action
(liest `build.yaml`, `latest` nur von main/Tags). Login: `timeout` je Seitenschritt, Gesamtfrist 240 s
(`LOGIN_DEADLINE_S`), Notbremse 255 s beim Aufrufer; nur `OauthBrowserError(public=True)` geht an Nutzer;
nur dokumentierte Gigya-Codes brechen ab; Worker antwortet bei parallelem Login mit 429.
Echter Login mit Playwright 1.63 auf aarch64 noch nicht verifiziert.
0.2.3 (10.10.2026, nur stellantis_vehicles): Upstream auf develop 7f75d7d (2026.10.1-beta.1) gehoben. Shim brauchte keinen neuen
Import; Bridge prüft `_mqtt_connected` wie Upstream. Offline-Tests grün, live noch nicht gelaufen.
0.2.4 (14.10.2026, nur stellantis_vehicles): Fix der 0.2.3-Regression — keine Entity-Updates vor dem ersten Abruf
(Neustart während des Ladens beendete `last_charge`). Release-Workflow mit eigenem Tag-Präfix für den Worker.
0.2.5 (15.10.2026, nur stellantis_vehicles): „Neu-Login nötig“ wird nur einmal gemeldet statt alle 30 min.
0.2.6 (15.10.2026, nur stellantis_vehicles): automatischer Neu-Login mit den Zugangsdaten aus den Optionen
(browser-Modus), Backoff, Stopp bei Ablehnung. Live noch nicht gelaufen.
0.2.7 (14.11.2026, nur stellantis_vehicles): Review-Fixes zum automatischen Neu-Login (persistenter Backoff und
Ablehnungsstatus, temporäre vs. dauerhafte Ablehnung, hängende Zustände im Flow). Worker-`login.py` synchron gehalten,
ohne Versionssprung (Verhalten dort unverändert). Live noch nicht gelaufen.
0.2.8 (21.12.2026, nur stellantis_vehicles): Sicherheits-Update aus dem wöchentlichen pip-audit — Pillow 13.0.0
(`requirements.in` jetzt `Pillow==13.*`), certifi 2026.11.20. Gezielt per `--upgrade-package` neu kompiliert, damit
Playwright/Chromium unverändert bleiben (kein erneuter Login-Test nötig).
0.3.0 (22.12.2026, nur stellantis_vehicles): Upstream auf 2026.12.1 (3c21832) gehoben, nur PSA-Client. Offline-Tests grün.
Live auf dem Pi verifiziert (23.12.2026): Update von 0.2.8, Fernbefehl ohne neue SMS (altes OTP-Pickle lädt), echter Login
(Code-Tausch im Form-Body). Tag/Release `v0.3.0` auf c798450.
0.3.1 / Worker 0.2.3 (23.12.2026): nur aiohttp 3.14.5 (Dependabot #6/#7, Lockfiles gezielt neu kompiliert,
Playwright/Chromium unverändert). Offline-Tests grün, live noch nicht gelaufen.
0.3.2 (23.12.2026, nur stellantis_vehicles): geänderte Optionen `mobile_app`/`country_code` wirken beim Neustart
(`SetupFlow._apply_app_options` → `AddonVehicles.switch_app`: verwirft oauth/mqtt/customer_id, Fahrzeugeinstellungen bleiben;
ungültige Werte behalten den Login). Login-Benachrichtigungen in `runtime.py` de/en statt nur Deutsch. Live noch nicht gelaufen.
0.3.3 (24.12.2026, nur stellantis_vehicles): Feedback aus Issue #38 — Fahrzeugbild und `www`-Warnung.
`AddonVehicles.resize_and_save_picture` speichert nach `/homeassistant/www` (Shim `Config.path("www")` → `ha_config_dir`) und
liefert eine absolute URL: HA validiert `entity_picture` in der MQTT-Discovery mit `cv.url`, `/local/…` würde die ganze
Entity verwerfen, und als Attribut ist es gesperrt. Basis-URL aus `.storage/core.config` statt per API, weil das Add-on
vor HA Core startet (`startup: services`). Ohne `www` oder URL bleibt die Hersteller-URL. Live noch nicht gelaufen.
Dazu pycryptodome 4.8.0 (Dependabot #36, Lockfile neu kompiliert): simulierte OTP-Aktivierung und Code-Erzeugung mit 3.24.0
und 4.8.0 identisch, OTP-Pickles laden in beide Richtungen.
0.3.4 (25.12.2026, nur stellantis_vehicles): Namen/Erklärungen der Optionen in `translations/{de,en}.yaml` (liest der Supervisor
aus dem Repo; neue Option in `config.yaml` → dort ergänzen, `smoke_i18n.py` prüft das). `mqtt_settings()` mischt Optionen und
Supervisor-Zugang nicht mehr (Standard-Port 1883 überschrieb den Supervisor-Port). Live noch nicht gelaufen.
0.3.5 (31.12.2026, nur stellantis_vehicles): Issue #55 — Ausfall des Login-Servers (503). `Runtime.start()` startete jede Minute
Upstreams Refresh-Backoff neu und jede 401 löste einen weiteren Refresh aus → Limit 6/30 min nach 2 min verbraucht, danach
gesperrt. `AddonVehicles.refresh_oauth_token_request` pausiert jetzt zwischen Versuchen (max. 10 min), `ensure_oauth_token`
verhindert Anfragen mit abgelaufenem Token. `smoke_outage.py` simuliert Ausfälle mit springender Uhr. Live noch nicht gelaufen.
0.3.6 / Worker 0.2.4 (31.12.2026): Playwright 1.66.1 (Chromium 161, vorher 153; Dependabot #35/#37). Deren Lockfiles waren kaputt:
Playwright braucht `pyee` nicht mehr, Dependabot entfernte dabei auch `typing-extensions` (weiter nötig) → neu kompiliert.
Neu im Dockerfile: `libatomic1` (Playwrights Node.js braucht es schon vor `install --with-deps`).
Echter Login mit Chromium 161 unter Windows geklappt; im Container (amd64, aarch64) vor dem Release nicht getestet.
Auf dem Pi klappt der Login damit (bestätigt nach 0.3.7). Falls der IdP den Login dort ablehnt (Bot-Erkennung): zurück auf Playwright 1.63.0.
0.3.7 (31.12.2026, nur stellantis_vehicles): Einstieg vereinfacht. Name „Stellantis Vehicles Add-on“ (Slug unverändert), `language: auto`
(`main.resolve_language`, Sprache aus `.storage/core.config`), `mobile_app`/`country_code` ohne Vorgabe (`null`). Bestand ist sicher:
Der Supervisor speichert nur vollständige Optionen, und mit der leeren E-Mail-Vorgabe startet nichts ungespeichert.
Hinweis auf installierte HACS-Integration nur im Login-/OTP-Schritt (Ordner bleibt auch bei deaktivierter Integration).
Echter Login auf dem Pi mit Chromium 161 (Playwright 1.66.1) vom Nutzer bestätigt (31.12.2026).
0.4.0 (31.12.2026, nur stellantis_vehicles): MQTT-Diagnose auf der Add-on-Seite (`app/bridge/diagnosis.py`, Texte in `web/server.py`).
Ankunft = Identifier `["mqtt", "stellantis_<vin>"]` in `.storage/core.device_registry`; HA speichert nach 10 s, beim eigenen
Start nach 180 s, daher Warnung erst nach 5 min. Nicht lesbar → keine Aussage. Grenze: Nach einem Brokerwechsel
verdeckt ein altes Gerät das Problem. Test: `tests/smoke_mqtt.py` (echtes paho gegen Mini-Broker). Live noch nicht gelaufen.
Offen: MQTT-Live-Updates (Upstream-Teil liegt schon in `client/psa/coordinator.py`; fehlt: Option, Bridge, `last_updated`
der Vorklimatisierung). Discovery-PR #645 ist upstream bis da6f1e8 (17.12.2026) nicht enthalten.

## Nächste Schritte
6. Auf dem Pi: Add-on-Store → Repositories →
   `https://github.com/ktaubmann/StellantisHAAddon` → installieren, Optionen setzen, Ingress-Login.
   Vorher die HACS-Integration `stellantis_vehicles` deaktivieren (doppeltes Polling, OTP-Gerätelimit).
   Erster Lauf mit Supervisor-MQTT prüfen (`services: mqtt:want`, `run`-Skript setzt `STELLANTIS_MQTT_*`).
7. Neue Version = `version:` in `config.yaml` anheben + CHANGELOG-Abschnitt `## X.Y.Z`, nach `main` pushen (baut und
   veröffentlicht die Images; reine Doku-/Test-Änderungen bauen dank Pfadfilter in `build.yaml` nicht). Tag + GitHub-Release dann per Workflow „Create release“ (`release.yaml`,
   `workflow_dispatch`, Eingaben `addon`, optional `target`-SHA; Version und Notes kommen aus dem getaggten Commit);
   Notes = CHANGELOG-Abschnitt + Installationshinweis. Tags: `vX.Y.Z` für stellantis_vehicles,
   `login-worker-vX.Y.Z` für den Worker (Versionen laufen unabhängig).
   Grund: Aus Cloud-Sessions gehen Tag-Pushes nicht durch (Git-Proxy), der Workflow legt den Tag serverseitig an.
8. Optional Image verkleinern (`playwright install chromium --no-shell` spart ~150 MB, dann greift der
   Fallback in `_launch` nicht mehr).

## Lokal starten
    cd stellantis_vehicles && pip install -r requirements.txt
    DATA_DIR=./data python app/main.py
