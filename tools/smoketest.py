#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ARGUS ローカル結合スモークテスト — 三モジュールのデータ閉ループだけを検証する。

    観客 --POST /auth/register・/purchase・/pay--> B --GET /commands--> C(paid_poller の実コード) --> bridge
                          <--POST /commands/{id}/done-- C
    B(missions: active) <--POST /upload type=mission_person-- A
    B --> /mission/latest = success, /overlay = bbox

実機(Freenove)・マイク・カメラ・OpenAI キーは一切要らない。音声 STT/TTS は対象外。

C は書き直したコピーではなく voice/paid_poller.py の poll_paid_commands を
そのまま import してスレッドで回す。したがって「本物のエンドポイント」を叩いている。
bridge は MockBridge を継承した RecordingBridge で、受け取った action を記録するだけ。

使い方:  bash tools/smoketest.sh          （PORT=5001 で起動。PORT= で上書き可）
"""

import base64
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import warnings
from pathlib import Path

warnings.filterwarnings("ignore")  # urllib3 の LibreSSL 警告など、判定に無関係な雑音を消す

import requests

# ==================================================
# 設定
# ==================================================
ROOT = Path(__file__).resolve().parent.parent
BACKEND_DIR = ROOT / "ARGUS_backend"
VOICE_DIR = ROOT / "voice"

# macOS の AirPlay Receiver が 5000 を掴むので、既定は 5001 で逃がす。
PORT = int(os.environ.get("PORT", "5001"))
BASE_URL = "http://127.0.0.1:%d" % PORT

# 本番の argus.db を絶対に触らないよう、使い捨てDBを別名で作る（最後に消す）。
DB_PATH = BACKEND_DIR / "argus.smoketest.db"
LOG_PATH = BACKEND_DIR / "argus.smoketest.log"

BOOT_TIMEOUT = 25.0     # B が /health を返すまで待つ上限（秒）
POLL_INTERVAL = 0.3     # 実 poller のポーリング間隔。既定の 2 秒だとテストが遅いので詰める
STEP_TIMEOUT = 15.0     # 「C が受け取るまで」「done になるまで」の待ち上限（秒）

MISSION_BBOX = [100, 80, 220, 400]
MISSION_FRAME_WH = [640, 480]


# B の PAY_MIN_INTERVAL_SEC / AUTH_MIN_INTERVAL_SEC と同じ既定値。B 側を変えたらここも合わせる。
PAY_MIN_INTERVAL = float(os.environ.get("ARGUS_PAY_MIN_INTERVAL", "1.5"))
AUTH_MIN_INTERVAL = float(os.environ.get("ARGUS_AUTH_MIN_INTERVAL", "1.0"))


class SmokeFailure(Exception):
    """1ステップでも落ちたらこれを投げ、全体を非0終了させる。"""


# ==================================================
# 表示 / 判定ヘルパ
# ==================================================
def section(title):
    print("\n%s" % title, flush=True)


def ok(label):
    print("  ✓ %s" % label, flush=True)


def check(label, condition, detail=""):
    if condition:
        ok(label)
        return
    print("  ✗ %s" % label, flush=True)
    if detail:
        print("      → %s" % detail, flush=True)
    raise SmokeFailure(label)


def wait_until(predicate, timeout=STEP_TIMEOUT, interval=0.2):
    """predicate() が真を返すまで待つ。返り値は最後の predicate() の結果。"""
    deadline = time.time() + timeout
    result = False
    while time.time() < deadline:
        try:
            result = predicate()
        except Exception:
            result = False
        if result:
            return result
        time.sleep(interval)
    return result


def get_json(path, **params):
    resp = requests.get(BASE_URL + path, params=params or None, timeout=5)
    return resp.status_code, resp.json()


def post_json(path, payload, client=None):
    """client に requests.Session を渡すと、そのセッション（＝ログイン状態）で送る。"""
    resp = (client or requests).post(BASE_URL + path, json=payload, timeout=5)
    return resp.status_code, resp.json()


def get_json_as(client, path):
    resp = client.get(BASE_URL + path, timeout=5)
    return resp.status_code, resp.json()


def wait_auth_interval():
    """ログイン・登録は同一IPからの連打を弾くので、続けて送るときは間を空ける。"""
    time.sleep(AUTH_MIN_INTERVAL + 0.1)


# ==================================================
# B（バックエンド）の起動 / 停止
# ==================================================
def port_is_busy(port):
    sock = socket.socket()
    sock.settimeout(0.5)
    try:
        sock.connect(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def start_backend():
    """PORT と ARGUS_DB を環境変数で渡して app.py を別プロセスで起動する。"""
    env = os.environ.copy()
    env["PORT"] = str(PORT)
    env["ARGUS_DB"] = str(DB_PATH)
    env["PYTHONUNBUFFERED"] = "1"

    log_file = LOG_PATH.open("w", encoding="utf-8")
    proc = subprocess.Popen(
        [sys.executable, "app.py"],
        cwd=str(BACKEND_DIR),
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        start_new_session=True,   # プロセスグループごと確実に落とせるようにする
    )
    return proc, log_file


def wait_for_health(proc):
    deadline = time.time() + BOOT_TIMEOUT
    while time.time() < deadline:
        if proc.poll() is not None:
            return False
        try:
            status, body = get_json("/health")
            if status == 200 and body.get("ok"):
                return True
        except Exception:
            pass
        time.sleep(0.3)
    return False


def stop_backend(proc, log_file):
    if log_file is not None and not log_file.closed:
        log_file.close()

    if proc is None or proc.poll() is not None:
        return

    # 「穏やかに終了 → 効かなければ強制終了」の2段。
    # POSIX は start_new_session=True で分けたプロセスグループごと落とす。
    # Windows には killpg / getpgid / SIGKILL が無いので Popen のメソッドを使う。
    for stage in ("terminate", "kill"):
        try:
            if os.name == "posix":
                sig = signal.SIGTERM if stage == "terminate" else signal.SIGKILL
                os.killpg(os.getpgid(proc.pid), sig)
            else:
                getattr(proc, stage)()
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            proc.wait(timeout=5)
            return
        except subprocess.TimeoutExpired:
            continue


def dump_backend_log():
    if not LOG_PATH.exists():
        return
    text = LOG_PATH.read_text(encoding="utf-8", errors="replace").strip()
    if not text:
        return
    print("\n---- B のログ（末尾30行）" + "-" * 30, flush=True)
    for line in text.splitlines()[-30:]:
        print("   " + line, flush=True)
    print("-" * 54, flush=True)


def remove_temp_files():
    """使い捨てDBとログを消す。

    Windows では B を終了させた直後、まだ SQLite のハンドルが OS から解放されて
    おらず unlink が PermissionError(WinError 32) になることがある。消し残すと
    次回の実行が前回の transactions を引き継いでしまい、[5] の課金集計が合わなく
    なる（＝実際に起きた）。数回リトライしてから諦める。
    """
    removed = []
    for path in (DB_PATH, Path(str(DB_PATH) + "-wal"), Path(str(DB_PATH) + "-shm"), LOG_PATH):
        for attempt in range(10):
            if not path.exists():
                break
            try:
                path.unlink()
                removed.append(path.name)
                break
            except PermissionError:
                if attempt == 9:
                    print(
                        "！ %s を消せませんでした。次回の実行前に手で消してください"
                        "（残すと課金集計がずれます）。" % path.name,
                        flush=True,
                    )
                    break
                time.sleep(0.3)
    return removed


# ==================================================
# C：本物の paid_poller をロードする
# ==================================================
class RecordingBridge(object):
    """MockBridge を継承し、C の実コードが送ってきた action を記録する。

    MockBridge のログ出力はそのまま残すので、ターミナルには実機と同じ
    「🦿 [MOCK] robot <- forward ...」が流れる。"""

    def __init__(self, mock_cls):
        self._mock = mock_cls()
        self._lock = threading.Lock()
        self.actions = []

    def send(self, action, **kwargs):
        with self._lock:
            self.actions.append(action)
        self._mock.send(action, **kwargs)

    def has(self, action):
        with self._lock:
            return action in self.actions

    def snapshot(self):
        with self._lock:
            return list(self.actions)


def load_real_poller():
    """voice/ を import パスに足して、C の実コードをそのまま読み込む。

    argus_voice.py は openai / sounddevice を import するので触らない。
    ここで要るのは paid_poller と robot_bridge だけ。"""
    os.environ["PORT"] = str(PORT)          # module 読み込み時に B_URL が確定するので先に入れる
    sys.path.insert(0, str(VOICE_DIR))
    import robot_bridge
    import paid_poller
    return paid_poller, robot_bridge


# ==================================================
# 本体
# ==================================================
def run_checks():
    # ── 前提 ────────────────────────────────────────
    section("[0] 前提")
    check(
        "ポート %d が空いている" % PORT,
        not port_is_busy(PORT),
        "誰かが %d を使っている。macOS なら システム設定 > 一般 > AirDrop と Handoff > "
        "AirPlay レシーバー を切るか、PORT=5003 bash tools/smoketest.sh で逃がす" % PORT,
    )

    proc, log_file = start_backend()
    globals()["_PROC"] = proc
    globals()["_LOG_FILE"] = log_file

    check(
        "B が起動して /health を返す (PORT=%d)" % PORT,
        wait_for_health(proc),
        "%.0f 秒待っても応答なし。B のログを確認" % BOOT_TIMEOUT,
    )

    paid_poller, robot_bridge = load_real_poller()
    check(
        "C の paid_poller が PORT を見ている (B_URL=%s)" % paid_poller.B_URL,
        paid_poller.B_URL.endswith(":%d" % PORT),
        "paid_poller.B_URL = %r（PORT が効いていない）" % paid_poller.B_URL,
    )

    bridge = RecordingBridge(robot_bridge.MockBridge)
    threading.Thread(
        target=paid_poller.poll_paid_commands,
        args=(bridge,),
        kwargs={"interval": POLL_INTERVAL},
        daemon=True,
    ).start()
    ok("C の poll_paid_commands（実コード）をスレッドで起動")

    # ── 契約の封筒 ──────────────────────────────────
    section("[1] 契約：レスポンスの封筒 {\"ok\":true, ...}")
    status, body = get_json("/commands")
    check(
        "/commands が {\"ok\":true,\"commands\":[...]} を返す",
        status == 200 and body.get("ok") is True and isinstance(body.get("commands"), list),
        "status=%s body=%r" % (status, body),
    )
    status, body = get_json("/events")
    check(
        "/events が {\"ok\":true,\"events\":[...]} を返す",
        status == 200 and body.get("ok") is True and isinstance(body.get("events"), list),
        "status=%s body=%r" % (status, body),
    )

    # ── ログイン → 購入 → 消費 → C → bridge → done ─────
    section("[2] 観客：ログイン → チケット購入（模擬決済）→ B(/pay) → C(実 poller) → bridge → done")
    taro = requests.Session()

    status, body = post_json("/pay", {"action": "forward"}, taro)
    check(
        "未ログインの /pay は 401 で弾かれる",
        status == 401 and body.get("ok") is False and body.get("login_required") is True,
        "status=%s body=%r" % (status, body),
    )

    status, body = post_json("/auth/register", {"name": "x" * 100, "pin": "1234"}, taro)
    check(
        "長すぎる名前の登録は 400 で弾かれる",
        status == 400 and body.get("ok") is False,
        "status=%s body=%r" % (status, body),
    )
    status, body = post_json("/auth/register", {"name": "smoke_taro", "pin": "12a4"}, taro)
    check(
        "数字4桁でない PIN は 400 で弾かれる",
        status == 400 and body.get("ok") is False,
        "status=%s body=%r" % (status, body),
    )

    status, body = post_json("/auth/register", {"name": "smoke_taro", "pin": "1234"}, taro)
    check(
        "POST /auth/register で会員登録でき、残高 0 でログイン状態になる",
        status == 200 and body.get("ok") is True and (body.get("user") or {}).get("balance") == 0,
        "status=%s body=%r" % (status, body),
    )
    status, body = get_json_as(taro, "/me")
    check(
        "/me が logged_in=true と名前を返す",
        body.get("logged_in") is True and body["user"]["name"] == "smoke_taro",
        "status=%s body=%r" % (status, body),
    )

    wait_auth_interval()
    status, body = post_json("/auth/register", {"name": "smoke_taro", "pin": "9999"})
    check(
        "同じ名前での再登録は 409 で弾かれる",
        status == 409 and body.get("ok") is False,
        "status=%s body=%r" % (status, body),
    )

    status, body = post_json("/pay", {"action": "forward"}, taro)
    check(
        "残高 0 の /pay は 402（チケット不足）で弾かれ、取引は作られない",
        status == 402 and body.get("ok") is False and body.get("balance") == 0,
        "status=%s body=%r" % (status, body),
    )

    status, body = post_json("/purchase", {"pack": "pack_999"}, taro)
    check(
        "存在しないパックの購入は 400 で弾かれる",
        status == 400 and body.get("ok") is False,
        "status=%s body=%r" % (status, body),
    )
    status, body = post_json("/purchase", {"pack": "pack_500"}, taro)
    check(
        "POST /purchase pack_500 で模擬決済が通り、残高が 500 になる",
        status == 200
        and body.get("ok") is True
        and body.get("balance") == 500
        and str(body.get("payment_id", "")).startswith("dummy_"),
        "status=%s body=%r" % (status, body),
    )

    # 直前の 402 も /pay の連打間隔に数えられるので、間を空けてから本番の1発目を撃つ
    time.sleep(PAY_MIN_INTERVAL + 0.1)
    status, pay = post_json("/pay", {"action": "forward"}, taro)
    check(
        "POST /pay action=forward が受理され、残高が 400 に減った",
        status == 200 and pay.get("ok") is True and pay.get("command_id") and pay.get("balance") == 400,
        "status=%s body=%r" % (status, pay),
    )
    forward_command_id = pay["command_id"]

    # ── 連打への備え（要件定義書 NFR）───────────────
    # 展示端末は共用なので、連打だけを弾いて端末ごと締め出さないこと。
    #
    # ここは「直前の /pay のすぐ後に撃つ」ことが条件。done 待ち（C の poller は
    # interval=2秒）を挟んでから撃つと PAY_MIN_INTERVAL(1.5秒) を超えてしまい、
    # 2発目が正規の要求として 200 で通る。タイミング次第で通ったり落ちたりする
    # 不安定なテストになっていたので、1発目の直後へ移した。
    # 429 は残高を減らさず transactions に行も作らない（app.py は減算より前で返す）
    # ため、[5] の集計は汚れない。
    status, blocked = post_json("/pay", {"action": "forward"}, taro)
    check(
        "連打（%.1f秒以内の再送）は 429 で弾かれ、残高は減らない" % PAY_MIN_INTERVAL,
        status == 429
        and blocked.get("ok") is False
        and get_json_as(taro, "/me")[1]["user"]["balance"] == 400,
        "status=%s body=%r" % (status, blocked),
    )

    check(
        "C の RecordingBridge が forward を受け取った",
        wait_until(lambda: bridge.has("forward")),
        "%.0f 秒以内に届かず。bridge が受けた action = %r" % (STEP_TIMEOUT, bridge.snapshot()),
    )

    def forward_is_done():
        _, done = get_json("/commands", status="done")
        return forward_command_id in [c["id"] for c in done.get("commands", [])]

    check(
        "B 側でコマンド id=%d が done になった" % forward_command_id,
        wait_until(forward_is_done),
        "%.0f 秒待っても pending のまま" % STEP_TIMEOUT,
    )

    # ── ログアウト・再ログイン ─────────────────────
    status, body = post_json("/auth/logout", {}, taro)
    check("POST /auth/logout でログアウトできる", status == 200 and body.get("ok") is True)
    status, body = post_json("/pay", {"action": "forward"}, taro)
    check(
        "ログアウト後の /pay は 401 で弾かれる",
        status == 401 and body.get("login_required") is True,
        "status=%s body=%r" % (status, body),
    )

    wait_auth_interval()
    status, body = post_json("/auth/login", {"name": "smoke_taro", "pin": "0000"}, taro)
    check(
        "PIN を間違えたログインは 401 で弾かれる",
        status == 401 and body.get("ok") is False,
        "status=%s body=%r" % (status, body),
    )
    wait_auth_interval()
    status, body = post_json("/auth/login", {"name": "smoke_taro", "pin": "1234"}, taro)
    check(
        "正しい PIN で再ログインでき、残高 400 が引き継がれている",
        status == 200 and body.get("ok") is True and body["user"]["balance"] == 400,
        "status=%s body=%r" % (status, body),
    )

    # 間隔を空ければ通常どおり受理される（＝締め出しではない）
    time.sleep(PAY_MIN_INTERVAL + 0.1)

    # ── ミッション開始 ──────────────────────────────
    section("[3] 別の観客が購入して search_person（500）→ ミッションが active になる")
    hanako = requests.Session()
    wait_auth_interval()
    status, body = post_json("/auth/register", {"name": "smoke_hanako", "pin": "5678"}, hanako)
    check(
        "smoke_hanako が会員登録できた",
        status == 200 and body.get("ok") is True,
        "status=%s body=%r" % (status, body),
    )
    status, body = post_json("/purchase", {"pack": "pack_500"}, hanako)
    check(
        "smoke_hanako が pack_500 を購入できた（残高 500）",
        status == 200 and body.get("balance") == 500,
        "status=%s body=%r" % (status, body),
    )

    status, pay = post_json("/pay", {"action": "search_person"}, hanako)
    check(
        "POST /pay action=search_person が受理され、残高がちょうど 0 になる",
        status == 200 and pay.get("ok") is True and pay.get("balance") == 0,
        "status=%s body=%r" % (status, pay),
    )

    status, body = get_json("/mission/active")
    check(
        "/mission/active が active=true を返す",
        status == 200 and body.get("ok") is True and body.get("active") is True,
        "status=%s body=%r" % (status, body),
    )

    check(
        "C の RecordingBridge が search_person（巡回モーション）も受け取った",
        wait_until(lambda: bridge.has("search_person")),
        "bridge が受けた action = %r" % (bridge.snapshot(),),
    )

    # ── A の検出でミッション成功 ────────────────────
    section("[4] A(/upload type=mission_person + bbox) → ミッション成功 + HUD オーバーレイ")
    fake_jpeg_b64 = base64.b64encode(b"smoketest-dummy-frame-not-a-real-jpeg").decode("ascii")
    status, up = post_json(
        "/upload",
        {
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "type": "mission_person",
            "confidence": 0.91,
            "image": fake_jpeg_b64,
            "bbox": MISSION_BBOX,
            "frame_wh": MISSION_FRAME_WH,
        },
    )
    check(
        "POST /upload が mission_success=true を返す",
        status == 200 and up.get("ok") is True and up.get("mission_success") is True,
        "status=%s body=%r" % (status, up),
    )

    status, body = get_json("/mission/latest")
    mission = body.get("mission") or {}
    check(
        "/mission/latest の状態が success に変わった",
        status == 200 and mission.get("status") == "success",
        "status=%s body=%r" % (status, body),
    )
    check(
        "/mission/active が active=false に戻った",
        get_json("/mission/active")[1].get("active") is False,
        "まだ active のまま",
    )

    status, body = get_json("/overlay")
    check(
        "/overlay に bbox=%r と frame_wh=%r が載っている" % (MISSION_BBOX, MISSION_FRAME_WH),
        status == 200
        and body.get("bbox") == MISSION_BBOX
        and body.get("frame_wh") == MISSION_FRAME_WH,
        "status=%s body=%r" % (status, body),
    )

    status, body = get_json("/events", limit=5)
    latest = (body.get("events") or [{}])[0]
    check(
        "/events からも mission_person が bbox 付きで読める",
        latest.get("type") == "mission_person" and latest.get("bbox") == MISSION_BBOX,
        "先頭イベント = %r" % (latest,),
    )

    # ── 決済台帳 ────────────────────────────────────
    section("[5] transactions の状態が paid（/api/ranking で間接確認）・残高の整合")
    status, body = get_json("/api/ranking")
    ranking = body.get("ranking") or []
    totals = {r["payer_name"]: r["total_amount"] for r in ranking}
    check(
        "/api/ranking（status='paid' のみ集計）に2件の取引が載っている",
        status == 200 and body.get("ok") is True and len(ranking) >= 2,
        "status=%s body=%r" % (status, body),
    )
    status, feed = get_json("/api/transactions", limit=5)
    check(
        "/api/transactions が直近の取引を返す（公開ページのフィード用）",
        status == 200
        and feed.get("ok") is True
        and [t["payer_name"] for t in feed.get("transactions", [])][:2]
        == ["smoke_hanako", "smoke_taro"],
        "status=%s body=%r" % (status, feed),
    )

    check(
        "内訳が正しい: smoke_taro=100(forward), smoke_hanako=500(search_person)",
        totals.get("smoke_taro") == 100 and totals.get("smoke_hanako") == 500,
        "集計 = %r" % (totals,),
    )

    # 残高 ＝ 購入したチケットの合計 − 消費したチケットの合計（ER図の注記どおり）
    import sqlite3
    con = sqlite3.connect(str(DB_PATH))
    try:
        rows = con.execute(
            """
            SELECT u.name, u.balance,
                   COALESCE((SELECT SUM(tickets) FROM purchases p WHERE p.user_id = u.id), 0),
                   COALESCE((SELECT SUM(amount) FROM transactions t WHERE t.user_id = u.id), 0)
            FROM users u ORDER BY u.id
            """
        ).fetchall()
    finally:
        con.close()
    check(
        "全会員で 残高 = 購入合計 − 消費合計（smoke_taro 400 / smoke_hanako 0）",
        rows == [("smoke_taro", 400, 500, 100), ("smoke_hanako", 0, 500, 500)],
        "users = %r" % (rows,),
    )

    # ── 運営の停止：未実行キューは cancelled になり、ロボットへは送られない ──
    section("[6] 運営の停止（/control stop）→ 未実行は cancelled・送られない ／ /commands?limit")

    # 未実行の命令を DB に直接3件積み、すぐ停止する。C も 0.3 秒ごとに取りに来るので、
    # 停止より先に C が拾う分があってもよい（その分は done で、実際に送られている）。
    # 判定は「cancelled の分は1件も送られていない」「done の分は送られている」で行う。
    # action は前の節で使っていない bow にして、bridge に届いた数を数えられるようにする。
    bows_before = bridge.snapshot().count("bow")
    con = sqlite3.connect(str(DB_PATH))
    try:
        stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        queued = []
        for _ in range(3):
            cur = con.execute(
                "INSERT INTO command_queue "
                "(transaction_id, action, action_label, source, status, created_at) "
                "VALUES (NULL, 'bow', 'お辞儀', 'smoke', 'pending', ?)",
                (stamp,),
            )
            queued.append(cur.lastrowid)
        con.commit()
    finally:
        con.close()

    status, stop = post_json("/control", {"action": "stop"})
    check(
        "POST /control stop が受理される（localhost は許可）",
        status == 200 and stop.get("ok") is True,
        "status=%s body=%r" % (status, stop),
    )

    def queue_states():
        c = sqlite3.connect(str(DB_PATH))
        try:
            marks = ",".join("?" * len(queued))
            return dict(c.execute(
                "SELECT id, status FROM command_queue WHERE id IN (%s)" % marks, queued
            ).fetchall())
        finally:
            c.close()

    check(
        "積んだ3件がどれも pending のまま残らない",
        wait_until(lambda: "pending" not in queue_states().values()),
        "状態 = %r" % (queue_states(),),
    )
    states = queue_states()
    cancelled = [i for i, s in states.items() if s == "cancelled"]
    sent = [i for i, s in states.items() if s == "done"]
    time.sleep(POLL_INTERVAL * 3)   # C が取り消し分を誤って送っていないか、少し待ってから数える
    bows_sent = bridge.snapshot().count("bow") - bows_before
    check(
        "停止で片付けた命令は done ではなく cancelled（%d件）で、flushed と一致する" % len(cancelled),
        set(states.values()) <= {"cancelled", "done"} and stop.get("flushed") == len(cancelled),
        "状態 = %r / flushed = %r" % (states, stop.get("flushed")),
    )
    check(
        "cancelled はロボットへ1件も送られていない（bridge が受けた bow = done の %d件だけ）"
        % len(sent),
        bows_sent == len(sent),
        "bridge が受けた bow = %d / done = %r / cancelled = %r" % (bows_sent, sent, cancelled),
    )

    _, everything = get_json("/commands", status="done")
    _, latest = get_json("/commands", status="done", limit=2)
    all_ids = [c["id"] for c in everything.get("commands", [])]
    latest_ids = [c["id"] for c in latest.get("commands", [])]
    check(
        "/commands?limit=2 は最新2件だけを id 昇順で返す（付けなければ従来どおり全件）",
        len(all_ids) > 2 and latest_ids == all_ids[-2:],
        "全件 = %r / limit=2 = %r" % (all_ids, latest_ids),
    )


def main():
    print("=" * 62, flush=True)
    print("ARGUS 結合スモークテスト  (PORT=%d, DB=%s)" % (PORT, DB_PATH.name), flush=True)
    print("実機・マイク・カメラ・OpenAI キーは不要。データ閉ループのみを検証する。", flush=True)
    print("=" * 62, flush=True)

    exit_code = 0
    try:
        run_checks()
    except SmokeFailure as failure:
        print("\n✗ 失敗したステップ: %s" % failure, flush=True)
        dump_backend_log()
        exit_code = 1
    except Exception:
        print("\n✗ スモークテスト自体が例外で落ちた:", flush=True)
        traceback.print_exc()
        dump_backend_log()
        exit_code = 1
    finally:
        stop_backend(globals().get("_PROC"), globals().get("_LOG_FILE"))
        removed = remove_temp_files()

    print("", flush=True)
    print("後片付け: B を停止し、一時ファイルを削除 (%s)" % (", ".join(removed) if removed else "なし"), flush=True)
    print("=" * 62, flush=True)
    if exit_code == 0:
        print("✓ ALL GREEN — 三モジュールのデータ閉ループは通っている。", flush=True)
    else:
        print("✗ FAILED — 上の ✗ を参照。", flush=True)
    print("=" * 62, flush=True)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
