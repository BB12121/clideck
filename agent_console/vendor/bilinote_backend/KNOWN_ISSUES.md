# 已知问题与处理记录

## 2026-08-22：主环境 CUDA 检测成功但转写缺少 cuDNN

### 现象

BiliNote 后端使用 Anaconda `base` 环境运行。`ctranslate2` 可以检测到 RTX 4070，但首次实际执行 GPU 转写时失败，并提示：

```text
Could not locate cudnn_ops64_9.dll
Invalid handle. Cannot load symbol cudnnCreateTensorDescriptor
```

### 根因

主环境原本只有 CPU 版 PyTorch，且没有可被 CTranslate2 找到的 cuDNN 9 DLL。仅检测到 CUDA 设备并不代表 cuDNN 运行库已经可加载。

### 验证结果

临时加入 `egoper` 环境中的 CUDA/cuDNN DLL 路径后，251 秒音频使用 `faster-whisper base` 在 `cuda/float16` 下转写耗时约 6.68 秒，说明 GPU 转写链路正常。

### 当前处理

- `app/transcriber/whisper.py` 现在通过 CTranslate2 检测 CUDA，而不是依赖 CPU 版 PyTorch 的 CUDA 状态。
- 后端 `.env` 增加 `CUDNN_BIN_PATH`，启动时自动加入 DLL 搜索路径。
- 如果更换电脑或更换 Conda 环境，需要更新该路径，或在目标环境安装对应的 CUDA/cuDNN 运行库。
