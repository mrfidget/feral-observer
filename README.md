## Quick Start

- Drop your .gguf file(s) into ./models/ and match the filenames in config/llama-swap.yaml.
- Start the stack: ```docker compose up -d --build```
- Watch live telemetry: ```tail -f data/state/telemetry.jsonl```
- Inspect identity evolution: ```cat data/state/STATE.md``` and ```ls -la data/state/state_history/```


## Structure
```
feral-observer/
├── docker-compose.yml
├── config/
│   └── llama-swap.yaml
├── steward/
│   ├── Dockerfile
│   ├── requirements.txt
│   └── steward.py
├── world/
│   ├── Dockerfile
│   └── world.py
├── models/          # Place your Q4_K_M .gguf files here
└── data/            # Auto-created at runtime (STATE.md, STATE.log, state_history/, telemetry.jsonl)
```

## Non root
```
mkdir -p data/state data/sandbox
sudo chown -R 1000:1000 data/state data/sandbox
```

```docker compose exec world python -c "import urllib.request; print(urllib.request.urlopen(urllib.request.Request('http://localhost:9000/mode/silent_earth', method='POST')).read().decode())" # or age_of_chaos, or baseline```