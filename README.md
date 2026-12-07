> ## ⚠️ ЭКСПЕРИМЕНТ — НЕ РАБОТАЕТ / EXPERIMENT — DOES NOT WORK
>
> Ветка `experiment/ai-does-not-work`. Автоматическая дигитизация (JSON API `-api`,
> LLM-guided, магнитный трейсер) на реальных номограммах с сеткой работает **нестабильно
> и не готова к использованию**. Эти изменения **не входят в `master`**. Подробности и
> причины — в [AI_DOES_NOT_WORK.md](AI_DOES_NOT_WORK.md).

# Engauge Digitizer

> Converts an image of a graph or map into numbers — digitized data points that can be exported.

Engauge Digitizer was originally written and maintained by **Mark Mitchell**. After the official repository
was deleted in 2022, the code was restored by **Andreas K. Hüttel** in
[akhuettel/engauge-digitizer](https://github.com/akhuettel/engauge-digitizer) with the goal of keeping it
building and running on modern systems.

This fork builds on that restored codebase. It does **not** change the digitization engine; it focuses on
packaging, automation and the export/workflow experience.

## Differences from upstream

### CI/CD and releases

- **Multi-platform GitHub Actions** (`.github/workflows/build.yml`):
  - **Linux** — native build in a Debian 13 container, producing both `.deb` and `.rpm` packages.
  - **Windows** — MSYS2 / MINGW64 build, producing a portable directory (zipped for releases).
  - **macOS** — Qt 6.8 build, producing a `.dmg`.
- **Tag-triggered releases**: pushing a `v*` tag builds all platforms and automatically publishes a
  GitHub Release with all artifacts attached.
- **PR-only test workflow** (`.github/workflows/ci-test.yml`), avoiding duplicate runs on `master`.
- Linux packages are built **natively on Debian 13** so runtime dependencies get the correct Debian
  package names (the `t64` naming on Ubuntu produced non-portable dependencies).

### Packaging and local builds

- `build-local.sh` — fast local build without GitHub Actions:
  - `./build-local.sh` — full build + help collection + package
  - `./build-local.sh build` — compile + translations only (quick iteration)
  - `./build-local.sh package [VER]` — packages only
  - Dev package version = latest `v*` tag + timestamp, so `apt` always reinstalls.
- `packaging/build-packages.sh` — creates `.deb` (via `dpkg-deb` + `dpkg-shlibdeps`) and `.rpm`
  (via `rpmbuild`), including translations and a desktop file.
- Translations are bundled to the correct per-OS locations and also searched in
  `/usr/share/engauge-digitizer/translations`.
- Help collection fixed to use `qhelpgenerator` on `engauge.qhcp`.

### Export

- **XLSX export** (new, dependency-free): `src/util/ZipWriter.{h,cpp}` (minimal ZIP writer with
  CRC32) + `src/Export/ExportXlsx.{h,cpp}` generate real `.xlsx` files with numeric cells — no external
  libraries required.
- CSV/TSV numeric output fixed for locales that use a comma decimal separator (e.g. `ru_RU`): values are
  normalized to a dot before numeric conversion.
- The last selected export file filter (CSV/TSV/XLSX) is remembered between sessions.
- Export preview readability improvements (horizontal scrolling, comma normalization), and excluded
  curves are now saved in the defaults dialog.

### Checklist Guide Wizard

- Added a **"Show this guide on every import"** checkbox on the wizard's intro page.
- The auto-show flag is stored independently of the menu item.
- **Help → Checklist Guide Wizard** now opens the wizard manually at any time.
- Fixed a crash when opening the wizard without a document loaded.

### Automation API (headless / LLM pipelines)

- New headless `-api` mode: `engauge -api request.json -apiout response.json` imports an
  image, sets axis points, creates curve(s), runs automatic point detection (Segment Fill)
  with a color filter, saves the `.dig` document and exports to XLSX/CSV/TSV — all without
  a visible window (`QT_QPA_PLATFORM=offscreen`).
- Point-correction controls for monochrome charts: `frame` + `removeNearEdges` drop points
  that follow the plot frame/axis, and `addPointsScreen` injects manual points to bridge or
  extend a line.
- **Structure-guided mode** for dense-grid / many-monochrome-line charts (nomograms): an LLM
  (or a small JSON) supplies the plot frame, axis ranges and one start point per line plus a
  shared convergence point; the pipeline then **magnetically traces each line along the ink**
  and **rejects lines whose traced path is not on ink** — so hallucinated/grid-following
  points do not survive.
- The request/response are plain JSON (see `tools/autodigitize/README.md`), so a Python
  script or an LLM can drive the whole digitization loop and iterate on filters.
- `tools/autodigitize/` ships a reference pipeline: heuristic plot-frame/color detection,
  optional ollama vision-model integration with a verify-and-fix loop, structure-guided mode,
  batch processing, and per-curve point reports. Primary outputs are `<out>/dig/*.dig` and
  `<out>/xlsx/*.xlsx`.

### Localization

- Updated Russian translation (`translations/engauge_ru.ts`), including the new export and wizard labels.

### Build fixes (macOS / general)

- Use Qt 6.8 on macOS and strip the removed `AGL` framework from the link line (Qt ≤ 6.9.0 still emits it).
- Explicitly include `QActionGroup` header.
- Fixed an implicit-function-declaration warning treated as error.

## Building locally

One-time dependency setup (Debian):

```bash
sudo apt install -y build-essential git qt6-base-dev qt6-tools-dev \
    libfftw3-dev qt6-documentation-tools qt6-l10n-tools dpkg-dev
```

Then:

```bash
./build-local.sh            # full build + .deb/.rpm packages
./build-local.sh build      # compile only (fast)
```

Packages land in `build/`.

## Downloads

Prebuilt packages are attached to the [GitHub Releases](https://github.com/Sam-Strand/engauge-digitizer/releases)
(tagged `v*`): Linux `.deb`/`.rpm`, Windows portable, macOS `.dmg`.

## License

GNU General Public License version 2 (GPLv2) or, at your option, any later version. See `LICENSE`.
