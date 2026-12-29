"""Ouvre une fiche RDV Doctolib Pro (compte cabinet) pour lire téléphone / nom."""

from __future__ import annotations

import logging
import re
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from .doctolib_secrets import load_doctolib_pro
from .doctolib_service import normalize_e164_phone
from .settings import Settings

log = logging.getLogger(__name__)

PHONE_RE = re.compile(r"(?:\+33|0)[1-9](?:[\s.\-]?\d{2}){4}")


@contextmanager
def _doctolib_profile_lock(settings: Settings, *, timeout_s: float = 240.0) -> Iterator[None]:
    """Empêche deux Playwright d'ouvrir le même profil Chrome en parallèle."""
    lock_path = Path(settings.doctolib_profile_dir).resolve().parent / "doctolib-profile.lock"
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + timeout_s
    fh = open(lock_path, "a+", encoding="utf-8")
    try:
        while True:
            try:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.time() >= deadline:
                    raise TimeoutError("Timeout verrou profil Doctolib (scan déjà en cours)") from None
                time.sleep(2)
            except ImportError:
                # Windows local: best-effort without flock
                break
        fh.seek(0)
        fh.truncate()
        fh.write(str(time.time()))
        fh.flush()
        yield
    finally:
        try:
            import fcntl

            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        except Exception:  # noqa: BLE001
            pass
        fh.close()


