#!/usr/bin/env python3
"""
rain_alert.py — Powiadomienie na telefon ~2h przed startem opadów deszczu.

Źródła danych (kolejność wg priorytetu, konfigurowalne):
  1. IMGW-PIB  — OFICJALNE, darmowe, publiczne API (https://danepubliczne.imgw.pl):
        * ostrzeżenia meteorologiczne (warningsmeteo) -> moment startu opadów/burz,
        * dane synoptyczne (synop) -> nowcast (czy już pada na najbliższej stacji).
  2. Open-Meteo — OPCJONALNE (domyślnie WYŁĄCZONE). Otwarte, darmowe API z godzinową
        prognozą opadów dla dowolnych współrzędnych. Włącz tylko jeśli świadomie
        akceptujesz jego licencję (patrz README — kwestie komercyjne dla tequipy).

Kanał powiadomień: ntfy.sh (darmowy push na telefon, bez konta).

Aplikacja jest BEZSTANOWA między uruchomieniami poza plikiem stanu (state file),
który zapobiega wysyłaniu wielokrotnych powiadomień o tym samym zdarzeniu.
Przeznaczona do uruchamiania cyklicznie (np. co 15 min) przez cron / scheduler.

Źródłem pochodzenia danych pomiarowych jest Instytut Meteorologii i Gospodarki
Wodnej - Państwowy Instytut Badawczy.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import logging
import math
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional
from zoneinfo import ZoneInfo

import requests

LOG = logging.getLogger("rain_alert")

PL_TZ = ZoneInfo("Europe/Warsaw")

IMGW_SYNOP = "https://danepubliczne.imgw.pl/api/data/synop"
IMGW_WARNINGS_METEO = "https://danepubliczne.imgw.pl/api/data/warningsmeteo"
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"

# Kody/słowa kluczowe ostrzeżeń meteo IMGW oznaczające opady deszczu.
RAIN_KEYWORDS = ("deszcz", "opady deszcz", "burz", "ulew", "nawalne")

USER_AGENT = "tequipy-rain-alert/1.0 (+kontakt: it@tequipy.com)"


# --------------------------------------------------------------------------- #
# Konfiguracja
# --------------------------------------------------------------------------- #
@dataclass
class Config:
    # Lokalizacja
    latitude: float
    longitude: float
    # IMGW
    synop_station: str = "warszawa"        # nazwa lub id stacji synoptycznej
    teryt_prefixes: list[str] = field(default_factory=list)
    # np. ["14"] = woj. mazowieckie; ["1465"] = m. Warszawa. Pusta lista = brak filtra.
    # Logika
    lead_minutes: int = 120                # ile minut przed startem opadów alarmować
    window_minutes: int = 20               # tolerancja okna (dopasuj do interwału crona)
    rain_threshold_mm: float = 0.2         # próg opadu (mm/h) uznawany za "pada"
    # Źródła
    use_imgw_warnings: bool = True
    use_imgw_nowcast: bool = True
    use_open_meteo: bool = False           # patrz README (licencja / użycie komercyjne)
    # Powiadomienia (ntfy.sh)
    ntfy_server: str = "https://ntfy.sh"
    ntfy_topic: str = ""                   # WYMAGANE — np. "tequipy-deszcz-9f2a"
    # Stan
    state_file: str = "rain_alert_state.json"

    @staticmethod
    def load(path: str) -> "Config":
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return Config(**data)


# --------------------------------------------------------------------------- #
# Pomocnicze
# --------------------------------------------------------------------------- #
def _norm(text: str) -> str:
    """Usuwa polskie znaki diakrytyczne i zamienia na małe litery."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower().strip()


def _parse_imgw_dt(value: str) -> Optional[dt.datetime]:
    """Parsuje datę IMGW (różne formaty) -> aware datetime w strefie PL."""
    if not value:
        return None
    value = value.strip().replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d %H"):
        try:
            naive = dt.datetime.strptime(value[: len(fmt) + 2], fmt)
            return naive.replace(tzinfo=PL_TZ)
        except ValueError:
            continue
    LOG.warning("Nie udało się sparsować daty IMGW: %r", value)
    return None


