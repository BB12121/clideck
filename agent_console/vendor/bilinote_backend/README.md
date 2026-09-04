# Bundled BiliNote backend

This directory is a source snapshot of the BiliNote backend used by CliDeck's
integrated video-notes module. It is launched as a separate local process and
keeps its mutable data outside this source tree.

The snapshot is taken from `JefferyHcool/BiliNote` at commit
`b24b489027f7f447d91dc948b6dea2021c92370e`. See the repository-level
`THIRD_PARTY_NOTICES.md` and this directory's `LICENSE` for attribution and
license terms.

Do not add `.env`, databases, downloaded media, model weights, logs, or other
runtime files here. CliDeck supplies runtime paths through the child process
environment.
