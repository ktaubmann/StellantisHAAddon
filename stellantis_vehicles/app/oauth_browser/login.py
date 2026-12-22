"""Headless-browser login to obtain the Stellantis OAuth authorization code.

Clean-room implementation (no code taken from the unlicensed worker-v2 repo).
Flow: open the OAuth authorize URL, fill the Gigya login form, confirm the
consent form, then catch the redirect to the app scheme (mym*://...?code=...)
which the browser cannot follow. Depending on the Chromium build that shows
up as a failed request, as a plain request event, as a 30x response with a
Location header or as a frame navigation - all four are watched.

Chromium is launched per call and closed afterwards to keep the add-on's
memory footprint low on small hosts. Every step has a timeout and the
browser teardown is bounded too, so a stuck Chromium cannot hang the flow.

Diagnostics without the add-on (asks for the password, prints every URL seen):

    python app/oauth_browser/login.py --app MyPeugeot --country DE --email me@example.org
"""
import asyncio
import logging
import os
import time
from urllib.parse import parse_qs, urlsplit

_LOGGER = logging.getLogger(__name__)

# Selectors of the Stellantis/Gigya login page. Kept in one place because
# they are the part most likely to break on upstream UI changes.
SEL_EMAIL = "#gigya-login-form input[name='username']"
SEL_PASSWORD = "#gigya-login-form input[name='password']"
SEL_SUBMIT = "#gigya-login-form input[type='submit']"
SEL_AUTHORIZE = "#cvs_from input[type='submit']"

APP_SCHEME_PREFIX = "mym"
CLOSE_TIMEOUT_S = 10.0
# Whole-attempt deadline. Stays below the integration's 300 s request timeout
# with room for the bounded teardown (2 x CLOSE_TIMEOUT_S).
LOGIN_DEADLINE_S = 240.0
# Callers wrap the attempt in a slightly longer backstop, so the deadline above
# normally ends it with a clear message; the backstop only catches a hung
# browser start, which no page-step timeout covers.
LOGIN_BACKSTOP_S = LOGIN_DEADLINE_S + 15.0

# Only documented rejections stop the browser early. Pending registration,
# verification, password changes and unknown codes may still be handled by
# the page's screen-set; keep waiting for the redirect within the deadline.
# SAP Accounts REST API Error Codes and Messages (linked in DOCS.md).
LOGIN_REJECTION_CODES = frozenset({401021, 401022, 403041, 403042, 403044, 403120})
# The subset that says "these credentials / this account will not work":
# account disabled, invalid login or password, underage user. The others
# (challenge failed, account temporarily locked) can pass later unchanged.
LOGIN_PERMANENT_CODES = frozenset({403041, 403042, 403044})
GENERIC_LOGIN_ERROR = "Login did not complete. Check the official app or sign in manually."


CHROMIUM_ARGS = [
    "--no-sandbox",
    "--disable-dev-shm-usage",
    "--disable-gpu",
    "--disable-extensions",
    "--no-first-run",
    "--no-zygote",
]


class OauthBrowserError(RuntimeError):
    """``public``: the message is built here from fixed text and numbers only
    and may be shown to the user; anything else is replaced by a generic text."""

    def __init__(self, message: str, public: bool = False) -> None:
        super().__init__(message)
        self.public = public


class OauthLoginRejected(OauthBrowserError):
    """The provider refused the login (documented rejection code).

    ``permanent``: the credentials or the account itself were refused, so
    retrying with the same credentials only risks an account lock. Otherwise
    the refusal is temporary (lock, challenge) and a much later retry may pass.
    """

    def __init__(self, message: str, public: bool = False, permanent: bool = False) -> None:
        super().__init__(message, public)
        self.permanent = permanent


class _Rejection(str):
    """Fixed public rejection message that also carries ``permanent``."""

    def __new__(cls, message: str, permanent: bool):
        self = super().__new__(cls, message)
        self.permanent = permanent
        return self


def public_login_error(error: Exception) -> str:
    """Expose only our fixed messages, never arbitrary browser exception text."""
    if isinstance(error, OauthBrowserError) and error.public:
        return str(error)
    return GENERIC_LOGIN_ERROR


