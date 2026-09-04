# Third-party notices

## BiliNote

CliDeck bundles the BiliNote backend source under
`agent_console/vendor/bilinote_backend/`. The snapshot is from
[`JefferyHcool/BiliNote`](https://github.com/JefferyHcool/BiliNote), commit
`b24b489027f7f447d91dc948b6dea2021c92370e`.

The original MIT license and copyright notice are preserved in
`agent_console/vendor/bilinote_backend/LICENSE`:

```text
Copyright (c) 2024 Jeffery Huang
```

CliDeck changes are limited to packaging and runtime path/process integration;
the BiliNote download, transcription, model, and note-generation
implementations remain upstream code.

## BiliBili/Douyin downloader dependencies

BiliNote includes downloader code derived from or referencing
[`Evil0ctal/Douyin_TikTok_Download_API`](https://github.com/Evil0ctal/Douyin_TikTok_Download_API).
Any applicable source headers and license files remain in the vendored source.
Downstream redistributors must comply with that project's license in addition
to BiliNote's MIT terms.

## Python and frontend dependencies

Runtime dependencies are listed in `requirements-bilinote.txt` and the
frontend `package.json`/lockfile. Each dependency retains its own license;
the CliDeck MIT license does not replace third-party dependency terms.
