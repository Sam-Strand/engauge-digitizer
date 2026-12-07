# autodigitize — автоматизация Engauge через JSON API + LLM

Набор утилит, превращающий Engauge Digitizer в управляемый извне движок дигитизации.
Цель — убрать рутину (открытие графиков, задание осей, прокликивание «зелёных зон»),
оставляя человеку только правку того, что получилось неточно.

## Что на выходе

Для каждого изображения создаются **две папки** с результатами:

```
<out>/dig/<name>.dig     ← документ Engauge (открывается и правится вручную)
<out>/xlsx/<name>.xlsx   ← числовые данные
```

`.dig` — это полноценный документ Engauge (изображение + оси + кривые + точки).
Его можно открыть в программе, поправить руками и переэкспортировать.
CSV/TSV поддерживаются API, но главные артефакты — `.dig` и `.xlsx`.

## Как это работает

```
image ─► [detect.py / ollama] ─► request.json ─► Engauge (-api) ─► .dig + .xlsx
                                                        │
                                     ┌──────────────────┘
                                     ▼
                           render overlay ─► ollama verify ─► правки (strip / add points)
                                     │                              │
                                     └──────── повторная дигитизация ┘
```

В Engauge добавлен headless-режим:

```bash
QT_QPA_PLATFORM=offscreen ./bin/Engauge -api request.json -apiout response.json
```

Он импортирует изображение, ставит оси, создаёт кривые, запускает **автоопределение
точек** (Segment Fill) по цветовому фильтру, сохраняет `.dig` и экспортирует `.xlsx`.

## Схема запроса

```jsonc
{
  "image": "/abs/graph.png",
  "axesRequired": 3,
  "frame": [left, top, right, bottom],       // рамка графика (пиксели) — для обрезки по осям
  "removeNearEdges": 6,                       // убрать точки ближе N px к рамке (глобально)
  "axes": [
    {"screen": [100, 550], "graph": [0, 0]},
    {"screen": [700, 550], "graph": [10, 0]},
    {"screen": [100, 100], "graph": [0, 9]}
  ],
  "curves": [
    {
      "name": "curve1",
      "kind": "line",                         // "line" (авто) или "none"
      "color": [200, 0, 0],                   // автоподбор фильтра по цвету
      "filter": {"mode": "intensity|hue|foreground|saturation|value",
                 "low": 0.0, "high": 0.35},    // ИЛИ явно, нормировано 0..1
      "pointSeparation": 25,
      "removeNearEdges": 8,                    // переопределить глобальное значение
      "addPointsScreen": [[x, y], ...],        // ручные точки (мост/продление линии)
      "includePoints": true                    // вернуть финальные экранные точки
    }
  ],
  "export": "/abs/out.xlsx",
  "saveDig": "/abs/out.dig"
}
```

`screen` — пиксели изображения, `graph` — значения в единицах графика.
`filter.low/high` нормированы в 0..1 (для hue 0..1 = 0..360°).

Ответ: `ok`, размеры изображения, число точек по каждой кривой, применённый фильтр,
`pointsScreen` (если `includePoints`), пути `exported` и `dig`, `warnings`/`errors`.

## Борьба с «ушёл по оси» (одноцветные графики)

Монохромные графики — главная проблема: Segment Fill цепляет рамку/оси и идёт по ним.

1. **`removeNearEdges`** (по умолчанию 6 px) — точки ближе N пикселей к рамке
   отбрасываются ещё до добавления в документ. Это убирает оси, оставляя кривую.
2. **`--verify`** — после дигитизации точки рисуются поверх картинки (зелёные кружки),
   vision-модель проверяет: «идут ли точки по оси?». Если да — пайплайн увеличивает
   `removeNearEdges` и повторяет; если модель указывает недостающие точки — они
   добавляются через `addPointsScreen` («ручной» режим).

## Режим `--guided` — для сеток и семейств линий

