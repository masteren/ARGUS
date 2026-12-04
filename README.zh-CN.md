# ARGUS — 与体验票联动的 AI 伙伴机器人

[日本語](README.md) | [English](README.en.md) | **中文**

[![smoketest](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml/badge.svg)](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml)

展览作品：观众用手机购买体验票（模拟支付），操控六足机器人（Freenove ＋ Raspberry Pi 5）。

资料（日文）：[需求定义](docs/要件定義書_ARGUS_Ver1.0.md) / [API（CONTRACT.md）](CONTRACT.md) / [实机连接](docs/DEPLOY_ROBOT.md)

## 结构

```
ARGUS_backend/   B：Flask + SQLite 后端与网页
vision/          A：图像识别
voice/           C：语音对话与机器人指令
tools/           启动脚本与冒烟测试
```

## 运行

```bash
pip install -r requirements.txt
bash tools/smoketest.sh                              # 不需要实机、摄像头和 API Key
python3 tools/run_all.py --robot <Pi 的 IP> --vision  # 连接实机全部启动
```

## 团队

| 分工 | 成员 | 职责 |
| --- | --- | --- |
| C | [@masteren](https://github.com/masteren)（队长） | 语音对话、机器人联动、系统集成 |
| B | [@tsukky227](https://github.com/tsukky227) | 后端与网页 |
| A | [@Hochadamas](https://github.com/Hochadamas) | 图像识别 |
| D | [@chibayanki](https://github.com/chibayanki) | 观众体验、设计、测试 |