async def _login_response_failure(response) -> str | None:
    """Read only numeric login status; never expose response bodies or URLs."""
    if urlsplit(response.url).path.rstrip("/").lower() != "/accounts.login":
        return None
    if 400 <= response.status <= 599:
        # Transient (429/503) or secondary-call errors: the page may retry or
        # recover, so log the status and keep waiting within the deadline.
        _LOGGER.debug("accounts.login HTTP %d", int(response.status))
        return None
    try:
        payload = await asyncio.wait_for(response.json(), 5)
    except Exception:  # Malformed/non-JSON response is not proof of login rejection.
        return None
    if not isinstance(payload, dict):
        return None
    code = payload.get("errorCode")
    if type(code) is int and 0 < code <= 999999:
        _LOGGER.debug("accounts.login numeric status %d", code)
    if type(code) is int and code in LOGIN_REJECTION_CODES:
        return _Rejection(f"Login endpoint returned error {code}; manual sign-in may be required",
                          permanent=code in LOGIN_PERMANENT_CODES)
    return None


async def _log_authenticate_response(response) -> None:
    """Log useful ForgeRock structure, without tokens, inputs or page text."""
    _LOGGER.debug("Identity provider authenticate HTTP %d", response.status)
    try:
        payload = await asyncio.wait_for(response.json(), 5)
    except Exception:
        _LOGGER.debug("Identity provider authenticate body unavailable")
        return
    if not isinstance(payload, dict):
        return
    code = payload.get("code")
    if type(code) is int and 0 <= code <= 999999:
        _LOGGER.debug("Identity provider authenticate numeric code %d", code)
    callbacks = payload.get("callbacks")
    if isinstance(callbacks, list):
        # Only known protocol type names are safe; callback input/output values
        # and provider-defined names can contain credentials or identifiers.
        known = {"NameCallback", "PasswordCallback", "TextOutputCallback",
                 "ChoiceCallback", "ConfirmationCallback", "HiddenValueCallback",
                 "TextInputCallback", "SuspendedTextOutputCallback"}
        types = [item.get("type") for item in callbacks if isinstance(item, dict)]
        names = sorted({name for name in types if isinstance(name, str) and name in known})
        _LOGGER.debug("Identity provider callbacks: %s; count=%d", ", ".join(names), len(callbacks))


def _log_console(message) -> None:
    # Raw console text may include tokens or arbitrary account data.
    level = message.type
    if level in {"error", "warning", "assert"}:
        _LOGGER.debug("Browser console %s (content omitted)", level)


