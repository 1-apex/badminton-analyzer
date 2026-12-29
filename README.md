# Badminton movement analyzer

A local tool for your own singles matches, filmed on one fixed phone. You open a video, mark the
court, click yourself and watch the tracking happen. Everything runs on this computer.

**Accuracy on real footage has not been measured yet.** Every number the app shows is provisional.

## Install and build

Needs [uv](https://docs.astral.sh/uv/) and Node.js 22. In PowerShell, from the project folder:

```powershell
uv sync
Set-Location web
npm install
npm run build
Set-Location ..
```

## Run

```powershell
uv run badminton
```

This serves the app at http://127.0.0.1:8765 and opens your browser. Options: `--port 9000`,
`--no-browser`. Press Ctrl+C to quit. The first run downloads the pose models (to a cache in your
user folder), so it needs an internet connection once. Video is never sent anywhere.

To make the demo video (a drawn court with known positions), run this once:

```powershell
uv run python -m extract.demo
```

It downloads two photos, once, to stand in as players:

- [Clown-Cutout.png](https://commons.wikimedia.org/wiki/File:Clown-Cutout.png), Wikimedia Commons,
  CC0 1.0
- "businesswoman walking isolated",
  [Flickr photo 17123936239](https://live.staticflickr.com/8765/17123936239_c76d7ede68_b.jpg)
  (found through Openverse), Public Domain Mark

Accuracy on the demo says nothing about accuracy on real footage.

## Use

1. **Video.** "Open a video" shows a file window and opens your file where it is, without copying.
   You can also paste its path, or drop a file on the page, which copies it into `data\raw`.
2. **Court.** Click the court intersection the diagram asks for. Use at least 4, ideally 6 or more.
   Check the drawn lines sit on the painted lines, then press "Lines match the court".
3. **You.** Click yourself on a frame near the start of the part to process (2 minutes by default).
4. **Live.** Watch tracking. You can pause, resume, stop and continue later. When the app asks
   for a click, or if it follows the wrong person, click yourself again. After correcting it, you
   can say from when it was wrong, and that stretch becomes a gap. Continuing a stopped run needs
   the same, unchanged video file.
   - **Pause if we seem to change ends** (on the You screen, on by default): the run waits until
     you click yourself, which keeps your track complete. Turn it off to leave a run unattended
     without stops; stretches where the app is unsure are then left as gaps.
   - **Similar clothing:** the app tells you and your opponent apart by clothing and court side. If
     you are dressed too alike it says so, and a change of ends may go unnoticed. Treat such a
     result as possibly your opponent's.
   - **People walking onto your court** can cause gaps, or be recorded as you (see the limits
     below). Watch for them.
5. **Result.** Your path, heatmap, distance, share of frames tracked and a timeline of the gaps.
   If you notice here that the app followed someone else, press "This was not me" (or click that
   stretch on the timeline) and choose from when to when. Only that stretch becomes a gap.

Closing the browser does not stop processing. Open the address again to return to it.

## Where your data lives

Everything is under `data\` in the project folder, which git ignores:

| Folder | Contents |
|---|---|
| `data\raw` | Videos you dropped into the app or copied there |
| `data\demo` | The generated demo video |
| `data\app` | Opened file paths, court calibrations, run records and your identity clicks |
| `data\runs` | Tracking output, one folder per run |

To delete every result and keep the videos (close the app first):

```powershell
Remove-Item -Recurse -Force data\app, data\runs
```

To delete a video, delete its file. Videos opened by path stay where you keep them.

## Limits

- **Another person on your court dressed like you can be recorded as you**, with no warning. A
  shirt of the same colour is enough.
- **Players who are partly hidden cause gaps.**
- **Wear a colour different from your opponent and from people nearby.** This matters more than
  any setting in the app.
- **Accuracy on real footage has not been measured.**

## What is not measured yet

- **Position accuracy on real footage has not been measured yet.** Distance, speed and the movement
  map are provisional. Position error is expected to be larger at the far end.
- Distance probably reads low: time when you were not tracked is not counted, and quick turns are
  smoothed.
- There are no rally tags, verdicts, findings or advice yet.

## Development

```powershell
uv run pytest
uv run ruff check .
Set-Location web
npm run lint
npm test
npm run dev   # page with hot reload on port 5173; needs the server running on 8765
```

## Licence

No licence has been chosen yet.
