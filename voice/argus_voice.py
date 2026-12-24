import atexit
import os
import threading
import requests
from datetime import datetime
from openai import OpenAI
from robot_bridge import MockBridge, FreenoveBridge
from paid_poller import poll_paid_commands, report_battery_loop, B_URL
from phrases import ACTION_REPLIES, ACTION_DEFAULT, NETWORK_ERROR
from tts import CREDIT, Voice
import sounddevice as sd
import soundfile as sf
import numpy as np

STT_MODEL = os.environ.get("ARGUS_STT_MODEL", "gpt-transcribe")
LLM_MODEL = os.environ.get("ARGUS_LLM_MODEL", "gpt-6-luna")

# 既定の待ち時間は10分。会場の回線が詰まると固まって見えるので短くする
client = OpenAI(timeout=15, max_retries=1)
voice = Voice()
atexit.register(voice.close)
# 実機（Pi）に繋ぐときは環境変数だけで切り替える。コードの編集は不要。
#   ARGUS_ROBOT_HOST=192.168.0.50 python3 argus_voice.py
# 未設定なら MockBridge（ログ出力のみ）で、実機なしでも通しで動く。
ROBOT_HOST = os.environ.get("ARGUS_ROBOT_HOST")
bridge = FreenoveBridge(ROBOT_HOST) if ROBOT_HOST else MockBridge()
print("🦿 bridge =", "FreenoveBridge(%s)" % ROBOT_HOST if ROBOT_HOST else "MockBridge（実機なし）")

SAMPLE_RATE = 16000

SYSTEM_PROMPT = """あなたは「ARGUS（アーガス）」という6脚の相棒ロボットです。
- 一人称は「ARGUS」。簡潔に、少しメカっぽく、フレンドリーに話す。
- 返事は1〜2文の短さ。長く喋らない。1文目は10文字以内（声が出るまでの待ち時間が文の長さで決まる）。
- 日本語で答える。
- カメラとYOLOによる物体検出を持っている。「参考：」で渡される検出結果が
  いま見えているもの。視覚が無いとは絶対に言わない。
- 移動を実行するのは別の仕組み（歩行ブリッジ）で、この返答からは動けない。
  だから「移動します」「前進します」のように動いたふりを絶対にしない。
  移動を頼まれたと思ったら、聞き取れなかったのでもう一度言ってほしい、と返す。"""

# キーワード → 動作。これらの語を聞き取ったら対応する動作を発火させる。
def detect_intent(text):
    # 「前に行って」「前にいて」（STT の揺れ）も前進として拾う。ここを外すと
    # 動作は発火しないのに LLM が「移動します」と答えてしまう（下の SYSTEM_PROMPT 参照）。
    if any(w in text for w in ["前進", "進んで", "すすめ",
                               "前に行", "前へ行", "前に出", "前にいて"]):
        return "forward"
    if any(w in text for w in ["後退", "後ろ", "下がっ", "バック"]):
        return "back"
    if "左" in text:
        return "turn_left"
    if "右" in text:
        return "turn_right"
    if any(w in text for w in ["止ま", "停止", "ストップ", "停"]):
        return "stop"
    return None

# 「何が見えているか」を尋ねているかどうかを判定する
def is_vision_question(text):
    # 「見える」だけだと「何が見えますか？」が漏れる。活用形を穴埋めするのは
    # きりが無いので語幹「見え」で拾う。取りこぼしても下の else で検出結果を
    # 渡すので、ARGUS が「視覚センサーが無い」と答えることはない。
    keywords = ["見え", "みえ", "映って", "写って",
                "周り", "周囲",
                "what do you see", "what can you see"]
    return any(k in text for k in keywords)

# 何秒前までの検出を「今見えているもの」と呼ぶか
DETECTION_FRESH_SEC = 10


def _age_sec(created_at):
    """検出時刻（B の isoformat 文字列）から経過秒を返す。読めなければ None。"""
    try:
        return (datetime.now() - datetime.fromisoformat(created_at)).total_seconds()
    except (TypeError, ValueError):
        return None


