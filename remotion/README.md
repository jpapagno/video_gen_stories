# Cozy Burrow in Remotion Studio

Open **CozyBurrowOpening** in Studio. Use the **Props** tab to change shot lengths, music and voice cues, volume, chapter title, page text, and story artwork. The timeline updates as you edit. Use the save icon to keep your changes as the default, or click **Render** to export a copy using the current settings.

The opening has seven separately timed shots. Resizing a shot changes the speed of that shot, including its character movements. The chair climb and individual paw and cub poses are baked into the shot plates. Use the Python animation sources to revise those movements, then stage the updated plates. Changing page text, art, music, or voice timing in Studio reuses the current plates.

## Elder fox chair test

[CozyBurrowChairTest](http://localhost:3013/CozyBurrowChairTest) is a separate five-second composition that uses the same elder fox art throughout. The head, vest and torso, tail, and four legs are layered. Keyframed paw targets bring the fox across the floor in front of the chair and into the cushion opening between the arms. In **Props**, adjust the walk, climb, settle and hold durations, or enable **showPawTargets** to see the contact points.

Stage the painted rig layers from the repository root before opening this test in a fresh checkout.

```powershell
.venv\Scripts\python remotion/prepare_chair.py
```

For a chair revision, run `pnpm run typecheck` and `pnpm test` in `remotion/`, then render `CozyBurrowChairTest`. From the repository root, run `.venv\Scripts\python remotion/review_chair.py PATH_TO_RENDER`. The checks cover paw clearance, fixed forepaws during push-off, leg mesh folding and stretch, and the final cushion hold. The render check produces a contact sheet every three frames. Inspect the rendered contact and the frames before and after it, correct any visible issues, and repeat. Pass `--frames` if you changed the shot duration from the default.

## Open or reopen Studio

From the repository root, stage the media if `remotion/public/cozy-burrow` is missing or the render sources have changed. The original 43-second video and two WAVs are the default source files. Paths for replacement masters or narration can be passed via `--master`, `--welcome`, and `--chapter`.

```powershell
.venv\Scripts\python remotion/prepare_assets.py
Set-Location remotion
pnpm install --store-dir .pnpm-store
pnpm run studio --port=3013
```

Open [CozyBurrowOpening in Studio](http://localhost:3013/CozyBurrowOpening). The server runs while the command is active. [Remotion Studio props guide](https://www.remotion.dev/docs/visual-editing)

## Swap a story or audio track

Put a new file anywhere under `remotion/public`. For example, copy a 16:9 illustration to `remotion/public/episodes/willow.png` and enter `episodes/willow.png` in **storyArtwork**. That image will appear on the book page and in the final shot. Use short lines on each page and preview the lettering before exporting. To swap narration or guitar, set the corresponding audio path. **chapterVoiceSeconds** sets the duration of the guitar duck under the chapter narration.

From `remotion/`, you can also export with the default settings through the CLI. The `--props` option accepts a JSON file with episode-specific values.

```powershell
pnpm run render ../outputs/cozy-burrow/v3/cozy-burrow-remotion.mp4
```

If you use an installed Chrome instead of Remotion's bundled browser, pass `--browser-executable` with its path. [Remotion browser option](https://www.remotion.dev/docs/options/browser-executable)