def session_is_logged_in(settings: Settings) -> bool:
    """True seulement si la session Pro ouvre l'agenda (pas Connect seul)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    settings.doctolib_profile_dir.mkdir(parents=True, exist_ok=True)
    with _doctolib_profile_lock(settings, timeout_s=90):
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(settings.doctolib_profile_dir),
                headless=True,
                locale="fr-FR",
                viewport={"width": 1280, "height": 900},
                args=["--disable-blink-features=AutomationControlled"],
            )
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(
                    "https://pro.doctolib.fr/calendar/today/week",
                    wait_until="domcontentloaded",
                    timeout=45_000,
                )
                page.wait_for_timeout(2500)
                creds = load_doctolib_pro(settings)
                _maybe_enter_pin(page, creds.get("pin") or "")
                page.wait_for_timeout(1000)
                _force_calendar_url(page, "https://pro.doctolib.fr/calendar/today/week", creds)
                ok = _has_agenda_access(page)
                log.info("doctolib session_is_logged_in=%s url=%s", ok, page.url)
                return ok
            except Exception:  # noqa: BLE001
                log.exception("doctolib session check failed")
                return False
            finally:
                ctx.close()


def fetch_appointment_details(settings: Settings, url: str) -> dict[str, str]:
    """Retourne patient_phone / name / email extraits de la fiche Pro."""
    creds = load_doctolib_pro(settings)
    if not creds["email"] or not creds["password"]:
        raise RuntimeError("Identifiants Doctolib Pro manquants (à saisir dans l'admin)")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise RuntimeError("playwright non installé") from exc

    settings.doctolib_profile_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        ctx = p.chromium.launch_persistent_context(
            str(settings.doctolib_profile_dir),
            headless=True,
            locale="fr-FR",
            viewport={"width": 1280, "height": 900},
            args=["--disable-blink-features=AutomationControlled"],
        )
        try:
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            page.goto(url, wait_until="domcontentloaded", timeout=45_000)
            page.wait_for_timeout(2000)
            _dismiss_cookies(page)
            _maybe_enter_pin(page, creds.get("pin") or "")
            if _needs_login(page):
                _ensure_pro_session(page, settings, creds, resume_url=url)
            page.wait_for_timeout(3000)
            raw = page.evaluate(
                """() => ({
                  href: location.href,
                  text: (document.body && document.body.innerText || '').slice(0, 15000),
                  tels: [...document.querySelectorAll('a[href^="tel:"]')].map(a => a.getAttribute('href') || ''),
                  mails: [...document.querySelectorAll('a[href^="mailto:"]')].map(a => a.getAttribute('href') || ''),
                  title: document.title || ''
                })"""
            )
            log.info(
                "doctolib fiche url=%s tels=%s text_len=%s",
                getattr(raw, "get", lambda *_: None)("href") if isinstance(raw, dict) else page.url,
                (raw or {}).get("tels") if isinstance(raw, dict) else None,
                len((raw or {}).get("text") or "") if isinstance(raw, dict) else 0,
            )
        finally:
            ctx.close()
    return _parse_page(raw if isinstance(raw, dict) else {})


def _maybe_enter_pin(page: Any, pin: str) -> None:
    if not pin:
        return
    try:
        text = (page.inner_text("body") or "").lower()
    except Exception:  # noqa: BLE001
        text = ""
    if any(x in text for x in ("code reçu par e-mail", "code de vérification", "code de verification")):
        return
    pin_hint = any(x in text for x in ("code pin", "déverrouiller", "deverrouiller", "saisir votre code"))
    boxes = page.locator('input[maxlength="1"][inputmode="numeric"], input[autocomplete="one-time-code"]')
    if not pin_hint and boxes.count() < 4:
        return
    log.info("doctolib: saisie PIN")
    try:
        if boxes.count() >= 4:
            boxes.nth(0).click()
            page.keyboard.type(pin, delay=40)
        else:
            box = page.locator('input[type="password"]:visible, input[name="pin"]').first
            if box.count():
                box.fill(pin)
        page.wait_for_timeout(200)
        btn = page.locator(
            'button:has-text("Valider"), button:has-text("Déverrouiller"), button[type="submit"]'
        ).first
        if btn.count() and btn.is_enabled():
            btn.click()
        else:
            page.keyboard.press("Enter")
        page.wait_for_timeout(2000)
    except Exception:  # noqa: BLE001
        log.exception("doctolib pin entry failed")


def _is_connect_product(page: Any) -> bool:
    """True si on est sur Doctolib Connect (messagerie) au lieu de l'agenda Pro cabinet."""
    url = (page.url or "").lower()
    if "/connect" in url:
        return True
    try:
        body = (page.inner_text("body") or "").lower()
    except Exception:  # noqa: BLE001
        return False
    # Connect-only shell: pas d'agenda, discussions/réseaux
    if "commencer à discuter" in body or "connect est indisponible" in body:
        return True
    if "discussions" in body and "réseaux" in body and "trouver un créneau" not in body:
        if "/calendar" not in url:
            return True
    return False


def _missing_agenda_capacity(page: Any) -> bool:
    """True si Doctolib indique que le compte n'a pas le droit/logiciel agenda."""
    try:
        body = (page.inner_text("body") or "").lower()
    except Exception:  # noqa: BLE001
        return False
    return "capacité manquante" in body or "capacite manquante" in body


def _has_agenda_access(page: Any) -> bool:
    """Session utilisable pour lire l'emploi du temps cabinet."""
    if _needs_login(page):
        return False
    if _is_connect_product(page):
        return False
    if _missing_agenda_capacity(page):
        return False
    url = (page.url or "").lower()
    return "/calendar" in url or "agenda" in url or "/pages/appointments/" in url


def _force_calendar_url(page: Any, target: str, creds: dict[str, str]) -> None:
    """Doctolib redirige parfois vers /connect — on force le retour agenda (sans logout)."""
    url = (page.url or "").lower()
    if "/calendar" in url and "chats" not in url and "connect" not in url:
        return
    log.warning("doctolib diverted to %s — forcing %s", page.url, target)
    page.goto(target, wait_until="domcontentloaded", timeout=60_000)
    page.wait_for_timeout(2500)
    _dismiss_cookies(page)
    _maybe_enter_pin(page, creds.get("pin") or "")
    page.wait_for_timeout(1000)


