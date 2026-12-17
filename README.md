# view_tracker_ai_1

Interaktywna aplikacja webowa do śledzenia historii liczników ofert Allegro: zbiera snapshoty
wyświetleń i obserwujących, liczy trendy, rysuje wykresy i pokazuje zdarzenia ofert.
Projekt zaliczeniowy na studiach AI. Działa w trybie **sandbox-first**, a bez konta Allegro
da się ją uruchomić na **danych syntetycznych** (oznaczonych jako demo).

> **Wersja 2.0.0** zmieniła paradygmat: zamiast komend CLI i plików wynikowych jest aplikacja
Streamlit. Wersja 1.0 (CLI, wykresy PNG, raport HTML, komentarz AI) jest zachowana w historii
gita i na tagu `v1.0`. Funkcje AI oraz eksportu plików zostały **wycofane** (patrz §10).
> **2.0.1** domyka wymagania §6 SPEC: lista ofert z wyszukiwaniem/filtrem/sortowaniem,
> automatyczne odpytywanie logowania, dwie osie dla metryki „oba”, blokada zbierania do bazy
> demo i plakietki „DANE SYNTETYCZNE” w tabelach.
> **2.1.0** to scalenie `release/2.0` z gałęzią `main` (merge commit, tag `v2.1.0`); obie
> gałęzie wskazują ten sam commit.
> **2.2.0** wydaje zmiany, które po 2.1.0 trafiły do repo bez własnego numeru: motyw „warm
> glass”, pomarańczowe obramowanie pól wyboru, limonkowe słupki przyrostu, uproszczony panel
> Oferta (bez wielokrotnego wyboru) oraz launcher `run.py`/`start.bat` dla Windows.

## 1. Cel

Panel sprzedawcy na Allegro pokazuje tylko **bieżące** liczniki oferty — nie widać, czy
zainteresowanie rośnie, czy spada po zmianie ceny, tytułu albo zdjęć. API Allegro nie udostępnia
historii tych liczb, więc aplikacja buduje ją sama: cyklicznie zapisuje snapshoty do SQLite,
a potem liczy z nich przyrosty, trend, pokrycie i anomalie (spadki licznika).

Efekt dla użytkownika: wybierasz ofertę i zakres, a aplikacja pokazuje wykres, liczby, ranking
ofert, porównanie okresów, zdarzenia oferty i adnotacje — bez terminala i bez plików pośrednich.
W **Podsumowaniu AI** DeepSeek pomaga ocenić wyniki ofert i wskazać te, które warto ręcznie
zweryfikować. Prognozę poziomu licznika wyświetleń na 7 dni liczy aplikacja, nie model AI.

## 2. Interfejs

Aplikacja ma sześć widoków (szczegóły w [`docs/ui-flows.md`](docs/ui-flows.md)):

- **Przegląd** — osiem kafli „ogółem” (poziom, przyrost z porównaniem okresów, mediana,
  obserwujący, spadki), banner alertów i ranking ofert z linkami.
- **Oferta** — lista ofert z wyszukiwaniem/filtrem/sortowaniem i jednym wyborem oferty
  (wielokrotny wybór jest tylko na Porównaniu), wykres Plotly (poziom + dzienne przyrosty,
  anomalie, znaczniki zdarzeń, przerywana prognoza limitowana jakością danych), panel **Analiza tej oferty (AI)**, karta podsumowania, „co nowego”, adnotacje i alerty.
- **Porównanie** — indeks 100 dla 2–5 ofert, tabela i porównanie okresów.
- **Podsumowanie AI** — tabela ocen ofert z filtrem i linkami, prognozami, historią raportów
  i porównaniem z poprzednią analizą. Generowanie wymaga `DEEPSEEK_API_KEY`.
- **Dane** — logowanie device flow, „Odśwież teraz”, przebiegi i tryb ciągły.
- **Ustawienia** — ścieżki, wersje, generowanie danych demo.

