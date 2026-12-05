# Voice Reference Catalogue

Generated: 2026-12-05T13:30:00Z (auto-generated — do not edit manually)

| Rank | Voice | Score | History | Best Temp | Steps | Reference | Prompt | Status |
|------|-------|-------|---------|-----------|-------|-----------|--------|--------|
| 1 | hedwig | 0.7877 | 4 | 0.4 | 1 | Y | Y | Catalogued |
| 2 | baldie | 0.7360 | 11 | 0.5 | 1 | Y | Y | Catalogued |
| 3 | mendy | 0.7052 | 15 | 0.3 | 1 | Y | Y | Catalogued |
| 4 | master | 0.6999 | 1 | 0.3 | 1 | Y | Y | Catalogued |
| 5 | wanker | 0.6997 | 6 | 0.2 | 1 | Y | Y | Catalogued |
| 6 | brotus | 0.6858 | 6 | 0.4 | 2 | Y | Y | Catalogued |
| 7 | clown | 0.6505 | 6 | 0.2 | 1 | Y | Y | Catalogued |
| 8 | orracle | 0.6364 | 1 | 0.3 | 1 | Y | Y | Catalogued |
| 9 | pothead | 0.6333 | 7 | 0.3 | 1 | Y | Y | Catalogued |
| 10 | peppuccino | 0.5741 | 24 | 0.2 | 1 | Y | Y | Catalogued |
| 11 | mom | 0.5641 | 7 | 0.7 | 1 | Y | Y | Catalogued |
| 12 | lucian | 0.4911 | 1 | 0.3 | 1 | Y | Y | Catalogued |
| 13 | rosita | 0.4676 | 7 | 0.7 | 1 | Y | Y | Catalogued |
| 14 | rudolf | 0.3931 | 7 | 0.7 | 1 | Y | Y | Catalogued |
| — | alder | — | 0 | — | — | N | Y | Uncatalogued |
| — | brogan | — | 0 | — | — | N | Y | Uncatalogued |

## Summary

- **14 voices catalogued** — have reference.wav, manifest.json, voice-prompt.md, and scored history
- **2 voices uncatalogued** — alder, brogan lack reference.wav; score stays 0 until reference audio is added

## Scoring Method

All scores are speaker-similarity (SpeechBrain ECAPA vs Pocket TTS output), not naturalness. Benchmark text is fixed English paragraph. See tools/score_reference_voice.py.

## Adding a Voice

1. Place reference.wav (local, untracked) in references/<name>/
2. Create voice-prompt.md with persona prompt (tracked)
3. Run scorer: uv run tools/score_reference_voice.py references/<name>
4. Catalogue regenerates on next scoring run

## Worker Discovery

The voice worker resolve_voice() auto-discovers any folder under references/ that has all three files. Legacy aliases map: gut->orracle, bo->master, bp->peppuccino, ff->hedwig, sa->lucian.