# --------------------------------------------------------------------------- #
# Źródła danych
# --------------------------------------------------------------------------- #
def imgw_warning_rain_start(cfg: Config, now: dt.datetime) -> Optional[dt.datetime]:
    """Najwcześniejszy start ostrzeżenia o deszczu/burzy obowiązujący DZIŚ i w przyszłości.

    Zwraca aware datetime (PL) startu opadów lub None.
    """
    try:
        resp = requests.get(
            IMGW_WARNINGS_METEO, headers={"User-Agent": USER_AGENT}, timeout=30
        )
        resp.raise_for_status()
        warnings = resp.json()
    except Exception as exc:  # noqa: BLE001
        LOG.error("IMGW warnings — błąd pobierania: %s", exc)
        return None

    if not isinstance(warnings, list):
        LOG.warning("IMGW warnings — nieoczekiwany format odpowiedzi.")
        return None

    today = now.date()
    candidates: list[dt.datetime] = []

    for w in warnings:
        name = _norm(str(w.get("nazwa_zdarzenia", "")))
        if not any(k in name for k in RAIN_KEYWORDS):
            continue

        # Filtr regionu po kodach TERYT (jeśli skonfigurowany).
        if cfg.teryt_prefixes:
            teryt_field = str(w.get("teryt", ""))
            teryt_codes = [t.strip() for t in teryt_field.replace(";", ",").split(",")]
            if not any(
                code.startswith(pref)
                for code in teryt_codes
                for pref in cfg.teryt_prefixes
            ):
                continue

        start = _parse_imgw_dt(str(w.get("obowiazuje_od", "")))
        end = _parse_imgw_dt(str(w.get("obowiazuje_do", "")))
        if start is None:
            continue
        # Interesują nas opady zaczynające się dziś i jeszcze nierozpoczęte.
        if start.date() != today:
            continue
        if start <= now:
            continue
        if end is not None and end < now:
            continue
        candidates.append(start)
        LOG.info("Ostrzeżenie IMGW: %s start=%s", w.get("nazwa_zdarzenia"), start)

    return min(candidates) if candidates else None


def imgw_nowcast_raining(cfg: Config) -> bool:
    """True, jeśli najbliższa stacja synoptyczna raportuje aktualny opad > 0."""
    url = f"{IMGW_SYNOP}/station/{_norm(cfg.synop_station)}"
    try:
        resp = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=30)
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        LOG.error("IMGW synop — błąd pobierania: %s", exc)
        return False
    if isinstance(data, list):
        data = data[0] if data else {}
    try:
        suma = float(str(data.get("suma_opadu", "0")).replace(",", "."))
    except ValueError:
        suma = 0.0
    LOG.info("IMGW nowcast (stacja %s): suma_opadu=%.2f mm", cfg.synop_station, suma)
    return suma >= cfg.rain_threshold_mm


def open_meteo_rain_start(cfg: Config, now: dt.datetime) -> Optional[dt.datetime]:
    """Najwcześniejsza godzina DZIŚ z prognozowanym opadem >= próg (Open-Meteo).

    Wywoływane tylko gdy cfg.use_open_meteo == True.
    """
    params = {
        "latitude": cfg.latitude,
        "longitude": cfg.longitude,
        "hourly": "precipitation",
        "timezone": "Europe/Warsaw",
        "forecast_days": 1,
    }
    try:
        resp = requests.get(
            OPEN_METEO, params=params, headers={"User-Agent": USER_AGENT}, timeout=30
        )
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        LOG.error("Open-Meteo — błąd pobierania: %s", exc)
        return None

    hourly = data.get("hourly", {})
    times = hourly.get("time", [])
    precip = hourly.get("precipitation", [])
    today = now.date()
    for t_str, p in zip(times, precip):
        try:
            t = dt.datetime.fromisoformat(t_str).replace(tzinfo=PL_TZ)
        except ValueError:
            continue
        if t.date() != today or t <= now:
            continue
        if p is not None and float(p) >= cfg.rain_threshold_mm:
            LOG.info("Open-Meteo: start opadów %s (%.2f mm)", t, p)
            return t
    return None


# --------------------------------------------------------------------------- #
# Powiadomienia
# --------------------------------------------------------------------------- #
def send_ntfy(cfg: Config, title: str, message: str, tags: str = "rain,umbrella") -> bool:
    if not cfg.ntfy_topic:
        LOG.error("Brak ntfy_topic w konfiguracji — nie mogę wysłać powiadomienia.")
        return False
    url = f"{cfg.ntfy_server.rstrip('/')}/{cfg.ntfy_topic}"
    try:
        resp = requests.post(
            url,
            data=message.encode("utf-8"),
            headers={
                "Title": title.encode("utf-8"),
                "Tags": tags,
                "Priority": "high",
                "User-Agent": USER_AGENT,
            },
            timeout=30,
        )
        resp.raise_for_status()
    except Exception as exc:  # noqa: BLE001
        LOG.error("ntfy — błąd wysyłki: %s", exc)
        return False
    LOG.info("Powiadomienie wysłane na %s", url)
    return True