**Podsumowanie AI (DeepSeek).** Wybierz zakres i kliknij **Wygeneruj podsumowanie AI**, albo
użyj **Wyjaśnij tę ofertę (AI)** w widoku konkretnej oferty. Przy większym katalogu do jednego
raportu trafia maks. 12 ofert z pomiarami, z obu krańców rankingu przyrostu wyświetleń, gdy
jest dostatecznie dużo porównywalnych ofert. Pozostałe oferty sprawdzisz osobno. Możesz wybrać
`deepseek-chat`, `deepseek-reasoner` lub model z konfiguracji. W czasie przesyłania raportu
aplikacja pokazuje postęp; zapisuje tylko kompletny i poprawny JSON. „Do rozważenia usunięcia”
to rekomendacja do ręcznej weryfikacji, nie akcja w Allegro.

Przełącznik **Nie wysyłaj nazw ofert** jest domyślnie włączony: DeepSeek dostaje ID zamiast nazw,
bez etykiet adnotacji i nieznanych typów zdarzeń. Lokalny raport nadal pokazuje nazwy. W panelu
**Dopytaj o raport** odpowiedź pojawia się na bieżąco. Chat analizuje tylko wybrany zapis,
pamięta do trzech wcześniejszych wymian w sesji i nie aktualizuje oferty ani raportu.
Nie wpisuj w pytaniach danych wrażliwych.

Raporty zapisują się w SQLite osobno dla bazy, zakresu i oferty (lub raportu katalogowego).
Możesz otworzyć ostatnie 20 zapisów z danego zakresu, porównać wspólne oferty z wcześniejszym
raportem i wygenerować nowy. Do odczytu historii i lokalnej prognozy nie trzeba klucza API.
Po restarcie historii nie będzie tylko wtedy, gdy środowisko utraci sam plik SQLite (np. przy
wymianie efemerycznego dysku Streamlit Community Cloud).

Prognoza szacuje **poziom licznika za 7 dni**, a nie liczbę nowych wyświetleń. Może wskazywać
spadek. Aplikacja używa maks. 28 dni danych; wymaga min. 5 dni z pomiarami, wypełnienia co
najmniej połowy okresu obserwacji i odczytu nie starszego niż 48 h. Przedział z błędów
historycznego dopasowania jest orientacyjny. Metodę wybiera na podstawie historycznych prób
siedmiodniowych: ostatni odczyt, odporny trend liniowy lub sezonowość tygodniowa, gdy danych
jest dość na uczciwe porównanie. Gdy nie ma podstaw do porównania, zostaje trend.

Raport AI zapisuje prognozy w SQLite. Bez klucza API możesz też użyć przycisku
**Zapisz prognozę do weryfikacji** przy wykresie oferty. W panelu **Skuteczność zapisanych prognoz**
zobaczysz wynik po pojawieniu się pomiaru w terminie lub do 48 h po nim. MAE pokazuje średni
błąd w jednostkach licznika, a MAPE — w procentach (bez rzeczywistych zer). Prognozy demo i API
są oceniane osobno.

Klucz ustaw jako `DEEPSEEK_API_KEY` w lokalnej konfiguracji lub w *Settings → Secrets* na
Streamlit Community Cloud. Raport pokazuje tokeny zwrócone przez API i orientacyjny koszt,
jeśli podasz obie stawki na milion tokenów dla domyślnego modelu z konfiguracji (bez rabatów
za cache i bez ponowień). Przy innym modelu lub braku danych o użyciu aplikacja nie zgaduje ceny.

Zrzuty ekranu są celowo pominięte — dokumentacja opisuje interfejs tekstowo.

**Motyw:** „warm glass” — ciepły gradient z rozmytymi kulami i pierścieniami rysowanymi w CSS,
szklane panele (`backdrop-filter`), cienkie białe linie i atramentowa typografia. Paleta
widżetów (tabele, inputy) jest w `.streamlit/config.toml`; dekoracje i styl wstrzykuje
`ui/theme.py`. Motyw nie pobiera żadnych obrazów ani fontów z sieci. Zmiana samego CSS działa
po odświeżeniu strony; zmiana palety w `config.toml` wymaga restartu serwera.

## 3. Wymagania i instalacja

- Python **3.11+** (testowane na 3.14.6), Windows / Linux / macOS,
- konto Allegro Sandbox (opcjonalnie — tryb demo działa bez konta).

