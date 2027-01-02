# Local speech-to-text — `hermes-stt.service`

P1 of the audio-archive pipeline (`plans/2027-01-02-audio-archive-pipeline.md`):
recordings — meetings, calls, voice memos — get transcribed **on the
deployment**, not shipped to a cloud STT API. English and Cantonese are the
required languages; SenseVoice-Small covers `en/zh/yue/ja/ko` plus emotion and
event tags, runs fully offline as int8 ONNX weights under sherpa-onnx, and is
~0.3× real-time on the box's shared cores.

The service is a deliberately tiny sibling of `hermes-embed`: stdlib HTTP,
loopback only, weights pinned by what's on disk, one serialized inference
worker so a folder-drop batch job cannot starve the gateway.

## What is installed

```
/opt/data/hermes-stt/venv                         sherpa-onnx (+ numpy)
/opt/data/hermes-stt/models/sense-voice-int8      model.int8.onnx + tokens.txt
/opt/data/hermes-stt/models/silero_vad.onnx       silero-vad weights
/etc/systemd/system/hermes-stt.service
```

The service code itself is **in git** — `scripts/stt_server.py` — so it is
deployed by the normal deploy path rather than living only on the disk. The
venv and weights are not in git: they are third-party binaries, and a cold
rebuild re-creates them with the documented commands below.

## The unit

The unit is a tracked file — `deploy/hermes-stt.service` — installed from git
rather than typed into `/etc/systemd/system/` by hand:

```bash
install -m 644 deploy/hermes-stt.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now hermes-stt
```

Boxes built by `install-aquarium.sh` (step 8) get all of this automatically:
the venv, the weights (`AQUARIUM_SKIP_STT_MODEL=1` defers the download and
drops `--offline`), the `/opt/data/recordings` drop zone, this unit,
`hermes-recordings-scan.{service,timer}`, and the health check. `aquarium
update` refreshes an installed unit from the release but never installs it on
a box that does not have it (`OPTIONAL_UNITS` in `deploy/aquarium.py`).

Each non-obvious line is doing a job:

- **`--host 127.0.0.1`** — the listener is loopback, so there is no remote
  surface to authenticate. That is why the service has no auth: adding a token
  would imply it is reachable, which it must not be.
- **`--model-dir` + `revision` in `/health`** — the weights are pinned by the
  files on disk, and `/health` reports the SHA-256 of the model file actually
  loaded, so a transcript can be tied to the exact weights that produced it.
  A model change must be a deliberate act (edit the unit, redeploy), never a
  restart pulling new weights.
- **`--vad-model`** — silero-vad segments long audio at utterance boundaries
  (SenseVoice is a batch encoder; there is no streaming variant) and caps each
  decode at `--max-segment-seconds`. Without it the service still works —
  audio is decoded in fixed windows — but boundaries may cut mid-word.
- **`--num-threads` + `CPUWeight=50` + `Nice=10`** — a batch transcription of
  a folder of recordings must lose to live chat on the shared cores, not
  compete evenly with it.
- **`--offline`** — sets `HF_HUB_OFFLINE`/`TRANSFORMERS_OFFLINE`, so once the
  weights are on disk the process needs no egress and cannot fetch different
  ones.
- **`ProtectSystem=strict` + `ReadWritePaths`** — the only writable path is
  the model cache.
- **`MemoryMax=6G`** — SenseVoice-Small int8 is ~250 MB of weights; each
  additional `(language, use_itn)` recognizer the service builds lazily is
  another resident copy. **Re-measure RSS after the first real workload** and
  tighten toward the real number rather than leaving headroom nobody verified.

`deploy_state.py` captures it automatically: its unit glob is `hermes-*`, so
the unit and its hash land in the state repo, and a hand-edit shows up in the
weekly drift check like any other.

## API

```
GET /health
  -> {"ok": true, "model": ".../sense-voice-int8",
      "model_file": ".../model.int8.onnx", "revision": "<sha256[:16]>",
      "loaded": true, "vad": true}

POST /v1/transcribe
  JSON: {"path": "/abs/file.wav", "language": "auto", "use_itn": true}
  raw:  WAV body (RIFF sniffed) or raw s16le 16 kHz mono PCM,
        with ?language=&use_itn= query params
  -> {"text": "...", "elapsed_s": 0.31, "duration_s": 4.2,
      "segments": [{"start_s": 0.0, "end_s": 4.2, "text": "...",
                    "lang": "yue", "emotion": "HAPPY", "event": ""}],
      "model": ".../sense-voice-int8"}
```

- `language` — `auto` (default) or `en|zh|yue|ja|ko`. An unrecognized hint is
  **refused** (400): a wrong hint produces a plausible-looking wrong
  transcript, so it fails loudly instead.
- `use_itn` — inverse text normalization (number/punctuation formatting),
  default `true`.
- Bounds: `MAX_AUDIO_BYTES` on the wire, `MAX_AUDIO_SECONDS` decoded —
  rejected, not truncated, because a truncated transcript claims to represent
  audio it does not.
- Before the model finishes loading, `/v1/transcribe` answers 503 and
  `/health` reports `ok: false` — a wrong answer is never returned during
  warmup.
- Requires **16-bit PCM WAV** (any rate — it resamples) or raw s16le mono
  16 kHz. iOS `audio/mp4` and other containers must be converted first
  (`ffmpeg -i in.m4a -f s16le -acodec pcm_s16le -ar 16000 -ac 1 out.pcm`);
  that conversion is the batch worker's job (P2), not this service's.

## Health

```bash
curl -s http://127.0.0.1:8792/health
# {"ok":true,"model":"/opt/data/hermes-stt/models/sense-voice-int8",...,"vad":true}
```

`ok` is false while the model loads (~seconds from a warm page cache);
requests during that window get 503 rather than a wrong answer.

## Turning it on

The service being installed changes nothing by itself — the batch pipeline
(P2: watched folder + `recordings_worker.py` + RAG ingest) is what calls it.
The planned wiring, per the pipeline plan:

```yaml
recordings:
  enabled: true
  dir: /opt/data/recordings
  engine_url: http://127.0.0.1:8792
```

## Cold rebuild

```bash
mkdir -p /opt/data/hermes-stt/models && cd /opt/data/hermes-stt
python3.11 -m venv venv
./venv/bin/pip install "sherpa-onnx>=1.13,<3"

# SenseVoice-Small int8 (en/zh/yue/ja/ko + emotion/event tags), ~250 MB:
curl -fL -o /tmp/sense-voice.tar.bz2 \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17.tar.bz2
tar -xf /tmp/sense-voice.tar.bz2 -C models/
mv models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2024-07-17 \
   models/sense-voice-int8

# silero-vad:
curl -fL -o models/silero_vad.onnx \
  https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx

chown -R hermes:hermes /opt/data/hermes-stt
install -m 644 /opt/data/hermes-agent/deploy/hermes-stt.service \
  /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now hermes-stt
```

Pin the `sherpa-onnx` floor deliberately: `>=1.13` for a tested release, never
unbounded — this repo's dependency policy exists because a quarantined
upstream release must not break a cold rebuild.

Smoke check:

```bash
curl -s http://127.0.0.1:8792/health
ffmpeg -i some-recording.m4a -f s16le -acodec pcm_s16le -ar 16000 -ac 1 /tmp/clip.pcm
curl -s -X POST --data-binary @/tmp/clip.pcm \
  -H 'Content-Type: application/octet-stream' \
  http://127.0.0.1:8792/v1/transcribe | python3 -m json.tool
```