def _ensure_pro_session(
    page: Any,
    settings: Settings,
    creds: dict[str, str],
    *,
    resume_url: str | None = None,
) -> None:
    """Déverrouille le PIN et reconnecte si la session a expiré.

    Important : ne JAMAIS clear_cookies / forcer une déconnexion juste parce
    que Doctolib ouvre Connect — ça détruisait une session agenda encore valide.
    On force l'URL calendrier ; login seulement si vraiment déconnecté.
    """
    _dismiss_cookies(page)
    _maybe_enter_pin(page, creds.get("pin") or "")
    page.wait_for_timeout(800)
    target = resume_url or "https://pro.doctolib.fr/calendar/today/week"

    if _missing_agenda_capacity(page):
        raise RuntimeError(
            "Compte Doctolib sans capacité Agenda (Capacité manquante). "
            "Dans Doctolib Pro, activez le logiciel cabinet / rôle agenda pour "
            f"{creds.get('email') or 'ce compte'}."
        )

    # Déjà sur l'agenda → OK
    if _has_agenda_access(page):
        return

    # Connect ou mauvaise landing → forcer calendrier (garde les cookies)
    if not _needs_login(page):
        for attempt in range(3):
            _force_calendar_url(page, target, creds)
            if _missing_agenda_capacity(page):
                raise RuntimeError(
                    "Compte Doctolib sans capacité Agenda (Capacité manquante). "
                    "Activez le logiciel cabinet / rôle agenda sur le compte Pro."
                )
            if _has_agenda_access(page):
                return
            page.wait_for_timeout(1500 + attempt * 1000)

    # Vraie déconnexion uniquement
    if _needs_login(page):
        log.warning("doctolib: session expirée — reconnexion automatique Pro")
        page.goto("https://pro.doctolib.fr/signin", wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(1500)
        _dismiss_cookies(page)
        _login(page, creds["email"], creds["password"], settings)
        _maybe_enter_pin(page, creds.get("pin") or "")
        page.goto(target, wait_until="domcontentloaded", timeout=60_000)
        page.wait_for_timeout(2500)
        _dismiss_cookies(page)
        _maybe_enter_pin(page, creds.get("pin") or "")
        _force_calendar_url(page, target, creds)
        if _missing_agenda_capacity(page):
            raise RuntimeError(
                "Compte Doctolib sans capacité Agenda (Capacité manquante) après login."
            )
        if not _has_agenda_access(page):
            raise RuntimeError(
                "Compte Doctolib connecté mais SANS Agenda "
                f"({creds.get('email') or 'email inconnu'}). "
                "Doctolib répond Capacité manquante / redirige vers Connect. "
                "Dans l'admin → Paramètres, mets le compte Pro qui ouvre l'emploi du temps "
                "(admin / Sarah), puis relance Rafraîchir Doctolib."
            )
        return

    raise RuntimeError(
        "Compte Doctolib connecté mais SANS Agenda "
        f"({creds.get('email') or 'email inconnu'}). "
        "Doctolib répond Capacité manquante / redirige vers Connect. "
        "Dans l'admin → Paramètres, mets le compte Pro qui ouvre l'emploi du temps "
        "(admin / Sarah), puis relance Rafraîchir Doctolib."
    )


def _needs_login(page: Any) -> bool:
    url = (page.url or "").lower()
    # Already inside Pro app
    if "pro.doctolib.fr" in url and "auth.doctolib.fr" not in url:
        try:
            body = (page.inner_text("body") or "").lower()
        except Exception:  # noqa: BLE001
            body = ""
        if any(
            x in body
            for x in (
                "agenda",
                "gestion des patients",
                "trouver un créneau",
                "trouver un creneau",
                "détails du patient",
                "details du patient",
                "téléphone",
                "telephone",
            )
        ):
            return False
        # signed appointment page may still be pro without those words
        if "/pages/appointments/" in url or "/calendar" in url:
            if "se connecter" not in body and "adresse e-mail" not in body:
                return False
    if "auth.doctolib.fr" in url or any(x in url for x in ("signin", "login", "connexion")):
        return True
    try:
        return (
            page.locator('input[type="email"]:visible, input[name="username"]:visible').count() > 0
            and "pro.doctolib.fr" not in url
        )
    except Exception:  # noqa: BLE001
        return False


def _dismiss_cookies(page: Any) -> None:
    for sel in (
        "#didomi-notice-agree-button",
        'button:has-text("Tout accepter")',
        'button:has-text("Accepter et fermer")',
        'button:has-text("Accepter")',
    ):
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible():
                loc.click(timeout=2000)
                page.wait_for_timeout(800)
                return
        except Exception:  # noqa: BLE001
            continue


def _visible_password(page: Any) -> Any:
    """Keycloak met parfois un input password hidden ; cibler le champ visible."""
    for sel in (
        'input[type="password"]:visible',
        'input[name="password"]:not(.hidden)',
        'input#password:not(.hidden)',
        'input[autocomplete="current-password"]',
    ):
        loc = page.locator(sel).first
        try:
            if loc.count() > 0:
                return loc
        except Exception:  # noqa: BLE001
            continue
    return page.get_by_label("Mot de passe", exact=False).first


def _login(page: Any, email: str, password: str, settings: Settings | None = None) -> None:
    """Login Keycloak Doctolib Pro : e-mail → Continuer → mot de passe → OTP IMAP si besoin."""
    import time

    log.info("doctolib: connexion compte Pro")
    _dismiss_cookies(page)
    email_box = page.locator('input[type="email"], input[name="username"], input[name="email"]').first
    email_box.wait_for(timeout=15_000)
    email_box.fill(email)
    continue_btn = page.locator(
        'button:has-text("Continuer"), button[type="submit"], button:has-text("Suivant")'
    ).first
    continue_btn.click()
    pass_box = _visible_password(page)
    pass_box.wait_for(state="visible", timeout=20_000)
    pass_box.fill(password)
    otp_since = time.time()
    submit = page.locator(
        'button:has-text("Se connecter"), button:has-text("Connexion"), button[type="submit"], '
        'button:has-text("Continuer"), button:has-text("Log in")'
    ).first
    submit.click()
    page.wait_for_timeout(4000)
    if _otp_prompt_visible(page):
        if settings is None:
            raise RuntimeError("Doctolib demande un code e-mail (2FA) — settings requis pour IMAP")
        _complete_otp_via_imap(page, settings, since_ts=otp_since)
        page.wait_for_timeout(5000)

    try:
        text = (page.inner_text("body") or "").lower()
    except Exception:  # noqa: BLE001
        text = ""
    if "code incorrect" in text or "code invalide" in text:
        raise RuntimeError("Doctolib 2FA : code incorrect")
    if any(k in text for k in ("identifiant ou mot de passe incorrect", "mot de passe incorrect", "invalid username")):
        raise RuntimeError("Identifiants Doctolib Pro incorrects")
    if _needs_login(page) or _otp_prompt_visible(page):
        raise RuntimeError("Connexion Doctolib Pro échouée (identifiants, captcha ou 2FA)")


def _otp_prompt_visible(page: Any) -> bool:
    try:
        if page.locator('input[autocomplete="one-time-code"][maxlength="1"]').count() >= 4:
            return True
    except Exception:  # noqa: BLE001
        pass
    try:
        text = (page.inner_text("body") or "").lower()
    except Exception:  # noqa: BLE001
        text = ""
    return any(
        k in text
        for k in (
            "code de vérification",
            "code de verification",
            "code reçu par e-mail",
            "code recu par e-mail",
        )
    )


def _complete_otp_via_imap(page: Any, settings: Settings, *, since_ts: float) -> None:
    from .doctolib_otp import fetch_doctolib_otp_from_imap

    log.info("doctolib: 2FA détectée — lecture du code via IMAP")
    code = fetch_doctolib_otp_from_imap(settings, since_ts=since_ts, timeout_s=120)
    pins = page.locator('input[autocomplete="one-time-code"][maxlength="1"]')
    if pins.count() >= 6:
        pins.nth(0).click()
        page.keyboard.type(code, delay=50)
    else:
        box = page.locator('input[autocomplete="one-time-code"], input[name="otp"], input[name="code"]').first
        box.fill(code)
    page.wait_for_timeout(400)
    confirm = page.locator('button:has-text("Confirmer et se connecter"), button:has-text("Confirmer")').first
    for _ in range(30):
        try:
            if confirm.count() and confirm.is_enabled():
                confirm.click()
                return
        except Exception:  # noqa: BLE001
            pass
        page.wait_for_timeout(150)
    page.keyboard.press("Enter")


def _parse_page(raw: dict[str, Any]) -> dict[str, str]:
    text = str(raw.get("text") or "")
    tels = raw.get("tels") or []
    mails = raw.get("mails") or []
    phone = ""
    for href in tels:
        cand = normalize_e164_phone(str(href).replace("tel:", ""))
        if len(re.sub(r"\D", "", cand)) >= 10:
            phone = cand
            break
    if not phone:
        m = PHONE_RE.search(text)
        if m:
            phone = normalize_e164_phone(m.group(0))
    email = ""
    for href in mails:
        email = str(href).replace("mailto:", "").split("?")[0].strip()
        if email and "doctolib" not in email.lower():
            break
        email = ""
    name = ""
    for line in text.splitlines():
        line = line.strip()
        if 4 < len(line) < 60 and " " in line and not PHONE_RE.search(line):
            if re.match(r"^[A-Za-zÀ-ÿ' -]+$", line) and not re.search(
                r"rendez-vous|agenda|doctolib|patient|horaire|téléphone|telephone|identité|identite",
                line,
                re.I,
            ):
                name = line
                break
    return {"patient_phone": phone, "patient_name": name, "patient_email": email}


def list_calendar_appointments(settings: Settings, *, weeks: int = 2) -> list[dict[str, Any]]:
    """Liste les RDV visibles sur l'agenda Pro (semaine courante + suivantes)."""
    weeks = max(1, min(5, int(weeks)))
    from playwright.sync_api import sync_playwright

    creds = load_doctolib_pro(settings)
    if not creds["email"] or not creds["password"]:
        raise RuntimeError("Identifiants Doctolib Pro manquants")

    out: list[dict[str, Any]] = []
    with _doctolib_profile_lock(settings):
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(settings.doctolib_profile_dir),
                headless=True,
                locale="fr-FR",
                viewport={"width": 1600, "height": 1100},
                args=["--disable-blink-features=AutomationControlled"],
            )
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                from datetime import datetime as _dt, timedelta as _td

                # Always use dated week URLs (today/week is flaky and often returns 0 cards).
                anchor = _dt.now().date()
                _dismiss_cookies(page)
                for week_i in range(weeks):
                    day = anchor + _td(days=7 * week_i)
                    week_url = f"https://pro.doctolib.fr/calendar/{day.isoformat()}/week"
                    page.goto(
                        week_url,
                        wait_until="domcontentloaded",
                        timeout=60_000,
                    )
                    page.wait_for_timeout(4000 if week_i == 0 else 3000)
                    _dismiss_cookies(page)
                    _maybe_enter_pin(page, creds.get("pin") or "")
                    page.wait_for_timeout(1500)
                    _ensure_pro_session(
                        page,
                        settings,
                        creds,
                        resume_url=week_url,
                    )
                    _force_calendar_url(page, week_url, creds)
                    events = _extract_week_events(page)
                    # Retry jusqu'à 3 fois si semaine vide (Doctolib paint flaky / divert chats)
                    for attempt in range(3):
                        if events:
                            break
                        page.wait_for_timeout(2500 + attempt * 1500)
                        _force_calendar_url(page, week_url, creds)
                        page.reload(wait_until="domcontentloaded", timeout=45_000)
                        page.wait_for_timeout(3000)
                        _dismiss_cookies(page)
                        _maybe_enter_pin(page, creds.get("pin") or "")
                        _force_calendar_url(page, week_url, creds)
                        page.wait_for_timeout(1000)
                        events = _extract_week_events(page)
                    for ev in events:
                        ev["week_index"] = week_i
                        out.append(ev)
                    log.info("doctolib agenda week=%s url=%s events=%s", week_i, page.url, len(events))

                # Semaines vides → échec explicite (pas un « vrai » agenda vide)
                if weeks >= 2 and len(out) == 0:
                    raise RuntimeError(
                        f"Scan agenda Doctolib: 0 créneau sur {weeks} semaines (session/DOM) — abandon"
                    )
            finally:
                ctx.close()

    # Dédup par date|time|label
    seen: set[str] = set()
    uniq: list[dict[str, Any]] = []
    for ev in out:
        key = f"{ev.get('appointment_date')}|{ev.get('appointment_time')}|{(ev.get('label') or '').lower()}"
        if key in seen:
            continue
        seen.add(key)
        ev["slot_key"] = key
        uniq.append(ev)
    return uniq