```bash
pip install -r requirements.txt
pip install -e .            # pakiet z src/ → `python -m view_tracker_ai_1.ui`
```

Instalacja deweloperska (testy, lint):

```bash
pip install -r requirements-dev.txt
pip install -e .
```

## 4. Konfiguracja

Skopiuj `.env.example` do `.env` (poza repo — plik jest w `.gitignore`) i uzupełnij:

| Zmienna | Znaczenie | Wymagana |
|---|---|---|
| `ALLEGRO_CLIENT_ID` / `ALLEGRO_CLIENT_SECRET` | klucze aplikacji sandbox | tak (API) |
| `ALLEGRO_ENV` | `sandbox` albo `prod` | nie (dom. `sandbox`) |
| `ALLEGRO_USER_AGENT` | obowiązkowy nagłówek UA | nie (jest domyślny: `view_tracker_ai_1/2.2.0 (+https://github.com/DomDom2005/view_tracker_ai_1)`) |
| `TOKEN_STORE_PATH` | plik z tokenami | nie (dom. `~/.config/view_tracker_ai_1/tokens.json`; gdy katalog domowy nie jest zapisywalny — patrz §5 — wskaż ścieżkę w projekcie) |
| `DB_PATH` | baza SQLite | nie (dom. `data/sandbox.db`) |
| `ALLOW_PROD_WRITES` | zapisy do API na produkcji | nie (dom. zablokowane) |
| `LOG_LEVEL` | `DEBUG`/`INFO`/`WARNING`/`ERROR` | nie (dom. `INFO`) |
| `DEEPSEEK_API_KEY` | klucz API DeepSeek do podsumowania AI | nie (strona AI działa bez, przycisk wyłączony) |
| `DEEPSEEK_MODEL` | model DeepSeek | nie (dom. `deepseek-chat`) |
| `DEEPSEEK_BASE_URL` | bazowy URL API DeepSeek | nie (dom. `https://api.deepseek.com`) |
| `DEEPSEEK_INPUT_USD_PER_MILLION` / `DEEPSEEK_OUTPUT_USD_PER_MILLION` | stawki w USD za milion tokenów wejścia i wyjścia (z kropką dziesiętną) | nie |

Bez `.env` aplikacja **uruchomi się** (tryb demo i podgląd bazy), ale logowanie do API
i zbieranie danych nie będą działać.

**Wdrożenie na Streamlit Community Cloud.** Cloud nie dostaje `.env` (jest w `.gitignore`),
więc klucze wpisz w *Settings → Secrets* panelu (format TOML; wzór: `.streamlit/secrets.example.toml`).
Aplikacja sięga po `st.secrets` jako uzupełnienie: zmienne środowiskowe i `.env` mają
pierwszeństwo, sekrety wypełniają braki — dlatego logowanie działa i lokalnie, i na Cloud.
Main file path w ustawieniach deployu: `streamlit_app.py`.

## 5. Uruchomienie

Najprościej — launcher w katalogu repo (nie wymaga `pip install -e .`):

```bash
python run.py                          # http://127.0.0.1:8501
python run.py --server.port 8600
```

Na Windows można też **dwuklikiem** uruchomić `start.bat` (woła `run.py` i zostawia okno przy błędzie).

**Ograniczone uprawnienia / sandbox.** Tokeny trafiają domyślnie do `~/.config/view_tracker_ai_1/`,
czyli poza katalog projektu. Jeśli proces nie może pisać poza tym katalogiem (np. uruchomienie
w sandboxie narzędzia agenta), logowanie kończy się komunikatem „Nie mogę zapisać tokenów…”.
Wtedy uruchom aplikację w zwykłym terminalu (dwuklik `start.bat`) albo wskaż zapisywalną ścieżkę
w `.env`: `TOKEN_STORE_PATH=data/tokens.json` (wzorzec `tokens*.json` jest w `.gitignore`).
Baza (`DB_PATH`) i tak leży w projekcie, więc reszta aplikacji działa bez zmian.

Równoważne wywołania bez launchera:

