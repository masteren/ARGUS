# phrases.py —— C の定型文。argus_voice.py と tts.py --prepare が同じものを使う。

# 動作が確定したときの定型返事
ACTION_REPLIES = {
    "forward": "了解、前進します。",
    "back": "後退します。",
    "turn_left": "左に曲がります。",
    "turn_right": "右に曲がります。",
    "stop": "停止します。",
}
ACTION_DEFAULT = "了解。"

# 音声認識や LLM につながらなかったときの返事
NETWORK_ERROR = "すみません、通信の調子が悪いようです。もう一度お願いします。"

ALL_PHRASES = [*ACTION_REPLIES.values(), ACTION_DEFAULT, NETWORK_ERROR]