# --------------------------------------------------------------------------- #
# Stan (anty-spam)
# --------------------------------------------------------------------------- #
def load_state(cfg: Config) -> dict:
    p = Path(cfg.state_file)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}
    return {}


def save_state(cfg: Config, state: dict) -> None:
    Path(cfg.state_file).write_text(
        json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8"
    )


# --------------------------------------------------------------------------- #
# Główna logika
# --------------------------------------------------------------------------- #
def decide_and_notify(cfg: Config, now: Optional[dt.datetime] = None,
                      dry_run: bool = False) -> dict:
    """Zwraca słownik z decyzją (przydatne do testów)."""
    now = now or dt.datetime.now(PL_TZ)

    # 1. Wyznacz najwcześniejszy start opadów dziś z włączonych źródeł.
    starts: list[dt.datetime] = []
    source = None
    if cfg.use_imgw_warnings:
        s = imgw_warning_rain_start(cfg, now)
        if s:
            starts.append(s)
            source = "IMGW (ostrzeżenie)"
    if cfg.use_open_meteo:
        s = open_meteo_rain_start(cfg, now)
        if s and (not starts or s < min(starts)):
            starts.append(s)
            source = "Open-Meteo (prognoza godzinowa)"

    rain_start = min(starts) if starts else None

    # 2. Nowcast — czy już pada (sygnał pomocniczy / awaryjny).
    raining_now = cfg.use_imgw_nowcast and imgw_nowcast_raining(cfg)

    result = {
        "now": now.isoformat(),
        "rain_start": rain_start.isoformat() if rain_start else None,
        "source": source,
        "raining_now": raining_now,
        "alerted": False,
        "reason": None,
    }

    if rain_start is None:
        result["reason"] = "Brak prognozowanych opadów dziś."
        LOG.info(result["reason"])
        return result

    minutes_to_start = (rain_start - now).total_seconds() / 60.0
    # Alarmujemy gdy wchodzimy w okno [lead, lead - window] minut przed startem.
    in_window = (cfg.lead_minutes - cfg.window_minutes) <= minutes_to_start <= cfg.lead_minutes
    result["minutes_to_start"] = round(minutes_to_start, 1)

    if not in_window:
        result["reason"] = (
            f"Do startu opadów {minutes_to_start:.0f} min — poza oknem alarmu "
            f"(~{cfg.lead_minutes} min przed)."
        )
        LOG.info(result["reason"])
        return result

    # Dedup po zdarzeniu (data + godzina startu).
    event_key = f"{now.date().isoformat()}|{rain_start.isoformat()}"
    state = load_state(cfg)
    if state.get("last_alert_key") == event_key:
        result["reason"] = "Już wysłano powiadomienie dla tego zdarzenia."
        LOG.info(result["reason"])
        return result

    hh = rain_start.strftime("%H:%M")
    title = "☔ Deszcz za ~2h"
    message = (
        f"Prognozowany start opadów dziś o {hh} (za ~{minutes_to_start:.0f} min).\n"
        f"Źródło: {source}.\n"
        f"Weź parasol / zaplanuj wyjście wcześniej."
    )
    if raining_now:
        message += "\n(Najbliższa stacja IMGW już notuje opad.)"

    if dry_run:
        LOG.info("[DRY-RUN] %s | %s", title, message.replace(chr(10), " "))
        result["alerted"] = True
        result["reason"] = "DRY-RUN — powiadomienie nie zostało wysłane."
        return result

    if send_ntfy(cfg, title, message):
        state["last_alert_key"] = event_key
        save_state(cfg, state)
        result["alerted"] = True
        result["reason"] = "Powiadomienie wysłane."
    else:
        result["reason"] = "Błąd wysyłki powiadomienia."
    return result


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Powiadomienie ~2h przed deszczem.")
    parser.add_argument("-c", "--config", default="config.json", help="ścieżka do config.json")
    parser.add_argument("--dry-run", action="store_true", help="nie wysyłaj, tylko zaloguj")
    parser.add_argument("--test-notify", action="store_true",
                        help="wyślij testowe powiadomienie i zakończ")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.INFO if args.verbose else logging.WARNING,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    try:
        cfg = Config.load(args.config)
    except FileNotFoundError:
        print(f"Brak pliku konfiguracji: {args.config} (skopiuj config.example.json).",
              file=sys.stderr)
        return 2

    if args.test_notify:
        ok = send_ntfy(cfg, "✅ Test rain_alert", "Powiadomienia działają.", tags="white_check_mark")
        return 0 if ok else 1

    result = decide_and_notify(cfg, dry_run=args.dry_run)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