```bash
python -m view_tracker_ai_1.ui            # http://127.0.0.1:8501
python -m view_tracker_ai_1.ui --server.port 8600
UI_PORT=8600 python -m view_tracker_ai_1.ui   # port z env (Linux/macOS)
$env:UI_PORT=8600; python -m view_tracker_ai_1.ui   # PowerShell
```

Panel boczny wybiera **bazę**: `Sandbox (API)` albo `Dane demo (syntetyczne)`.
Bazy produkcyjnej nie ma w aplikacji (usunięta, bo `data/prod.db` i tak był pusty —
API Allegro nie udostępnia historii liczników, a zapisy na produkcji są zablokowane
w konfiguracji). Wybór trafia do adresu widoku (parametr `db`), więc linki da się
przesłać; stare linki z `db=prod` otwierają sandbox. Adresy widoków: `/przeglad`,
`/oferta`, `/porownanie`, `/dane`, `/ustawienia`.

## 6. Pierwsze kroki

1. **Ustawienia → „Wygeneruj dane demo (90 dni)”**, potem wybierz w panelu bocznym
   „Dane demo (syntetyczne)” — masz pełny obraz bez konta Allegro.
2. Albo: uzupełnij `.env`, wejdź w **Dane → „Rozpocznij logowanie”** (device flow: kod i link do
   zatwierdzenia), potem **„Odśwież teraz”**, a następnie **Przegląd** i **Oferta**.
3. **Oferta**: szukaj po nazwie/ID, filtruj status, sortuj po ostatnim snapshocie albo przyroście;
   wybierz jedną ofertę do szczegółów. Pod wykresem jest karta podsumowania, niżej „Co nowego
   od ostatniej wizyty”, zdarzenia/adnotacje i alerty progowe. Metryka „oba” pokazuje wyświetlenia
   i obserwujących na **dwóch osiach Y**. Wielokrotny wybór ofert jest na stronie **Porównanie** —
   panel Oferta obsługuje jedną ofertę.
4. **Porównanie**: wybierz 2–5 ofert (indeks 100) i porównaj okresy.
5. **Dane**: stan kolektora, przebiegi, tryb ciągły (na bazie demo zablokowany).

## 7. Pojęcia

- **Poziom vs przyrost** — `visitsCount` to licznik (poziom), a nie liczba wyświetleń w danym
  dniu. Aplikacja pokazuje więc poziom i **dzienne przyrosty**; suma przyrostów pomija spadki.
- **Pokrycie** — udział godzin z danymi w wybranym oknie. Poniżej 30% (albo mniej niż 6 punktów)
  trend jest oznaczany jako niepewny.
- **Anomalia** — spadek licznika (`counter_decrease`). Przy oknie kroczącym to normalne zjawisko,
  nie błąd danych.
- **Dane syntetyczne** — generowane lokalnie (`source='synthetic'`), zawsze z plakietką
  „DANE SYNTETYCZNE”; nigdy nie mieszają się z danymi z API w jednej bazie.
- **Indeks 100** — porównanie ofert o różnych skalach: każda linia zaczyna się od 100
  w pierwszym punkcie wspólnego okna.

## 8. Tryb ciągły i ograniczenia

- **„Odśwież teraz”** robi jeden przebieg kolektora i zapisuje wpis w `collect_runs`.
- **Tryb ciągły** (domyślnie wyłączony) uruchamia wątek w procesie aplikacji i zbiera dane
  co interwał ≥ 300 s. Działa **tylko**, gdy aplikacja jest uruchomiona; uśpienie komputera
  oznacza lukę w danych. Po restarcie aplikacji tryb jest zawsze wyłączony (świadoma decyzja).
- Na bazie **PROD** zbieranie i edycja (adnotacje) są zablokowane — tylko odczyt.
- Na bazie **demo** zbieranie z API jest zablokowane, żeby dane syntetyczne nie mieszały się
  z danymi z API (FR-18). Przełącz bazę na Sandbox, żeby zbierać.
- Bez zbierania w tle historia jest tak gęsta, jak często klikasz „Odśwież”.

## 9. Błędy i limity API

