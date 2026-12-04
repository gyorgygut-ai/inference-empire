# Reference voice similarity tuning

The scorer synthesizes the same English benchmark using Pocket TTS and compares
the result to the persona's `reference.wav` with SpeechBrain ECAPA speaker
verification. This is a speaker-similarity metric, not a measure of naturalness
or persona quality. Scores from older Chatterbox benchmarks are not comparable.

Run the three temperature trials for Hedwig and Peppuccino:

```sh
uv run --script apps/workers/voice/tools/score_reference_voice.py \
  --output-dir /private/var/folders/mz/xc2ghbrx02n6t_thr20cwcc80000gn/T/opencode/voice-iteration \
  apps/workers/voice/references/hedwig \
  apps/workers/voice/references/peppuccino
```

Generated WAVs are written to the output directory; each manifest receives the
temperature, benchmark, model, score, and output path for each run. The defaults
are temperature `0.2`, `0.3`, and `0.4`; use repeated `--temperature` options to
override them.
