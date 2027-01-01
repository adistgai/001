---
name: model-discipline
description: Dyscyplina modelowania meczów DAWID — walk-forward bez wycieku danych, devig kursów, EV i CLV, kalibracja oraz uczciwe raportowanie wyników. Użyj zawsze przy pracy nad modelem Poisson/Dixon-Coles, silnikiem kursów, backtestem, doborem parametrów i raportami skuteczności.
---

# Model Discipline — zasady DAWID

Cel: wynik, który da się powtórzyć na danych **przyszłych**, a nie dopasować
do przeszłości. Każde odstępstwo od zasad poniżej wymaga jawnego oznaczenia
w raporcie jako ograniczenie/blokada, nigdy cichego „wyjątku”.

## 1. Walk-forward (zakaz przecieku)

- Trening wyłącznie na meczach **przed** datą predykcji. Zero używania
  wyników, kursów zamknięcia ani statystyk z przyszłości — także pośrednio
  (normalizacja, imputacja, słowniki drużyn budowane na całym sezonie).
- Standard: okno rosnące (expanding window) albo przesuwane (rolling)
  z jawnym `train_window` w raporcie. Predykcje liczymy mecz po meczu
  w kolejności chronologicznej.
- Parametry modelu dobieraj na okresie **deweloperskim** (dev), raport
  końcowy licz na okresie **holdout**, którego nie używałeś do strojenia.
  Jeśli holdout został „spalony” strojeniem — nazwij to wprost.
- Każdy mecz w backteście: `prediction_at` < `kickoff`. Gdy dane kursowe
  pochodzą z zamknięcia, użyj ich wyłącznie do CLV — nie do decyzji EV
  z przeszłości (kurs zamknięcia nie był dostępny przed meczem).

## 2. Devig (kursy → prawdopodobieństwa)

- Surowe odwrotności kursów sumują się zwykle do > 1 (marża bukmachera).
  Zawsze raportuj zarówno kursy surowe, jak i prawdopodobieństwa po devig.
- Metoda bazowa: proporcjonalna (normalizacja do sumy 1). Metody
  alternatywne (Shin, addytywna) porównuj jawnie, nie mieszaj w jednym
  raporcie bez oznaczenia.
- EV licz na prawdopodobieństwie **po devig** względem kursu oferowanego:
  `EV = p_devig * kurs - 1`. EV na prawdopodobieństwach surowych zawyża
  przewagę o marżę rynku — to błąd raportowania, nie „optymizm modelu”.

## 3. CLV (Closing Line Value)

- CLV = przewaga Twojego kursu wejścia nad kursem zamknięcia **po devig**
  obu stron: `CLV = p_devig_zamknięcia * twój_kurs - 1` (raportuj też
  prostą różnicę kursów, jeśli jej używasz — z nazwą metody).
- CLV raportuj osobno dla każdego segmentu (liga, zakres kursów,
  typ rynku) i zawsze z liczbą prób. Dodatni CLV przy ujemnym ROI zwykle
  oznacza problem ze stakingiem lub selekcją czasu wejścia — nie ukrywaj.
- Brak kursów zamknięcia w danych = brak CLV. Nie zastępuj go kursem
  innym niż zamknięcie bez jawnej zmiany nazwy metryki.

## 4. Raportowanie (uczciwość liczb)

Każdy raport/backtest zawiera obowiązkowo:

- zakres dat (od–do), ligi, rynki, liczbę meczów i liczbę zakładów (`n`),
- źródło danych i wersję modelu/parametów (git commit lub `models/...`),
- ROI i yield przy stawce płaskiej (flat 1u) — staking procentowy tylko
  jako dodatek, nigdy zamiast flat,
- trafienia, średni kurs, metryki probabilistyczne: log loss (bazowo),
  opcjonalnie Brier i kalibrację (tabele decylowe predicted vs. actual),
- CLV (jeśli dostępne zamknięcia) i rozbicie na okresy (np. sezonami),
  żeby jedna dobra faza nie maskowała słabych pozostałych,
- przedziały niepewności przy małym `n`: przy `n < 200` wynik punktowy
  ROI jest głównie szumem — raportuj to słownie i liczbowo.

Zakazane: cherry-picking okresów/lig po zobaczeniu wyników, usuwanie
przegranych „outlierów” bez reguły ogłoszonej przed backtestem,
raportowanie ROI bez `n`, porównywanie modelu do rynku bez devig,
zmiana definicji metryki w trakcie analizy bez oznaczenia zmiany.

## 5. Poisson / Dixon-Coles — uwagi praktyczne

- Estymuj siłę ataku/obrony osobno dla meczów domowych i wyjazdowych;
  przewaga domu modeluj jawnie (parametr osobny, nie ukryty w resztach).
- Wagi czasowe (decay) i korekta Dixona-Colesa na niskie wyniki
  (0:0, 1:0, 0:1, 1:1) kalibruj na dev, zamrażaj przed holdoutem.
- Bramki predykcyjne ⇒ macierz wyników ⇒ prawdopodobieństwa rynków
  (1X2, OU, BTTS). Raportuj kalibrację per rynek, nie tylko 1X2.
- Stabilność: zmiana parametrów o ±10% nie powinna odwracać wniosków
  raportu. Jeśli odwraca — raport mówiwprost, że wniosek jest kruchy.