def day_view_contains_label(settings: Settings, date: str, label_hint: str) -> bool:
    """Vérifie en vue jour si un patient (tokens du label) est encore présent."""
    cards = fetch_day_view_cards(settings, date)
    return _label_in_card_texts(label_hint, cards)


def fetch_day_view_cards(settings: Settings, date: str) -> list[str]:
    """Liste les textes des cartes RDV d'un jour (une ouverture navigateur)."""
    from playwright.sync_api import sync_playwright

    if not date:
        return []
    creds = load_doctolib_pro(settings)
    with _doctolib_profile_lock(settings):
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(settings.doctolib_profile_dir),
                headless=True,
                locale="fr-FR",
                viewport={"width": 1600, "height": 1100},
                args=["--disable-blink-features=AutomationControlled"],
            )
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(
                    f"https://pro.doctolib.fr/calendar/{date}/day",
                    wait_until="domcontentloaded",
                    timeout=60_000,
                )
                page.wait_for_timeout(3500)
                _dismiss_cookies(page)
                _maybe_enter_pin(page, creds.get("pin") or "")
                page.wait_for_timeout(1500)
                _ensure_pro_session(
                    page,
                    settings,
                    creds,
                    resume_url=f"https://pro.doctolib.fr/calendar/{date}/day",
                )
                cards = page.evaluate(
                    """() => [...document.querySelectorAll('.dc-event, [class*="dl-event-appointment"]')]
                      .map(el => (el.innerText || '').replace(/\\s+/g, ' ').trim())
                      .filter(Boolean)"""
                )
                if not isinstance(cards, list) or not cards:
                    # fallback body lines
                    body = (page.inner_text("body") or "")
                    return [ln.strip() for ln in body.splitlines() if ln.strip()]
                return [str(c) for c in cards]
            finally:
                ctx.close()


