# ARGUS — AI Companion Robot Linked to Experience Tickets

[日本語](README.md) | **English** | [中文](README.zh-CN.md)

[![smoketest](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml/badge.svg)](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml)

An exhibition piece: visitors buy experience tickets (mock payment) on their phones and control a six-legged robot (Freenove + Raspberry Pi 5).

Docs (Japanese): [requirements](docs/要件定義書_ARGUS_Ver1.0.md) / [API (CONTRACT.md)](CONTRACT.md) / [connecting the robot](docs/DEPLOY_ROBOT.md)

## Structure

```
ARGUS_backend/   B: Flask + SQLite backend and web pages
vision/          A: image recognition
voice/           C: voice dialogue and robot commands
tools/           launch scripts and smoke test
```

## Running it

```bash
pip install -r requirements.txt
bash tools/smoketest.sh                             # whole system, no robot / camera / API key
python3 tools/run_all.py --robot <Pi IP> --vision   # everything, on the real robot
```

## Team

| Part | Member | Role |
| --- | --- | --- |
| C | [@masteren](https://github.com/masteren) (leader) | Voice dialogue, robot integration, system integration |
| B | [@tsukky227](https://github.com/tsukky227) | Backend and web |
| A | [@Hochadamas](https://github.com/Hochadamas) | Image recognition |
| D | [@chibayanki](https://github.com/chibayanki) | Visitor experience, design, testing |
