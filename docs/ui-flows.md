# Ekrany i przepływy UI (2.0)

Stan i przejścia aplikacji Streamlit (SPEC-2.0 §8). Wszystkie strony czytają stan z URL,
więc każdy widok da się zalinkować.

## Parametry URL

| Parametr | Wartości | Znaczenie |
|---|---|---|
| `db` | `sandbox` \| `demo` | wybrana baza (`demo` = dane syntetyczne, zbieranie zablokowane; `prod` usunięty 2026-11-25 — stare linki spadają do `sandbox`) |
| `offer` | ID ofert rozdzielone przecinkami | wybór na stronie Oferty; 2–5 ofert na Porównaniu |
| `range` | `24h` \| `7d` \| `30d` \| `90d` \| `all` \| `custom` | zakres czasu |
| `from` / `to` | `YYYY-MM-DD` | granice dla `range=custom` |
| `metric` | `visits` \| `watchers` \| `both` | metryka („oba” = dwie osie Y; na Przeglądzie tylko pierwsze dwie) |
| `q` | tekst | szukanie oferty po nazwie/ID |
| `status` | status albo `all` | filtr statusu listy ofert |
| `sort` | `recent` \| `gain` \| `name` | sortowanie listy ofert |
| `detail` | ID oferty | oferta otwarta w szczegółach |

Przykład: `/?db=demo&offer=1001&range=30d&metric=visits`.

## Strony

### Przegląd (`/przeglad`)

- Przełączniki: zakres, metryka (bez „oba”).
- 8 kafli: poziom metryki, przyrost w oknie z deltą vs poprzedni okres, mediana przyrostu,
  oferty z danymi, oferty ze spadkiem, spadki licznika, poprzedni okres, oferty w bazie.
- Banner alertów progowych (do 3 + „więcej”).
- Ranking ofert z linkiem „pokaż” do strony Oferty z tym samym zakresem.

**Stany:** brak ofert → komunikat z instrukcją; brak przyrostów → komunikat w miejscu rankingu;
błąd bazy → banner, reszta strony nie wywraca się.

### Oferta (`/oferta`)

- Lista ofert: wyszukiwanie po nazwie/ID, filtr statusu, sortowanie (ostatni snapshot / przyrost /
  nazwa), rozwijana tabela z przyrostem. Wybór oferty do szczegółów (`detail`); wielokrotny wybór
  do porównania jest **tylko na stronie Porównanie**.
- Wybór zakresu (presety + własny z datami) i metryki (wyświetlenia / obserwujący / **oba —
  dwie osie Y** na jednym wykresie).
- Wykres Plotly: poziom + dzienne przyrosty, markery anomalii, pionowe znaczniki zdarzeń
  i adnotacji, podtytuł z pokryciem i liczbą punktów. Dla aktywnej oferty z aktualnymi danymi
  przełącznik pokazuje prognozę poziomu wyświetleń na osi głównej: linia przerywana i orientacyjny
  przedział za 7 dni oraz wybraną metodę: ostatni odczyt, trend liniowy lub sezonowość tygodniowa.
  Nie wymaga DeepSeek; nie pokazuje się na wykresie obserwujących ani dla zakończonego okna.
  **Zapisz prognozę do weryfikacji** zapisuje ją bez wywoływania AI.
- Panel **Analiza tej oferty (AI)** → **Wyjaśnij tę ofertę (AI)**. Używa wybranej oferty i zakresu,
  ma własną historię i nie wysyła pozostałych ofert. Z zapisanego raportu można przejść do rozmowy.
- **Skuteczność zapisanych prognoz** pokazuje dla tej oferty pomiary po terminie, prognozy w toku
  oraz błędy MAE i MAPE, kiedy dostępne są dane do oceny.
- Karta podsumowania (start/end, min, max, średnia, przyrost, trend, nachylenie, pokrycie,
  punkty), informacja o źródle danych, plakietka „DANE SYNTETYCZNE” przy danych demo.
- „Co nowego od ostatniej wizyty”.
- „Zdarzenia i adnotacje”: pobieranie zdarzeń z API, adnotacje ręczne (dodawanie/usuwanie).
- „Alerty progowe”: trafienia i reguły (dodawanie/usuwanie).

**Stany:** brak ofert; brak ofert po filtrach; brak punktów w przedziale; mało danych
(< 6 punktów lub pokrycie < 30%); dane syntetyczne (plakietka + ostrzeżenie); PROD i demo
(formularze zbierania zablokowane); API bez scope (komunikat, adnotacje działają).