def _label_in_card_texts(label_hint: str, cards: list[str], *, time_hint: str = "") -> bool:
    tokens = [
        t
        for t in re.findall(r"[a-zA-ZàâäéèêëïîôùûüçÀÂÄÉÈÊËÏÎÔÙÛÜÇ'-]{3,}", label_hint or "")
        if t.lower() not in {"les", "des", "une", "pour", "avec", "chez", "rdv"}
    ]
    if not tokens:
        return False
    strong = [t.lower() for t in tokens if len(t) >= 4]
    weak = [t.lower() for t in tokens if len(t) < 4]
    time_norm = (time_hint or "").strip()
    for card in cards:
        hay = (card or "").lower()
        if time_norm and time_norm not in hay and time_norm.replace(":", "h") not in hay:
            # si on a une heure, exiger qu'elle figure sur la carte
            continue
        if strong and any(t in hay for t in strong):
            return True
        if not strong and len(weak) >= 2 and all(t in hay for t in weak[:2]):
            return True
    # Sans filtre heure si aucune carte n'a matché avec heure : retenter sans contrainte d'heure
    if time_norm:
        return _label_in_card_texts(label_hint, cards, time_hint="")
    return False


def enrich_calendar_appointment(settings: Settings, event: dict[str, Any]) -> dict[str, str]:
    """Ouvre une carte agenda (vue jour) et lit téléphone / email / nom."""
    from playwright.sync_api import sync_playwright

    creds = load_doctolib_pro(settings)
    date = str(event.get("appointment_date") or "").strip()
    label = str(event.get("label") or "").strip()
    time_s = str(event.get("appointment_time") or "").strip()
    if not date:
        raise RuntimeError("enrich: appointment_date manquant")

    with _doctolib_profile_lock(settings):
        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                str(settings.doctolib_profile_dir),
                headless=True,
                locale="fr-FR",
                viewport={"width": 1600, "height": 1100},
                args=["--disable-blink-features=AutomationControlled"],
            )
            try:
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto(
                    f"https://pro.doctolib.fr/calendar/{date}/day",
                    wait_until="domcontentloaded",
                    timeout=60_000,
                )
                page.wait_for_timeout(3000)
                _dismiss_cookies(page)
                _maybe_enter_pin(page, creds.get("pin") or "")
                page.wait_for_timeout(1500)
                _ensure_pro_session(
                    page,
                    settings,
                    creds,
                    resume_url=f"https://pro.doctolib.fr/calendar/{date}/day",
                )

                clicked = False
                raw: dict[str, Any] | None = None
                for attempt in range(2):
                    if attempt > 0:
                        page.goto(
                            f"https://pro.doctolib.fr/calendar/{date}/day",
                            wait_until="domcontentloaded",
                            timeout=60_000,
                        )
                        page.wait_for_timeout(3500)
                        _dismiss_cookies(page)
                        _maybe_enter_pin(page, creds.get("pin") or "")
                        page.wait_for_timeout(1500)

                    hit = page.evaluate(
                        """({ label, timeS }) => {
                          const cards = [...document.querySelectorAll('.dc-event, [class*="dl-event-appointment"]')];
                          const norm = (s) => (s || '').toLowerCase().replace(/@/g,'').replace(/\\s+/g,' ').trim();
                          const want = norm(label);
                          const wantTokens = want.split(' ').filter(t => t.length >= 3);
                          const wantTime = (timeS || '').trim();
                          let best = null;
                          for (const el of cards) {
                            const t = norm(el.innerText || '');
                            if (!t) continue;
                            const timeOk = !wantTime || t.includes(wantTime) || t.includes(wantTime.replace(':', 'h'));
                            const labelOk = want && (t.includes(want) || wantTokens.every(tok => t.includes(tok)));
                            if (labelOk && timeOk) {
                              const r = el.getBoundingClientRect();
                              best = { x: r.x + Math.min(20, r.width/2), y: r.y + Math.max(2, Math.min(8, r.height/2)), t: (el.innerText||'').slice(0,80) };
                              break;
                            }
                            if (!best && labelOk) {
                              const r = el.getBoundingClientRect();
                              best = { x: r.x + Math.min(20, r.width/2), y: r.y + Math.max(2, Math.min(8, r.height/2)), t: (el.innerText||'').slice(0,80) };
                            }
                          }
                          return best;
                        }""",
                        {"label": label, "timeS": time_s},
                    )
                    clicked = False
                    if isinstance(hit, dict) and hit.get("x") is not None:
                        page.mouse.click(float(hit["x"]), float(hit["y"]))
                        clicked = True
                    if not clicked and label:
                        loc = page.get_by_text(label, exact=False).first
                        try:
                            if loc.count():
                                loc.click(timeout=3000)
                                clicked = True
                        except Exception:  # noqa: BLE001
                            clicked = False
                    if not clicked:
                        continue
                    page.wait_for_timeout(3500)
                    raw = page.evaluate(
                        """() => ({
                          href: location.href,
                          text: (document.body && document.body.innerText || '').slice(0, 15000),
                          tels: [...document.querySelectorAll('a[href^="tel:"]')].map(a => a.getAttribute('href') || ''),
                          mails: [...document.querySelectorAll('a[href^="mailto:"]')].map(a => a.getAttribute('href') || ''),
                          title: document.title || ''
                        })"""
                    )
                    # Si téléphone trouvé, on arrête
                    probe = _parse_page(raw if isinstance(raw, dict) else {})
                    if probe.get("patient_phone"):
                        break
                if not clicked:
                    raise RuntimeError(f"Carte introuvable pour {label} {date} {time_s}")
                if raw is None:
                    raise RuntimeError(f"Enrich vide pour {label} {date} {time_s}")
            finally:
                ctx.close()
    parsed = _parse_page(raw if isinstance(raw, dict) else {})
    bad_name = re.search(
        r"infos?\s+administratives?|trouver un|identit|d[ée]tails du rendez",
        parsed.get("patient_name") or "",
        re.I,
    )
    if (not parsed.get("patient_name") or bad_name) and label:
        parsed["patient_name"] = label
    return parsed


