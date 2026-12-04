# ARGUS — 体験チケット連動型 AI 相棒ロボット

**日本語** | [English](README.en.md) | [中文](README.zh-CN.md)

[![smoketest](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml/badge.svg)](https://github.com/masteren/ARGUS/actions/workflows/smoketest.yml)

観客がスマホで体験チケット（模擬決済）を買い、6脚ロボット（Freenove ＋ Raspberry Pi 5）を操作する展示作品。

資料：[要件定義書](docs/要件定義書_ARGUS_Ver1.0.md) / [API（CONTRACT.md）](CONTRACT.md) / [実機の接続](docs/DEPLOY_ROBOT.md)

## 構成

```
ARGUS_backend/   B：Flask + SQLite のバックエンドと Web 画面
vision/          A：画像認識
voice/           C：音声対話とロボットへの命令送信
tools/           起動スクリプトとスモークテスト
```

## 動かし方

```bash
pip install -r requirements.txt
bash tools/smoketest.sh                             # 実機・カメラ・API キーなしで全体を確認
python3 tools/run_all.py --robot <PiのIP> --vision  # 実機につないで全部起動
```

## チーム

| 担当 | メンバー | 役割 |
| --- | --- | --- |
| C | [@masteren](https://github.com/masteren)（リーダー） | 音声対話・ロボット連携・統合 |
| B | [@tsukky227](https://github.com/tsukky227) | バックエンド・Web |
| A | [@Hochadamas](https://github.com/Hochadamas) | 画像認識 |
| D | [@chibayanki](https://github.com/chibayanki) | 観客体験・デザイン・テスト |