### Porównanie (`/porownanie`)

- Multiselect 2–5 ofert, zakres, metryka (przy „oba” dwa taby).
- Wykres indeksu 100 + tabela (start/koniec okna, przyrost, spadki, punkty).
- Lista ofert pominiętych (brak danych albo poziom startowy 0).
- Zakładka „Porównanie okresów”: bieżący vs poprzedni dla całego katalogu albo jednej oferty.

**Stany:** mniej niż 2 oferty → komunikat; brak danych z poprzedniego okresu → brak delty;
`range=custom` → porównanie okresów niedostępne (komunikat).

### Podsumowanie AI (`/ai`)

- Preset lub zakres własny z datami; analizowane są obie metryki (wyświetlenia i obserwujący).
- **Model DeepSeek** pozwala przełączyć `deepseek-chat` / `deepseek-reasoner` (oraz model z konfiguracji).
  Domyślnie **Nie wysyłaj nazw ofert** omija nazwy, etykiety adnotacji i nieznane typy zdarzeń.
- „Wygeneruj podsumowanie AI” wysyła dane maks. 12 ofert i pokazuje postęp strumienia. Przy próbce
  UI pokazuje jej rozmiar. Przerwanej odpowiedzi nie zapisuje.
- Walidowany raport JSON jest prezentowany jako tabela z kategorią, pewnością, uzasadnieniem,
  prognozą poziomu licznika i linkiem do konkretnej oferty. Filtr po ocenie, w tym
  „Do rozważenia usunięcia”; rekomendacja nigdy nie zapisuje zmian w Allegro.
- Selektor ostatnich 20 raportów SQLite z tego zakresu. „Wygeneruj ponownie” dodaje wpis bez
  nadpisywania poprzedniego, a panel porównania pokazuje zmiany ocen i przyrostów we wspólnej próbce.
- **Dopytaj o raport** przesyła krótkie pytanie o wybrany zapis i pokazuje napływający tekst.
  Rozmowę można wyczyścić; ograniczona historia jest tylko w sesji. Raport bez nazw pozostaje
  chroniony także w pytaniach uzupełniających.
- Liczba tokenów i szacunek kosztu przy stawkach odpowiednich dla modelu z konfiguracji.
  Plakietka demo oznacza dane syntetyczne. W panelu **Skuteczność zapisanych prognoz** można
  sprawdzić ocenę dla danej bazy i źródła, bez wywoływania DeepSeek.
- Bez klucza przyciski AI są wyłączone, ale historię i ocenę prognoz można czytać. Błędne
  odpowiedzi API nie są zapisywane i nie usuwają wcześniejszych raportów.

### Dane (`/dane`)

- Logowanie Allegro (device flow): kod, link, **automatyczne sprawdzanie zatwierdzenia co 5 s**
  (fragment Streamlita) + anulowanie.
- Kafle: ostatni snapshot, liczba snapshotów, oferty z danymi.
- „Odśwież teraz” (jeden przebieg; komunikat o sukcesie albo `AuthError`/`ApiError`).
- Tryb ciągły: interwał (min. 300 s, zapamiętywany), przełącznik, panel stanu
  (przebiegi, zapisane snapshoty, ostatni start, następny, ostatni błąd).
- Tabela ostatnich przebiegów (`collect_runs`).

**Stany:** **demo → zbieranie zablokowane**
(komunikat o niemieszaniu źródeł, plakietka syntetycznych); brak tokena → przycisk logowania;
tryb ciągły wyłączony po restarcie procesu.

### Ustawienia (`/ustawienia`)

- Wybrana baza i jej ścieżka, środowisko API, adresy API/auth.
- Ścieżka tokenów (bez zawartości), poziom logów, wersja aplikacji i schematu.
- Generator danych demo (90 dni) z komunikatem o zapisie.

## Zasady zachowania

- Każda zmiana przełącznika trafia do URL i powoduje rerun; stan jest odtwarzalny z linku.
- Długie operacje (pobranie zdarzeń, odświeżenie, generowanie demo) pokazują wynik komunikatem,
  a błędy domainowe (`AppError`) nie wywalają strony.
- UI nie pokazuje tokenów, nie zapisuje ich w URL ani w `session_state`.
- Cache danych opiera się na `data_version = (max(captured_at), count)` — po zbieraniu widok
  pokazuje świeże dane.
