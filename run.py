#!/usr/bin/env python3
"""Run one Instagram Reel job end to end (thin wrapper over scripts/run_job.py).

  python run.py --topic "5 AI tools for writing better essays" --style animated --storyboard storyboard.json
  python run.py --topic "5 AI tools for writing better essays" --style stock --storyboard storyboard.json

The finished Reel is left in output/jobs/<slug>/ with status
awaiting_approval. Nothing is published — M2 has no publisher.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from scripts.run_job import main

if __name__ == "__main__":
    raise SystemExit(main())
