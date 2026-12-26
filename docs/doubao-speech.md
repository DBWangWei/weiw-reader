## 豆包语音 V3 接入备忘（供 Agent 使用）
- 在[火山引擎语音控制台](https://console.volcengine.com/speech/new/overview?projectName=default)按需开通识别和合成，确认资源 ID、计费方式及音色权限。
- 后端约定从环境变量 `DOUBAO_SPEECH_API_KEY` 读取语音 API Key。缺失时停止调用，禁止写入前端、仓库或日志。
- 每次请求设置 `X-Api-Key`、`X-Api-Request-Id`（新 UUID）和 `X-Api-Resource-Id`（见下）。
- [实时 ASR](https://docs.volcengine.com/docs/doubao-voice/large-model-streaming-automatic-speech-recognition-api-1?lang=zh) 用 `wss://openspeech.bytedance.com/api/v3/sauc/bigmodel_async`，2.0 小时版选 `volc.seedasr.sauc.duration`，按 V3 二进制协议发送 16 kHz 单声道 PCM16。
- [录音 ASR](https://docs.volcengine.com/docs/doubao-voice/recording-file-recognition-lite-http?lang=zh) 用 `POST https://openspeech.bytedance.com/api/v3/auc/bigmodel/recognize/flash`，选 `volc.bigasr.auc_turbo`，加 `X-Api-Sequence: -1`，传 `audio.url`（服务端可读的短期签名链接）和 `request.model_name=bigmodel`。
- [普通话 TTS](https://docs.volcengine.com/docs/doubao-voice/unidirectional-streaming-text-to-speech-http?lang=zh) 用 `POST https://openspeech.bytedance.com/api/v3/tts/unidirectional`，选 `seed-tts-2.0`。在 `req_params` 中设置 `text`、`speaker` 和 `audio_params`。
- 演示用 `zh_female_xiaohe_uranus_bigtts`、24 kHz PCM。逐块解码 Base64 `data` 后按序拼接，收到 `code=20000000` 才算完成。
- 首次验证用一句无敏感信息的短句做 TTS → ASR 回转测试。排错时记录状态码和 `X-Tt-Logid`。
