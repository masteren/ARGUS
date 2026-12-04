# ARGUS — 与体验票联动的 AI 伙伴机器人

[日本語](README.md) | [English](README.en.md) | **中文**

[![smoketest](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml/badge.svg)](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml)

展览作品：观众用手机登录，购买体验票（模拟支付）后，即可操控六足机器人（Freenove ＋ Raspberry Pi 5）。

- 需求：[docs/要件定義書_ARGUS_Ver1.0.md](docs/要件定義書_ARGUS_Ver1.0.md)（日文）
- API 以此为准：[CONTRACT.md](CONTRACT.md)
- 实机连接与故障处理：[docs/DEPLOY_ROBOT.md](docs/DEPLOY_ROBOT.md)

## 目录结构

```
ARGUS_backend/   B：Flask + SQLite 后端与网页
vision/          A：图像识别
voice/           C：语音对话与向机器人发送指令
tools/           启动脚本与冒烟测试
docs/            设计与课题文档
```

## 运行方法

```bash
pip install -r requirements.txt

bash tools/smoketest.sh                          # 不需要实机、摄像头和 API Key，检查整体流程

cd ARGUS_backend && PORT=5001 python3 app.py     # 只启动后端 → http://localhost:5001
python3 tools/run_all.py --robot <Pi 的 IP> --vision   # 连接实机，全部启动
```

- macOS 的 AirPlay 会占用 5000 端口，所以用 `PORT=5001`
- 连接实机时，先关闭 Freenove 官方客户端 `Main.py`
- `ARGUS_DEBUG=1` 只在开发时使用，展览时务必关闭

## 团队

| 分工 | 成员 | 职责 | 目录 |
| --- | --- | --- | --- |
| C | [@masteren](https://github.com/masteren)（队长） | 语音对话、机器人联动、系统集成 | `voice/` |
| B | [@tsukky227](https://github.com/tsukky227) | 后端与网页 | `ARGUS_backend/` |
| A | [@Hochadamas](https://github.com/Hochadamas) | 图像识别 | `vision/` |
| D | [@chibayanki](https://github.com/chibayanki) | 观众体验、设计、测试 | — |

在分支上开发，`bash tools/smoketest.sh` 全部通过（ALL GREEN）后再向 main 提交 Pull Request。每个 Pull Request 都会由 GitHub Actions 自动运行同样的冒烟测试。
