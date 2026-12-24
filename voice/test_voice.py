# test_voice.py —— C の音声まわりのテスト。API キー・マイク・ネットワークは不要。
#   python3 -m unittest discover -s voice -p "test_*.py"
import json
import os
import sys
import tempfile
import threading
import types
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from phrases import ACTION_REPLIES, ALL_PHRASES, NETWORK_ERROR  # noqa: E402
from tts import Voice, split_sentences  # noqa: E402


class FakeVoicevox(BaseHTTPRequestHandler):
    def do_POST(self):
        self.server.paths.append(self.path.split("?")[0])
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.dumps({"speedScale": 1}).encode() if "audio_query" in self.path else b"WAV"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class VoiceTest(unittest.TestCase):
    def setUp(self):
        self.server = HTTPServer(("127.0.0.1", 0), FakeVoicevox)
        self.server.paths = []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        self.tmp = tempfile.TemporaryDirectory()
        self.played, self.said = [], []

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def voice(self, url):
        return Voice(url=url, ssh_host="", cache_dir=self.tmp.name,
                     play=self.played.append, say=lambda t: self.said.append(t) or True)

    def test_split(self):
        self.assertEqual(split_sentences("了解。人が見えます！何をする？"), ["了解。", "人が見えます！", "何をする？"])
        self.assertEqual(split_sentences("。\n "), [])

    def test_speaks_in_order_and_caches(self):
        v = self.voice(self.url)
        v.speak("一です。二です。")
        self.assertEqual(self.played, [v._path("一です。"), v._path("二です。")])
        n = len(self.server.paths)
        v.speak("一です。")
        self.assertEqual(len(self.server.paths), n)      # 2回目は通信しない

    def test_prepared_phrases_work_offline(self):
        self.assertGreater(self.voice(self.url).prepare(ALL_PHRASES), 0)
        offline = self.voice("http://127.0.0.1:1")
        for p in ALL_PHRASES:
            offline.speak(p)
        self.assertEqual(self.said, [])

    def test_falls_back_when_down(self):
        self.voice("http://127.0.0.1:1").speak("新しい文です。続きです。")
        self.assertEqual(self.said, ["新しい文です。", "続きです。"])

    def test_playback_error_does_not_raise(self):
        v = self.voice(self.url)
        v.play = mock.Mock(side_effect=RuntimeError("no device"))
        v.speak("一です。")


class RespondTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fakes = {n: types.ModuleType(n) for n in ("openai", "sounddevice", "soundfile", "numpy")}
        fakes["openai"].OpenAI = mock.Mock()
        with mock.patch.dict(sys.modules, fakes), mock.patch.dict(os.environ, {"ARGUS_ROBOT_HOST": ""}):
            import argus_voice
        cls.av = argus_voice

    def test_action_skips_llm(self):
        with mock.patch.object(self.av, "bridge") as b, mock.patch.object(self.av, "ask_argus") as llm:
            self.assertEqual(self.av.respond("前進して"), ACTION_REPLIES["forward"])
        b.send.assert_called_once_with("forward")
        llm.assert_not_called()

    def test_vision_question_does_not_move(self):
        with mock.patch.object(self.av, "bridge") as b, \
                mock.patch.object(self.av, "ask_argus", return_value="人が見えます。"), \
                mock.patch.object(self.av, "get_detections", return_value="人"):
            self.assertEqual(self.av.respond("右に何が見える？"), "人が見えます。")
        b.send.assert_not_called()

    def test_network_error_keeps_loop_alive(self):
        with mock.patch.object(self.av, "record", side_effect=[True, KeyboardInterrupt]), \
                mock.patch.object(self.av, "transcribe", side_effect=OSError("offline")), \
                mock.patch.object(self.av.voice, "speak") as speak:
            with self.assertRaises(KeyboardInterrupt):
                self.av.voice_loop()
        speak.assert_called_once_with(NETWORK_ERROR)


if __name__ == "__main__":
    unittest.main()