На графиках с плотной сеткой и множеством одноцветных близких линий (как на типовых
номограммах: 11 линий с подписями 1.0…0.0, сходящихся в одну точку) автоопределение
по цвету принципиально не работает — оно цепляет сетку, текст и оси. Здесь нужен ИИ.

`--guided` использует «структуру», которую даёт LLM (или вы вручную):

```jsonc
{
  "frame_frac":   [l, t, r, b],      // рамка графика в долях ширины/высоты (0..1)
  "x_range":      [x_min, x_max],
  "y_range":      [y_min, y_max],
  "converge_frac": [x, y],           // общая точка схода (необязательно)
  "lines": [
    {"label": "1.0", "start_frac": [x, y]},          // линия от старта к sходу
    {"label": "0.9", "points_frac": [[x,y],[x,y]]}   // или свой полигон
  ]
}
```

Пайплайн:
1. переводит доли в пиксели;
2. **снапит** каждую точку к самому тёмному пикселю в окне ±`--snap-window`
   (попадает точно на «чернила» линии, а не на сетку);
3. денсифицирует линию с шагом `--point-separation`;
4. отдаёт точки в Engauge в ручном режиме (`kind:"none"` + `addPointsScreen`) —
   никакого Segment Fill, сетка не мешает;
5. пишет `.dig` и `.xlsx` с корректными осями.

```bash
# LLM строит структуру сам, затем снап+Engauge дают точность
python3 pipeline.py --engauge ./bin/Engauge --input graphs/ \
    --guided --ollama qwen2.5vl:7b --out results/

# Структуру можно задать и файлом (удобно править после LLM)
python3 pipeline.py --engauge ./bin/Engauge --input g1.png \
    --guided --structure g1.json --out results/
```

Пример структуры для `g1.png` лежит в `example_structure.json`.

> Для проблемных картинок можно вручную задать рамку в обычном (не guided) режиме:
> `--frame left,top,right,bottom` — пиксели рамки графика.

## Установка

```bash
pip install pillow        # единственная зависимость (requirements.txt)
```

Бинарник Engauge — из репозитория (`./build-local.sh build` → `bin/Engauge`) или
установленный пакет (`engauge` в `PATH`).

## Быстрый старт

```bash
# Папка графиков → results/dig/*.dig и results/xlsx/*.xlsx
python3 tools/autodigitize/pipeline.py \
    --engauge ./bin/Engauge --input graphs/ --axes "0,10,0,9" --out results/

# Один файл
python3 tools/autodigitize/pipeline.py \
    --engauge ./bin/Engauge --input graph.png --axes "0,10,0,9" --out results/

# Локальная vision-модель: диапазоны осей + проверка/правка результата
ollama serve &
python3 tools/autodigitize/pipeline.py \
    --engauge ./bin/Engauge --input graphs/ --ollama qwen2.5vl:7b --verify --out results/
```

## Прямой вызов API из Python

```python
from engauge_api import run_api

resp = run_api("./bin/Engauge", {
    "image": "/abs/graph.png",
    "frame": [100, 100, 700, 550],
    "removeNearEdges": 6,
    "axes": [
        {"screen": [100, 550], "graph": [0, 0]},
        {"screen": [700, 550], "graph": [10, 0]},
        {"screen": [100, 100], "graph": [0, 9]},
    ],
    "curves": [{"name": "c1", "color": [200, 0, 0], "includePoints": True}],
    "export": "/abs/out.xlsx",
    "saveDig": "/abs/out.dig",
})
print(resp["curves"])
```

## Ограничения

- Эвристика `detect.py` рассчитана на чистые линейные графики с видимой рамкой.
  Сложные/шумные изображения — через `--ollama` или ручной `--axes`.
- Качество автоопределения зависит от цветового фильтра; при 0 точек расширяйте
  `filter.high` и повторяйте (или полагайтесь на `--verify`).
- Модель может указать точки для добавления, но точную расстановку делает Engauge.
- `-api` создаёт невидимое окно (`QT_QPA_PLATFORM=offscreen`), GUI не требуется.