# B から最新の検出結果を読み取り、一文にまとめて LLM の参考にする
def get_detections():
    try:
        # ── 統合時の変更点 ──
        # B の /events は {"ok": true, "events": [...]} を返す（偽サーバーは裸のリストだった）。
        # どちらの形でも動くよう吸収する。
        payload = requests.get(f"{B_URL}/events?limit=5", timeout=3).json()
        if isinstance(payload, dict):
            events = payload.get("events", [])
        else:
            events = payload
        if not events:
            return "今は特に何も検出していません。"

        # /events は新しい順。A は1フレームにつき1件しか上げないので、並んでいる
        # 複数件は「複数の対象」ではなく同じ対象の連続スナップショット。件数を
        # そのまま渡すと LLM が「3人います」と誤答するため、最新の1件だけ渡す。
        latest = events[0]
        age = _age_sec(latest.get("created_at"))
        if age is not None and age > DETECTION_FRESH_SEC:
            return f"今は何も見えていません（最後の検出は約{int(age)}秒前）。"

        # ミッション報告は type が "mission_person" になる。そのまま渡すと
        # ARGUS が「mission_person が見えます」と喋るので接頭辞を外す。
        nom = latest.get("type", "").replace("mission_", "")
        return f"今見えているもの: {nom}（信頼度{latest.get('confidence', '?')}）"
    except Exception as e:
        print("[events]", e)
        return "検出データが取得できませんでした。"

def record(filename="input.wav"):
    """録音して filename に保存。取り消された場合は False を返す。"""
    input("\n▶ Enter を押して録音開始...")            # 1回目の Enter で録音スタート
    print("● 録音中... 話し終わったら Enter / 言い間違えたら r+Enter で取り消し")
    frames = []
    # マイク入力をコールバックで frames にためていく。長さは話者が Enter を押すまで可変
    stream = sd.InputStream(
        samplerate=SAMPLE_RATE, channels=1,
        callback=lambda indata, n, t, status: frames.append(indata.copy()),
    )
    with stream:
        cmd = input()                                  # 2回目の入力で録音停止。'r' なら取り消し
    if cmd.strip().lower() == "r":
        print("↺ 取り消しました。もう一度どうぞ")
        return False
    if not frames:
        sf.write(filename, np.zeros(1, dtype="float32"), SAMPLE_RATE)
        return True
    audio = np.concatenate(frames, axis=0)
    sf.write(filename, audio, SAMPLE_RATE)
    return True

def transcribe(filename="input.wav"):
    with open(filename, "rb") as f:
        res = client.audio.transcriptions.create(
            model=STT_MODEL, file=f,
            # gpt-transcribe は language ではなく languages（複数形）で言語を指定する
            extra_body={"languages": ["ja"], "keywords": ["ARGUS", "アーガス"]},
        )
    return res.text

def ask_argus(user_text):
    res = client.chat.completions.create(
        model=LLM_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_text},
        ],
    )
    return res.choices[0].message.content

# ───────── メインループ（音声スレッド）─────────
def respond(user_text):
    """聞き取った文への返事を作る。動作指令なら歩行ブリッジも動かす。"""
    # 「右に何が見える？」のような質問は、先に動作判定へ落ちると右旋回に
    # なってしまう。質問かどうかを先に見る。
    if not is_vision_question(user_text):
        action = detect_intent(user_text)
        if action:
            # 動作指令の場合：歩行ブリッジを発火 + 即座に定型確認を返す（LLMは通さない）
            bridge.send(action)
            return ACTION_REPLIES.get(action, ACTION_DEFAULT)
    # 質問と通常の対話。どちらにも検出結果を添える。視覚質問の言い回しが
    # キーワードから漏れても、ARGUS が「何も見えない」と答えずに済む。
    return ask_argus(f"{user_text}\n\n（参考：{get_detections()}）")

def voice_loop():
    while True:
        if not record():   # 1回目Enterで録音開始→2回目Enterで停止。r+Enterでこの録音を破棄
            continue
        # 展示中に通信が切れても止まらないよう、失敗したら定型文で返して次の録音に戻る
        try:
            user_text = transcribe()
            print("🧑 あなた:", user_text)
            if not user_text.strip():
                print("（聞き取れませんでした）")
                continue
            reply = respond(user_text)
        except Exception as e:
            print("[voice]", e)
            reply = NETWORK_ERROR

        print("🤖 ARGUS:", reply)
        voice.speak(reply)

# ───────── 起動 ─────────
if __name__ == "__main__":
    print("=== ARGUS 音声対話 + チケット命令 起動。Ctrl+C で終了 ===")
    print("🔊 音声合成 =", CREDIT)

    # チケット命令のポーリングはバックグラウンドスレッドで実行（daemon=メインプログラム終了時に自動終了）
    paid_thread = threading.Thread(
        target=poll_paid_commands, args=(bridge,), daemon=True
    )
    paid_thread.start()

    # 電圧を B に報告する（公開ページのバッテリー表示用）。
    # ロボットの電圧を取れるのは 5002 を握っている C だけ。
    threading.Thread(target=report_battery_loop, args=(bridge,),
                     daemon=True).start()

    # 音声はメインスレッドで実行
    voice_loop()
