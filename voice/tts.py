# tts.py —— C の音声合成。サーバーの VOICEVOX で合成し、PC は再生だけする。
#
#   export ARGUS_VOICEVOX_SSH=<ssh の接続名>
#   python3 tts.py --prepare       # 展示の前に1回。定型文を保存しておくと通信なしで鳴る
#   python3 tts.py "こんにちは"      # 試し再生（1文ごとの合成時間も出る）
#
# サーバーは 2 コアで、合成に読み上げと同じくらいの時間がかかる（2026-12 実測：
# 1.9 秒の文で 2.5 秒）。そのため1文ずつ合成し、再生中に次の文を用意する。
# つながらないときは Mac の say で読み、それも無ければ文字だけ出す。
#
# 手元の VOICEVOX を使うなら ARGUS_VOICEVOX_SSH を外す（ARGUS_VOICEVOX_URL の既定は 127.0.0.1:50021）。
# 展示物に「VOICEVOX:ずんだもん」の表示が必要（利用規約）。

import atexit
import hashlib
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

import requests

SPEAKER = int(os.environ.get("ARGUS_VOICEVOX_SPEAKER", "3"))
CREDIT = "VOICEVOX:ずんだもん" if SPEAKER == 3 else f"VOICEVOX（speaker={SPEAKER}）"
SPEED = 1.1
CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "voice_cache")
CONNECT_TIMEOUT = 2
SYNTH_TIMEOUT = 15
RETRY_AFTER = 20         # 失敗後この秒数は VOICEVOX を試さず、すぐ予備の声にする

# サーバー上の VOICEVOX コンテナの IP を調べる。ポートを公開していないため、トンネルの行き先に使う
_FIND_CONTAINER = (
    "docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "
    "$(docker ps --format '{{.Names}}' | grep -i voicevox | head -1)"
)


def split_sentences(text):
    parts = re.findall(r"[^。！？!?\n]+[。！？!?]*", text)
    return [p.strip() for p in parts if re.search(r"\w", p)]


def _play_file(path):
    # 音声デバイスの無い環境でも import できるよう、使うときに読み込む
    import sounddevice as sd
    import soundfile as sf
    data, fs = sf.read(path)
    sd.play(data, fs)
    sd.wait()


def _say(text):
    if sys.platform != "darwin" or not shutil.which("say"):
        return False
    return subprocess.run(["say", "-v", "Kyoko", text]).returncode == 0


class Voice:
    def __init__(self, url=None, ssh_host=None, cache_dir=CACHE_DIR, play=_play_file, say=_say):
        self.url = (url or os.environ.get("ARGUS_VOICEVOX_URL") or "http://127.0.0.1:50021").rstrip("/")
        self.ssh_host = ssh_host if ssh_host is not None else os.environ.get("ARGUS_VOICEVOX_SSH", "")
        self.cache_dir = cache_dir
        self.play, self.say = play, say
        self.http = requests.Session()
        self.tunnel = None
        self.down_until = 0.0
        os.makedirs(cache_dir, exist_ok=True)

    # ───────── SSH トンネル ─────────
    def _ensure_tunnel(self):
        if not self.ssh_host or (self.tunnel and self.tunnel.poll() is None):
            return
        ssh = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5"]
        found = subprocess.run(ssh + [self.ssh_host, _FIND_CONTAINER],
                               capture_output=True, text=True, timeout=12, stdin=subprocess.DEVNULL)
        ips = found.stdout.split()
        if not ips:
            raise RuntimeError("サーバーの VOICEVOX が見つからない: " + found.stderr.strip()[:200])
        with socket.socket() as s:         # 空いているポートを借りる（手元の VOICEVOX と衝突させない）
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.tunnel = subprocess.Popen(
            ssh + ["-N", "-o", "ExitOnForwardFailure=yes", "-o", "ServerAliveInterval=5",
                   "-o", "ServerAliveCountMax=2", "-L", f"127.0.0.1:{port}:{ips[0]}:50021", self.ssh_host],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.url = f"http://127.0.0.1:{port}"
        for _ in range(50):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                return
            except OSError:
                if self.tunnel.poll() is not None:
                    break
                time.sleep(0.1)
        self.close()
        raise RuntimeError("SSH トンネルを張れない")

    def close(self):
        if self.tunnel and self.tunnel.poll() is None:
            self.tunnel.terminate()
        self.tunnel = None

    # ───────── 合成 ─────────
    def _path(self, text):
        key = hashlib.md5(f"{text}|{SPEAKER}|{SPEED}".encode()).hexdigest()
        return os.path.join(self.cache_dir, key + ".wav")

    def synthesize(self, text):
        """wav のパスを返す。保存済みなら通信しない。失敗したら例外。"""
        path = self._path(text)
        if os.path.exists(path):
            return path
        if time.monotonic() < self.down_until:
            raise RuntimeError("VOICEVOX は休止中（少し待ってから再試行する）")
        try:
            self._ensure_tunnel()
            timeout = (CONNECT_TIMEOUT, SYNTH_TIMEOUT)
            q = self.http.post(f"{self.url}/audio_query",
                               params={"text": text, "speaker": SPEAKER}, timeout=timeout)
            q.raise_for_status()
            query = q.json()
            query["speedScale"] = SPEED
            r = self.http.post(f"{self.url}/synthesis", params={"speaker": SPEAKER},
                               json=query, timeout=timeout)
            r.raise_for_status()
        except Exception:
            self.down_until = time.monotonic() + RETRY_AFTER
            raise
        tmp = path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(r.content)
        os.replace(tmp, path)              # 書きかけの wav を再生しないよう、書き終えてから名前を付ける
        return path

    # ───────── 発話 ─────────
    def speak(self, text):
        """text を喋り終えるまで待つ。音が出せなくても例外は投げない。"""
        sentences = split_sentences(text)
        ready = queue.Queue()

        def produce():      # 再生中に次の文を合成しておく
            for s in sentences:
                try:
                    ready.put((s, self.synthesize(s)))
                except Exception as e:
                    print("[tts] VOICEVOX を使えない:", e)
                    ready.put((s, None))
            ready.put(None)

        threading.Thread(target=produce, daemon=True).start()
        while (item := ready.get()) is not None:
            sentence, path = item
            try:
                if path:
                    self.play(path)
                elif not self.say(sentence):
                    print("[tts] 音声なし（文字だけ）:", sentence)
            except Exception as e:
                print("[tts] 再生できない:", e)

    def prepare(self, phrases):
        done = 0
        for phrase in phrases:
            for s in split_sentences(phrase):
                try:
                    self.synthesize(s)
                    done += 1
                except Exception as e:
                    print(f"[tts] 準備できない「{s}」:", e)
        return done


if __name__ == "__main__":
    from phrases import ALL_PHRASES
    voice = Voice()
    atexit.register(voice.close)
    if sys.argv[1:] == ["--prepare"]:
        total = sum(len(split_sentences(p)) for p in ALL_PHRASES)
        done = voice.prepare(ALL_PHRASES)
        print(f"定型文 {done}/{total} 件を保存した → {voice.cache_dir}")
        sys.exit(0 if done == total else 1)
    text = " ".join(sys.argv[1:]) or "こんにちは。ARGUSです。"
    for s in split_sentences(text):
        t = time.perf_counter()
        voice.synthesize(s)
        print(f"{time.perf_counter() - t:.2f} 秒  {s}")
    voice.speak(text)
