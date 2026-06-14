# Rain Alert — powiadomienie ~2h przed deszczem

Aplikacja wysyła powiadomienie push na telefon, gdy w danym dniu prognozowane są
opady deszczu — z wyprzedzeniem ok. 2 godzin przed ich startem.

---

## 1. Analiza meteo.pl — czy jest publiczne API?

**meteo.pl** prowadzi **ICM, Uniwersytet Warszawski** (numeryczna prognoza pogody,
modele UM i WRF). Serwis ma API pod adresem `api.meteo.pl`, ale **nie jest to otwarte,
publiczne API**. Z regulaminu i FAQ wynika:

- Pobieranie prognoz przez API jest możliwe, ale do **celów badawczych / prac
  dyplomowych** wymaga **oficjalnego pisma** na `meteo@icm.edu.pl`.
- **Tworzenie aplikacji** (mobilnych lub innych programów) na danych ICM jest wprost
  zabronione bez **uprzedniej, pisemnej zgody ICM**.
- **Sprzedaż** prognoz ICM oraz **użycie komercyjne** — niedozwolone bez odrębnej umowy.
- Dekompilacja wartości z meteogramów dozwolona tylko na własny, niekomercyjny użytek.

**Wniosek dla tequipy:** zbudowanie firmowej aplikacji na danych meteo.pl/ICM byłoby
użyciem komercyjnym, którego regulamin zabrania bez podpisanej umowy. Dlatego aplikacja
**nie korzysta z meteo.pl**, tylko z otwartego, oficjalnego API **IMGW-PIB**.

## 2. Wybrane źródło danych — IMGW-PIB (oficjalne, otwarte)

`https://danepubliczne.imgw.pl` to oficjalny portal danych publicznych IMGW-PIB.
Bez klucza API, na podstawie ustawy o otwartych danych.

Istotne ograniczenie techniczne: **oficjalne, darmowe API IMGW udostępnia obserwacje
(stacje synoptyczne/meteo) oraz ostrzeżenia meteorologiczne — nie udostępnia gotowej,
godzinowej prognozy opadów dla dowolnego punktu.** Dlatego aplikacja realizuje wymóg
„2h przed startem opadów" na dwa oficjalne sposoby:

1. **Ostrzeżenia meteo IMGW** (`warningsmeteo`) — zawierają moment `obowiazuje_od`
   dla zdarzeń typu *intensywne opady deszczu / burze*. To daje czas startu opadów →
   powiadomienie wysyłane ~2h wcześniej. (Uwaga: ostrzeżenia obejmują znaczące opady,
   nie każdą mżawkę.)
2. **Nowcast synoptyczny** (`synop`) — sprawdza, czy na najbliższej stacji **już pada**
   (sygnał pomocniczy).

> **Licencja IMGW (ważne dla tequipy):** dane do **celów prywatnych** są darmowe.
> Użycie w **działalności gospodarczej** danych z podstawowej sieci pomiarowej może
> wymagać umowy z IMGW (§3 regulaminu) — *dane o wysokiej wartości* (m.in. prognozy
> z dyrektywy UE 2023/138) są wolne w każdym celu. Przy wdrożeniu firmowym potwierdź
> status u IMGW (`biznes@imgw.pl`). Wymagana atrybucja:
> „Źródłem pochodzenia danych jest Instytut Meteorologii i Gospodarki Wodnej –
> Państwowy Instytut Badawczy".

### Opcjonalnie: pełna prognoza godzinowa
Jeśli potrzebujesz alertu o **każdym** deszczu (nie tylko ostrzeżeniach), w konfiguracji
można włączyć `use_open_meteo: true`. **Open-Meteo** to otwarte API z godzinową prognozą
opadów dla współrzędnych; darmowe do użytku niekomercyjnego, z płatnym planem
komercyjnym. Domyślnie **wyłączone** — decyzję licencyjną podejmij świadomie.

## 3. Powiadomienia — ntfy.sh

Darmowy push na telefon, bez konta:
1. Zainstaluj aplikację **ntfy** (Google Play / App Store).
2. Wymyśl unikalny, trudny do odgadnięcia temat (topic), np. `tequipy-deszcz-9f2a7c`.
3. W aplikacji ntfy: **Subscribe to topic** → wpisz ten sam temat.
4. Wpisz go w `config.json` jako `ntfy_topic`.

(Każdy, kto zna nazwę tematu, może wysyłać/odbierać — dlatego użyj losowego sufiksu,
a dla wdrożenia firmowego rozważ własny serwer ntfy lub uwierzytelnianie.)

---

## 4. Instalacja i uruchomienie

```bash
pip install -r requirements.txt
cp config.example.json config.json
# uzupełnij współrzędne, stację, teryt_prefixes i ntfy_topic
```

Test powiadomień (powinno przyjść na telefon):
```bash
python3 rain_alert.py -c config.json --test-notify
```

Próbny przebieg (bez wysyłki, pokazuje decyzję jako JSON):
```bash
python3 rain_alert.py -c config.json --dry-run -v
```

Normalne uruchomienie (wyśle alert jeśli jesteśmy ~2h przed deszczem):
```bash
python3 rain_alert.py -c config.json
```

### Konfiguracja (`config.json`)
| Pole | Znaczenie |
|---|---|
| `latitude` / `longitude` | współrzędne lokalizacji (dla Open-Meteo) |
| `synop_station` | nazwa lub id stacji synoptycznej IMGW (np. `warszawa`, `krakow`) |
| `teryt_prefixes` | filtr regionu ostrzeżeń, np. `["14"]` = mazowieckie, `["1465"]` = m. st. Warszawa; `[]` = brak filtra |
| `lead_minutes` | ile minut przed startem opadów alarmować (domyślnie `120` = 2h) |
| `window_minutes` | tolerancja okna — ustaw ≈ interwał crona (domyślnie `20`) |
| `rain_threshold_mm` | próg opadu uznawany za „pada" (mm/h) |
| `use_imgw_warnings` / `use_imgw_nowcast` / `use_open_meteo` | włącz/wyłącz źródła |
| `ntfy_topic` | Twój temat ntfy (WYMAGANE) |

## 5. Uruchamianie cykliczne (cron)

Skrypt jest bezstanowy (poza plikiem `state_file`, który blokuje duplikaty). Uruchamiaj
go co ~15 minut. Ustaw `window_minutes` ≈ interwał, żeby nie przegapić okna 2h.

**Linux/macOS (cron)** — co 15 min:
```cron
*/15 * * * * cd /sciezka/do/app && /usr/bin/python3 rain_alert.py -c config.json >> rain_alert.log 2>&1
```

**macOS (launchd)** lub **Windows (Task Scheduler)** — analogicznie, harmonogram co 15 min.

> Wskazówka: dane IMGW odświeżają się ~co godzinę — odpytywanie częściej niż co 15 min
> nie ma sensu i niepotrzebnie obciąża API.

## 6. Testy
```bash
python3 test_logic.py
```
Sprawdza logikę okna alarmu (2h przed startem), dedup i konfigurowalny `lead_minutes`
na danych syntetycznych (bez sieci).

---

## Źródła
- meteo.pl — zasady korzystania / FAQ: https://www.meteo.pl/faq-category/zasady-korzystania-z-prognoz
- IMGW-PIB — opis API i regulamin: https://danepubliczne.imgw.pl/apiinfo
- ntfy.sh: https://ntfy.sh
- Open-Meteo (opcjonalnie): https://open-meteo.com
