## Quick Start

- Drop your .gguf file(s) into ./models/ and match the filenames in config/llama-swap.yaml.
- Start the stack: ```docker compose up -d --build```
- Watch live telemetry: ```tail -f data/state/telemetry.jsonl```
- Inspect identity evolution: ```cat data/state/STATE.md``` and ```ls -la data/state/state_history/```