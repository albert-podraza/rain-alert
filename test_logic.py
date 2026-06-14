#!/usr/bin/env python3
"""Testy logiki okna alarmu — bez wywołań sieciowych (monkeypatch źródeł)."""
import datetime as dt
import sys

import rain_alert as ra
from rain_alert import Config, PL_TZ


def make_cfg(**kw) -> Config:
    base = dict(latitude=52.23, longitude=21.01, ntfy_topic="test",
                use_imgw_nowcast=False, use_imgw_warnings=True, use_open_meteo=False,
                state_file="/tmp/_ra_state.json")
    base.update(kw)
    return Config(**base)


def run():
    import pathlib
    pathlib.Path("/tmp/_ra_state.json").unlink(missing_ok=True)
    now = dt.datetime(2026, 6, 14, 13, 0, tzinfo=PL_TZ)
    passed = 0
    total = 0

    def check(name, cond):
        nonlocal passed, total
        total += 1
        status = "OK " if cond else "FAIL"
        if cond:
            passed += 1
        print(f"[{status}] {name}")

    # Scenariusz A: deszcz o 15:00 -> 2h przed = 13:00 -> w oknie -> alarm (dry-run)
    ra.imgw_warning_rain_start = lambda cfg, n: dt.datetime(2026, 6, 14, 15, 0, tzinfo=PL_TZ)
    r = ra.decide_and_notify(make_cfg(), now=now, dry_run=True)
    check("A: alarm gdy ~120 min przed startem", r["alerted"] is True)
    check("A: minutes_to_start == 120", r["minutes_to_start"] == 120)

    # Scenariusz B: deszcz o 18:00 -> 5h przed -> poza oknem -> brak alarmu
    ra.imgw_warning_rain_start = lambda cfg, n: dt.datetime(2026, 6, 14, 18, 0, tzinfo=PL_TZ)
    r = ra.decide_and_notify(make_cfg(), now=now, dry_run=True)
    check("B: brak alarmu gdy 5h przed startem", r["alerted"] is False)

    # Scenariusz C: brak prognozy opadów -> brak alarmu
    ra.imgw_warning_rain_start = lambda cfg, n: None
    r = ra.decide_and_notify(make_cfg(), now=now, dry_run=True)
    check("C: brak alarmu gdy brak opadów", r["alerted"] is False)

    # Scenariusz D: deszcz o 14:00 -> 60 min przed -> poza oknem (okno tylko ~120 min)
    ra.imgw_warning_rain_start = lambda cfg, n: dt.datetime(2026, 6, 14, 14, 0, tzinfo=PL_TZ)
    r = ra.decide_and_notify(make_cfg(), now=now, dry_run=True)
    check("D: brak alarmu gdy 60 min przed (za późno na okno 2h)", r["alerted"] is False)

    # Scenariusz E: dedup — drugi przebieg w tym samym oknie nie wysyła ponownie
    import pathlib, json
    pathlib.Path("/tmp/_ra_state.json").unlink(missing_ok=True)
    ra.imgw_warning_rain_start = lambda cfg, n: dt.datetime(2026, 6, 14, 15, 0, tzinfo=PL_TZ)
    cfg = make_cfg()
    ra.decide_and_notify(cfg, now=now, dry_run=False)  # zapisze stan (ntfy nie wyśle -> ale...)
    # ntfy wyśle błąd (brak sieci) -> stan może nie zapisać; symulujemy stan ręcznie:
    pathlib.Path("/tmp/_ra_state.json").write_text(json.dumps(
        {"last_alert_key": f"2026-06-14|{dt.datetime(2026,6,14,15,0,tzinfo=PL_TZ).isoformat()}"}))
    r = ra.decide_and_notify(cfg, now=now, dry_run=True)
    check("E: dedup blokuje powtórne powiadomienie", r["alerted"] is False)

    # Scenariusz F: lead=180 (3h) konfigurowalne -> deszcz o 16:00, now 13:00 -> alarm
    ra.imgw_warning_rain_start = lambda cfg, n: dt.datetime(2026, 6, 14, 16, 0, tzinfo=PL_TZ)
    pathlib.Path("/tmp/_ra_state.json").unlink(missing_ok=True)
    r = ra.decide_and_notify(make_cfg(lead_minutes=180), now=now, dry_run=True)
    check("F: konfigurowalny lead=180 min działa", r["alerted"] is True)

    print(f"\n{passed}/{total} testów przeszło.")
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(run())