def _goto_next_week(page: Any) -> None:
    """Passe à la semaine suivante (URL relative ou bouton navigateur)."""
    import re as _re
    from datetime import datetime, timedelta

    url = page.url or ""
    # Prefer deterministic URL: /calendar/YYYY-MM-DD/week
    m = _re.search(r"/calendar/(\d{4}-\d{2}-\d{2})/week", url)
    if m:
        base = datetime.strptime(m.group(1), "%Y-%m-%d")
        nxt = (base + timedelta(days=7)).strftime("%Y-%m-%d")
        page.goto(f"https://pro.doctolib.fr/calendar/{nxt}/week", wait_until="domcontentloaded", timeout=45_000)
        page.wait_for_timeout(2500)
        return
    # today/week → jump +7 days from today
    if "/calendar" in url:
        nxt = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%d")
        page.goto(f"https://pro.doctolib.fr/calendar/{nxt}/week", wait_until="domcontentloaded", timeout=45_000)
        page.wait_for_timeout(2500)
        return
    for sel in (
        'button[aria-label*="Semaine suivante"]',
        'button[aria-label*="semaine suivante"]',
        'button[aria-label*="Suivant"]',
        'button[aria-label*="Next"]',
    ):
        try:
            loc = page.locator(sel).first
            if loc.count() and loc.is_visible():
                loc.click(timeout=2000)
                page.wait_for_timeout(2500)
                return
        except Exception:  # noqa: BLE001
            continue
    page.keyboard.press("ArrowRight")
    page.wait_for_timeout(2500)


def _extract_week_events(page: Any) -> list[dict[str, Any]]:
    """Extrait les cartes RDV de la vue semaine (coordonnees + date/heure/label)."""
    js_path = Path(__file__).with_name("agenda_extract_week.js")
    js = js_path.read_text(encoding="utf-8")
    data = page.evaluate(js)
    events = []
    if isinstance(data, dict):
        events = list(data.get("events") or [])
        log.info(
            "doctolib extract meta days=%s start=%s year=%s month=%s raw_cards=%s events=%s",
            data.get("foundDays"),
            data.get("startDay"),
            data.get("year"),
            data.get("month"),
            data.get("rawCards"),
            len(events),
        )
    return [e for e in events if isinstance(e, dict)]

