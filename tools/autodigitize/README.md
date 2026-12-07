# autodigitize — автоматизация Engauge через JSON API + LLM

Набор утилит, который превращает Engauge Digitizer в управляемый извне движок
дигитизации. Цель — убрать ручную рутину (открытие графика, задание осей,
прокликивание «зелёных зон» автоопределения линий), оставив человеку только
правку того, что получилось неточно.

```
image ──► [detect.py / LLM] ──► request.json ──► Engauge (-api) ──► response.json + out.csv/xlsx
```

## Как это работает

В Engauge добавлен headless-режим `-api`:

```bash
QT_QPA_PLATFORM=offscreen ./bin/Engauge -api request.json -apiout response.json
```

Он импортирует изображение, ставит оси, создаёт кривые, запускает **автоопределение
точек** (аналог Segment Fill) по цветовому фильтру и экспортирует результат. Ответ —
JSON со статусом и числом точек по каждой кривой.

### Схема запроса

```jsonc
{
  "image": "/abs/path/graph.png",
  "axesRequired": 3,                       // 3 (по умолчанию), 4 или 2
  "axes": [                                 // для линейных декартовых — 3 точки
    {"screen": [100, 550], "graph": [0, 0]},
    {"screen": [700, 550], "graph": [10, 0]},
    {"screen": [100, 100], "graph": [0, 9]}
  ],
  "curves": [
    {
      "name": "curve1",
      "kind": "line",                      // "line" (авто) или "none" (только координаты)
      "color": [200, 0, 0],                // автоподбор фильтра по цвету
      // ЛИБО явно:
      "filter": {"mode": "intensity|hue|foreground|saturation|value",
                 "low": 0.0, "high": 0.35}, // нормализованные значения 0..1
      "pointSeparation": 25                // шаг точек в пикселях
    }
  ],
  "export": "/abs/path/out.csv"            // .csv | .tsv | .xlsx
}
```

`screen` — пиксели изображения, `graph` — значения в единицах графика.
`filter.low/high` нормированы в 0..1 (для hue 0..1 соответствует 0..360°).

### Схема ответа

```jsonc
{
  "ok": true,
  "imageWidth": 800, "imageHeight": 600,
  "axes": [ ... ],
  "curves": [ {"name": "curve1", "mode": "hue", "low": 0.0, "high": 0.12, "points": 32} ],
  "exported": "/abs/path/out.csv",
  "warnings": [ ... ], "errors": [ ... ]
}
```

## Установка

```bash
pip install pillow        # единственная зависимость (см. requirements.txt)
```

Engauge-бинарник — из этого репозитория (`./build-local.sh build` → `bin/Engauge`)
или установленный пакет (`engauge` в `PATH`).

## Быстрый старт

```bash
# 1) Явные диапазоны осей (x_min,x_max,y_min,y_max), автоопределение цветов
python3 tools/autodigitize/pipeline.py \
    --engauge ./bin/Engauge --input graphs/ \
    --axes "0,10,0,9" --format xlsx --out results/

# 2) Один файл, CSV
python3 tools/autodigitize/pipeline.py \
    --engauge ./bin/Engauge --input graph.png --axes "0,10,0,9"

# 3) С локальной vision-моделью ollama (диапазоны и цвета из картинки)
ollama serve &
python3 tools/autodigitize/pipeline.py \
    --engauge ./bin/Engauge --input graphs/ --ollama qwen2.5vl:7b
```

## Прямой вызов API из Python

```python
from engauge_api import run_api

resp = run_api("./bin/Engauge", {
    "image": "/abs/graph.png",
    "axes": [
        {"screen": [100, 550], "graph": [0, 0]},
        {"screen": [700, 550], "graph": [10, 0]},
        {"screen": [100, 100], "graph": [0, 9]},
    ],
    "curves": [{"name": "c1", "color": [200, 0, 0], "pointSeparation": 25}],
    "export": "/abs/out.xlsx",
})
print(resp["curves"])
```

## Как устроен цикл «LLM → команды → проверка»

Пайплайн рассчитан на итеративную схему, где LLM помогает, но точную работу делает
сам Engauge:

1. `detect.py` (или vision-модель) определяет рамку графика, диапазоны осей и цвета линий.
2. Пайплайн формирует запрос и запускает Engauge — тот **точно** расставляет точки по фильтру.
3. По полю `points` в ответе видно, что кривая «поймана». Если 0 точек — расширьте
   `filter` (например, `high` побольше) и повторите: LLM подсказывает, Engauge исполняет.
4. Человек открывает `.csv/.xlsx` и правит только огрехи, а не всё с нуля.

## Ограничения

- Эвристика `detect.py` рассчитана на чистые линейные графики с видимой рамкой.
  Сложные/шумные изображения лучше отдавать vision-модели или задавать `--axes` вручную.
- Автоопределение — это тот же алгоритм Segment Fill из Engauge; качество зависит
  от цветового фильтра. Итерируйте по `low/high`, как при ручной работе.
- Режим `-api` создаёт невидимое окно (`QT_QPA_PLATFORM=offscreen`), GUI не нужен.
