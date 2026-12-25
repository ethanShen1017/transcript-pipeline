# 本地转写与翻译

这是独立编写的参考实现，支持语音文件、播客音频或文字稿，以及已导出的 YouTube 视频、音频和字幕。默认翻译为英文。运行过程中先保存完整原文，再分段翻译。

## 离线试跑

在项目目录下使用 Python 3.10 或更新版本运行以下命令。

```sh
python examples/make_demo.py
python pipeline.py examples/jobs.json --out runs/demo
python -m unittest discover -s tests -v
```

三个任务应全部成功。查看 `runs/demo/voice-demo/source.txt` 和 `en.txt`。示例只用两段合成音调、短字幕和固定词典验证流程，不具备真实语音识别能力。

## 处理自己的资料

参照[英文说明](README.md)创建 `batch.json`。文件路径相对清单目录解析。清单可以执行本地命令，请只使用经过检查的可信清单和适配器。请勿把原始音频、私有清单和输出目录提交到仓库。

- 已有文字稿时，填写 `transcript`，支持 UTF-8 的 TXT、SRT、VTT。首次运行优先读取已有文字稿，文件缺失才会选择 `media`。
- 识别真实音频需要准备本地语音模型和适配器。单声道、16 位、16 kHz 的 PCM WAV 可直接读取，其余格式通常需要 FFmpeg。
- `language` 表示源语言，`target` 默认是 `en`。英译中可设为 `"language":"en","target":"zh"`，并预先安装相应的 Argos 语言包。两种语言相同时会直接复制原文。
- 运行 `python pipeline.py batch.json --out runs/local --attempts 3 --timeout 300`。每个适配器调用最多尝试三次，每次超时 300 秒。

## 中断后恢复

留好输出目录，重新执行相同命令。单个任务失败后会继续处理队列中的其他任务。查看 `runs/local/<id>/status.json` 确认失败阶段和当前分段。只有状态为 `complete` 时才使用本次最终结果。

识别未完成时需要保留原音频，已成功的片段会复用。翻译失败时，完整原文会保留，即使移走音频也可以继续翻译。更换素材、模型、提示词或分段设置时请使用新的任务 ID。缓存包含明文，任务结束后按需清理。