| Sytuacja | Zachowanie |
|---|---|
| `401` | token odświeżany raz, potem komunikat „zaloguj się ponownie” |
| `403` | brak scope — komunikat przy zbieraniu/zdarzeniach |
| `422` | czytelna lista błędów, bez ponowień |
| `429` | respektowany `Retry-After`, inaczej backoff od ~60 s (limit blokuje Client ID na minutę) |
| `5xx`/timeout | 3 próby, potem błąd |

Pełne ustalenia i źródła: [`docs/api-notes.md`](docs/api-notes.md).

## 10. Testy i jakość

```bash
ruff check .
pytest -q
pytest -q --cov=src/view_tracker_ai_1 --cov-report=term-missing
```

Testy działają **offline** — sieć jest zablokowana w `tests/conftest.py` (poza loopbackiem
potrzebnym runtime'owi Streamlita), a HTTP mockuje `responses`. Sprawdzane są m.in.: analityka
(przedziały, anomalie, trend, pokrycie, porównanie i ocena prognoz), migracje do v4, historia AI,
walidacja JSON, streaming i ponowienia DeepSeek, parser zdarzeń, alerty oraz strony przez `AppTest`.

Wycofane w 2.0: moduł AI (`ai_comment.py`), CLI (`cli.py`), wykresy PNG i raport HTML
(`charts.py`, `report.py`), zależności `anthropic`/`matplotlib`/`jinja2` oraz tabela `ai_comments`.

## 11. Bezpieczeństwo

- Sekrety wyłącznie w `.env` poza repo; w repo jest tylko `.env.example` bez wartości.
  Na Streamlit Community Cloud odpowiednikiem jest panel *Settings → Secrets* (format TOML,
  wzór: `.streamlit/secrets.example.toml`, plik `.streamlit/secrets.toml` ignorowany przez git); environment i `.env` mają
  pierwszeństwo, sekrety z `st.secrets` uzupełniają braki — dotyczy to także `DEEPSEEK_API_KEY`.
- Klucz DeepSeek trafia do `DEEPSEEK_BASE_URL` (domyślnie `https://api.deepseek.com`); przekierowania
  są wyłączone. Tylko na żądanie wysyłane są agregaty, ID ofert, typy i daty zdarzeń oraz
  pytania i kontekst rozmowy. Nazwy i etykiety z bazy trafiają do API tylko po wyłączeniu
  anonimizacji; aplikacja nie wysyła notatek adnotacji, surowych odpowiedzi ani tokenów Allegro.
  Nie wpisuj danych wrażliwych w pytaniach ani etykietach używanych do analizy AI.
- Tokeny: `~/.config/view_tracker_ai_1/tokens.json`, katalog `700`, plik `600`, zapis atomowy.
- Aplikacja nie pokazuje tokenów, nie zapisuje ich w URL ani w stanie sesji; logi przechodzą
  przez filtr maskujący `Authorization`, JWT, `client_secret` i klucze API.
- Nie udostępniaj widoków z tokenami, identyfikatorami konta ani danymi kupujących
  (aplikacja i tak nie pokazuje tokenów).

## 12. Dziennik AI

Przebieg prac, korekty założeń i odstępstwa od SPEC: [`docs/ai-journal.md`](docs/ai-journal.md).
Specyfikacja 2.0: [`Project info/SPEC-2.0.md`](Project%20info/SPEC-2.0.md);
fakty o API: [`docs/api-notes.md`](docs/api-notes.md).

## 13. Ograniczenia

- **Semantyka `visitsCount`** — oficjalna dokumentacja nie potwierdza okna kroczącego ani
  unikalności; to hipoteza z forum. Dlatego zapisujemy poziomy, spadki traktujemy jako anomalie,
  a wnioski o „wyświetleniach w okresie” są przybliżeniem (`scripts/probe_counter.py`).
- **Sandbox bez ruchu** — liczniki mogą stać w miejscu; do prezentacji użyj danych demo.
- **Zdarzenia ofert** — kształt odpowiedzi `GET /sale/offer-events` i wymagany scope są
  niezweryfikowane (`docs/api-notes.md` §9); przy braku dostępu działają adnotacje ręczne.
- **Jedna instancja, jeden użytkownik** — brak logowania do aplikacji i wielodostępu.
