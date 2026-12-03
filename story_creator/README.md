# Prepare story text for narration

The [production pipeline](../docs/pipeline.md#create-an-episode) writes the transcript and prepares it for speech. For an existing transcript, use `create_voice.py` to prepare and narrate it, or run the preparation step on its own.

```powershell
.venv\Scripts\python -m story_creator.prepare INPUT.txt --out PREPARED.txt
```

The `stories/` and `comparisons/` directories contain earlier drafts and writing samples.
