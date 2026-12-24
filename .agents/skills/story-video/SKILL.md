---
name: story-video
description: Make a narrated 3D story video from a story script in Google Drive, or check, resume or stop one. Use for any request about story videos, storyboards, narration or renders.
---

# Make a story video

1. **Read the story** the user named from the attached Google Drive resource.
2. **Write `storyboard.json`** in the format below. Pick a short `job` name. Split the
   story into scenes of 1-3 sentences (about 5-15 seconds). Keep the user's wording in
   `narration` unless they ask for changes. Change setting, time, shot and camera move
   between scenes so the video does not feel static.
3. `python3 pipeline/story.py validate storyboard.json` and fix what it reports.
4. **Stills:** `python3 pipeline/story.py render storyboard.json --quality stills`, then
   `python3 pipeline/story.py wait JOB`. This also makes the narration.
   Give the user the `preview_sheet` link, then **stop and ask** for changes or approval.
5. **Final:** run `render storyboard.json --quality final`. Exit code 4 means approval is
   needed: tell the user the estimated units and **stop and ask**. After a yes, rerun with
   the `--approve-units` number they agreed to.
6. Run `wait JOB`. Exit 3 means still rendering: run it again, and keep going until exit 0
   or 1. Do not end your turn before that, because ending the turn sends the "finished" alert.
7. Reply with the video link, its length and the units used.

If the user said "no approvals", skip the stop in step 4 only. The unit limit always applies.

**When something fails:** run the same `render` command again. Narration and finished
scenes are stored in Drive and are not made twice. After two failures with the same error,
stop and show the user the error and the last lines of `worker.log` from the job folder.
**If asked to cancel:** `python3 pipeline/story.py stop JOB`.

# Storyboard format

See `examples/lantern.json` for a complete one.

- Top level: `job`, `title`, `voice_id`, `characters`, `scenes`. Optional: `model_id`,
  `language_code`, `voice_settings`, `aspect` (`16:9`, `9:16`, `1:1`).
  If the user gave no voice, use `$DEFAULT_VOICE_ID`.
- **characters** (name -> look): `type` `person` or `animal`; `height` in metres (adult 1.6,
  child 1.2, dog 0.7); `color` clothes or fur; `hair`; `skin`. People also take
  `outfit: "dress"`, `hair_style: "long"`, `beard: true`, `hat: "#rrggbb"`, `trousers`.
  Colors are always `#rrggbb`.
- **scenes**: `id` (a-z0-9), `narration`, `setting` (`meadow forest desert snow village
  shore room`), `time` (`day sunset night`), `cast`, `props`, `camera`. A scene may set its
  own `voice_id`.
- **cast**: `who`, `action` (`idle walk run talk wave jump sit`), `from` [x, y], optional
  `to` [x, y], `turn` in degrees (0 faces the camera, positive turns to the right).
- **props**: `type` (`tree pine palm bush rock flower house fence campfire lamp well table
  chair chest boat cloud glb`), `at` [x, y], optional `scale`, `turn`. For `glb`, `file` is
  a model in `assets/`.
- **camera**: `shot` (`wide medium close`), `move` (`static push pull orbit pan crane`),
  optional `target` (a cast name or [x, y]) and `angle` in degrees.

**Space:** metres. x is left/right, y is away from the camera, [0, 0] is centre stage.
Keep cast within x -4..4, y -1..3. Put props at y 1..5 or beside the cast, never between
the cast and the camera. Leave 0.8 m between characters. In a `room`, stay within x -5..5,
y -3..4. If the story needs something not listed, use the closest match and tell the user.