async def _wait_login_result(code, failure, consent, timeout_s):
    """Keep watching failures after consent; use a single remaining deadline.

    Results that are already in are checked before the deadline, so a code
    captured during an earlier step is never thrown away by a spent deadline.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout_s
    watchers = {code, failure, consent}
    try:
        while True:
            if failure.done():
                reason = failure.result()
                raise OauthLoginRejected(reason, public=True, permanent=getattr(reason, "permanent", False))
            if code.done():
                return code.result()
            if consent in watchers and consent.done():
                err = consent.exception()
                if err is not None:
                    # Playwright messages can carry URLs; report the type only.
                    raise OauthBrowserError(
                        f"Login or consent form not found ({type(err).__name__})",
                        public=True) from err
                watchers.discard(consent)
            remaining = deadline - loop.time()
            if remaining <= 0:
                raise TimeoutError
            await asyncio.wait(watchers, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
    finally:
        if not consent.done():
            consent.cancel()
        await asyncio.gather(consent, return_exceptions=True)


def _code_from_url(url: str) -> str | None:
    if not url or not url.lower().startswith(APP_SCHEME_PREFIX):
        return None
    query = urlsplit(url).query
    return parse_qs(query).get("code", [None])[0]


def _redact(url: str) -> str:
    """URL without query values for logging (the code must not end up in logs)."""
    if not url:
        return ""
    parts = urlsplit(url)
    keys = "&".join(f"{k}=…" for k in parse_qs(parts.query)) if parts.query else ""
    return parts._replace(query=keys, fragment="…" if parts.fragment else "").geturl()


async def _bounded(coro, timeout: float, what: str) -> None:
    try:
        await asyncio.wait_for(coro, timeout)
    except asyncio.TimeoutError:
        _LOGGER.warning("%s did not finish within %.0fs, giving up on it", what, timeout)
    except Exception as err:  # noqa: BLE001 - teardown must never mask the real error
        _LOGGER.debug("%s failed: %s", what, err)


async def fetch_oauth_code(oauth_url: str, email: str, password: str,
                           timeout_s: float = 60.0, debug_dir: str | None = None,
                           on_event=None, locale: str | None = None,
                           deadline_s: float = LOGIN_DEADLINE_S) -> str:
    """Return the OAuth authorization code for the given credentials.

    ``locale``: browser locale (e.g. ``de-DE``), normally the one of the
    account's country from the app configuration. ``timeout_s`` bounds each
    page step, ``deadline_s`` the whole attempt from browser start to the
    redirect (a slow host needs most of it for Chromium alone). ``debug_dir``: if set, a
    screenshot and the final URL are written there when no code could be
    captured. ``on_event(source, url)`` is called for every URL seen
    (diagnostics CLI).
    """
    try:
        from playwright.async_api import async_playwright
    except ImportError as err:  # pragma: no cover
        raise OauthBrowserError("playwright is not installed", public=True) from err

    loop = asyncio.get_running_loop()
    code_future: asyncio.Future[str] = loop.create_future()
    started = time.monotonic()

    def seen(source: str, url: str) -> None:
        if not url:
            return
        _LOGGER.debug("[%5.1fs] %-16s %s", time.monotonic() - started, source, _redact(url))
        if on_event:
            on_event(source, url)
        code = _code_from_url(url)
        if code and not code_future.done():
            code_future.set_result(code)

    failure_future: asyncio.Future[str] = loop.create_future()

    response_tasks = set()

    async def inspect_login_response(response):
        reason = await _login_response_failure(response)
        if reason and not failure_future.done():
            _LOGGER.warning("%s", reason)
            failure_future.set_result(reason)

    def on_response(response) -> None:
        if 300 <= response.status < 400:
            seen("response-location", response.headers.get("location", ""))
        path = urlsplit(response.url).path.rstrip("/").lower()
        if path == "/accounts.login":
            task = loop.create_task(inspect_login_response(response))
        elif path.endswith("/json/authenticate"):
            if on_event:
                on_event(f"authenticate {int(response.status)}", response.url)
            if not _LOGGER.isEnabledFor(logging.DEBUG):
                return
            task = loop.create_task(_log_authenticate_response(response))
        else:
            return
        response_tasks.add(task)
        task.add_done_callback(response_tasks.discard)

    def on_navigated(frame) -> None:
        seen("framenavigated", frame.url)
        if "failedlogin" in frame.url.lower() and not failure_future.done():
            # Also the outcome of bot detection, so not proof of bad credentials
            failure_future.set_result("Identity provider rejected the login")

    def step_ms() -> int:
        # Each page step gets timeout_s, but never more than the attempt has left.
        remaining = deadline_s - (time.monotonic() - started)
        if remaining <= 0:
            raise OauthBrowserError("Login deadline reached", public=True)
        return max(1, int(min(timeout_s, remaining) * 1000))

    phase = "browser_start"
    pw = await async_playwright().start()
    browser = None
    page = None
    try:
        browser = await _launch(pw)
        context = await browser.new_context(viewport={"width": 1280, "height": 720},
                                            locale=locale or "en-US")
        page = await context.new_page()
        page.on("request", lambda r: seen("request", r.url))
        page.on("requestfailed", lambda r: seen("requestfailed", r.url))
        page.on("response", on_response)
        page.on("framenavigated", on_navigated)
        page.on("console", _log_console)

        _LOGGER.debug("Opening OAuth page")
        try:
            phase = "open_authorization"
            await page.goto(oauth_url, wait_until="domcontentloaded", timeout=step_ms())
            phase = "wait_login_form"
            await page.wait_for_selector(SEL_EMAIL, timeout=step_ms())
            await page.fill(SEL_EMAIL, email, timeout=step_ms())
            await page.fill(SEL_PASSWORD, password, timeout=step_ms())
            phase = "submit_credentials"
            await page.click(SEL_SUBMIT, timeout=step_ms())
        except OauthBrowserError:
            raise
        except Exception as err:
            # Playwright messages can carry URLs; report phase and type only.
            raise OauthBrowserError(
                f"Login page step {phase} failed ({type(err).__name__})", public=True) from err
        phase = "wait_login_result"
        _LOGGER.debug("Credentials submitted, waiting for consent form or app redirect")

        async def wait_consent() -> None:
            nonlocal phase
            await page.wait_for_selector(SEL_AUTHORIZE, timeout=step_ms())
            phase = "submit_consent"
            await page.click(SEL_AUTHORIZE, timeout=step_ms())
            phase = "wait_app_redirect"
            _LOGGER.debug("Consent submitted, waiting for app redirect")

        consent_task = loop.create_task(wait_consent())
        try:
            return await _wait_login_result(
                code_future, failure_future, consent_task,
                max(0, deadline_s - (time.monotonic() - started)))
        except TimeoutError as err:
            raise OauthBrowserError("Login deadline reached", public=True) from err
    except BaseException:
        _LOGGER.warning("Login stopped in phase %s", phase)
        await _dump_debug(page, debug_dir)
        raise
    finally:
        for task in response_tasks:
            task.cancel()
        await asyncio.gather(*response_tasks, return_exceptions=True)
        if browser is not None:
            await _bounded(browser.close(), CLOSE_TIMEOUT_S, "browser.close()")
        await _bounded(pw.stop(), CLOSE_TIMEOUT_S, "playwright.stop()")


async def _launch(pw):
    """Real Chromium in the new headless mode (same UA and fingerprint as a
    normal Chrome) - the headless shell is easy prey for bot detection.
    Falls back to the shell when the full browser is not installed."""
    try:
        browser = await pw.chromium.launch(channel="chromium", headless=True, args=CHROMIUM_ARGS)
        _LOGGER.debug("Chromium (new headless) %s", browser.version)
        return browser
    except Exception as err:  # noqa: BLE001
        _LOGGER.warning("Full Chromium not available (%s), using headless shell",
                        (str(err).splitlines() or [repr(err)])[0])
        browser = await pw.chromium.launch(headless=True, args=CHROMIUM_ARGS)
        _LOGGER.debug("Chromium headless shell %s", browser.version)
        return browser


async def _dump_debug(page, debug_dir: str | None) -> None:
    if not page:
        return
    try:
        final_url = page.url
        _LOGGER.warning("Stuck on %s", _redact(final_url))
        if debug_dir:
            os.makedirs(debug_dir, exist_ok=True)
            await asyncio.wait_for(page.screenshot(path=os.path.join(debug_dir, "oauth_last_page.png")), 10)
            with open(os.path.join(debug_dir, "oauth_last_page.txt"), "w", encoding="utf-8") as f:
                f.write(final_url + "\n")
                f.write(await asyncio.wait_for(page.content(), 10))
            _LOGGER.warning("Screenshot and page source written to %s", debug_dir)
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Could not write debug output: %s", err)

def _cli() -> None:  # pragma: no cover - manual diagnostics
    import argparse
    import getpass
    import sys

    app_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, os.path.join(app_dir, "hass_shim"))
    sys.path.insert(0, app_dir)
    from homeassistant.core import HomeAssistant  # noqa: E402
    from stellantis_vehicles.client.psa.client import StellantisOauth  # noqa: E402

    parser = argparse.ArgumentParser(description="Diagnose the headless Stellantis login")
    parser.add_argument("--app", default="MyPeugeot")
    parser.add_argument("--country", default="DE")
    parser.add_argument("--email", required=True)
    parser.add_argument("--timeout", type=float, default=60.0)
    parser.add_argument("--debug-dir", default=os.path.join(app_dir, "..", "data", "oauth_debug"))
    args = parser.parse_args()

    logging.basicConfig(level=logging.DEBUG, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("asyncio").setLevel(logging.INFO)
    password = getpass.getpass("Passwort: ")

    async def run() -> int:
        hass = HomeAssistant(config_dir=os.path.join(app_dir, "..", "data"))
        client = StellantisOauth(hass)
        client.set_mobile_app(args.app, args.country.upper())
        url = client.get_oauth_url()
        print("OAuth URL:", url)
        events: list[tuple[str, str]] = []
        try:
            code = await fetch_oauth_code(url, args.email, password, args.timeout, args.debug_dir,
                                          on_event=lambda s, u: events.append((s, u)),
                                          locale=client.get_config("locale"))
        except OauthBrowserError as err:
            print("FEHLER:", err)
            code = None
        print("\nGesehene URLs (Query-Werte maskiert):")
        for source, seen_url in events:
            print(f"  {source:16s} {_redact(seen_url)}")
        print("\nErgebnis:", "Code erhalten (%d Zeichen)" % len(code) if code else "kein Code")
        return 0 if code else 1

    sys.exit(asyncio.run(run()))


if __name__ == "__main__":
    _cli()
