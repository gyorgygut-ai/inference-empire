# Reference voice similarity tuning

For a persona, prepare its conditioning once, then use the same fixed benchmark
for every tuning round:

```sh
uv run --script apps/workers/voice/tools/score_reference_voice.py \
  apps/workers/voice/references/<voice>
```

The scorer synthesizes one clip from a fixed, multi-sentence English benchmark
text with a fixed generation seed. It records the SpeechBrain similarity score
and appends the round's settings, seed, exact benchmark text, and score to
`score_history`. `score` is the latest round's score.
Low scores are kept; `0.5` is a tuning goal, not a save threshold.

To iterate, change one setting in that persona's manifest and rerun the command.
Compare the new score with earlier rounds; retain settings that improve
similarity and restore the previous settings if they do not. Keep the reference
audio, conditioning, benchmark, synthesis model, and
SpeechBrain scorer fixed while comparing rounds. Re-preparing conditioning is a
separate change and makes scores from before and after less directly comparable.
