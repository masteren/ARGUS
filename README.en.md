# ARGUS — AI Companion Robot Linked to Experience Tickets

[日本語](README.md) | **English** | [中文](README.zh-CN.md)

[![smoketest](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml/badge.svg)](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml)

An exhibition piece: visitors log in on their phones, buy experience tickets (mock payment), and control a six-legged robot (Freenove + Raspberry Pi 5).

- Requirements: [docs/要件定義書_ARGUS_Ver1.0.md](docs/要件定義書_ARGUS_Ver1.0.md) (Japanese)
- API source of truth: [CONTRACT.md](CONTRACT.md)
- Connecting the real robot and troubleshooting: [docs/DEPLOY_ROBOT.md](docs/DEPLOY_ROBOT.md)

## Structure

```
ARGUS_backend/   B: Flask + SQLite backend and web pages
vision/          A: image recognition
voice/           C: voice dialogue and commands to the robot
tools/           launch scripts and the smoke test
docs/            design and assignment documents
```

## Running it

```bash
pip install -r requirements.txt

bash tools/smoketest.sh                          # checks the whole system without the robot, camera or API key

cd ARGUS_backend && PORT=5001 python3 app.py     # backend only → http://localhost:5001
python3 tools/run_all.py --robot <Pi IP> --vision   # everything, connected to the real robot
```

- On macOS, AirPlay uses port 5000, so use `PORT=5001`
- Close Freenove's official client `Main.py` before connecting to the robot
- `ARGUS_DEBUG=1` is for development only; always keep it OFF at the exhibition

## Team

| Part | Member | Role | Directory |
| --- | --- | --- | --- |
| C | [@masteren](https://github.com/masteren) (leader) | Voice dialogue, robot integration, system integration | `voice/` |
| B | [@tsukky227](https://github.com/tsukky227) | Backend and web | `ARGUS_backend/` |
| A | [@Hochadamas](https://github.com/Hochadamas) | Image recognition | `vision/` |
| D | [@chibayanki](https://github.com/chibayanki) | Visitor experience, design, testing | — |

Work happens on branches; open a pull request to main once `bash tools/smoketest.sh` is ALL GREEN. GitHub Actions runs the same smoke test on every pull request.
