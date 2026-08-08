# CliDeck Local Library Bridge

This Zotero 7–10 bootstrapped plugin exposes three loopback-only endpoints:

- `GET /clideck-bridge/status`
- `POST /clideck-bridge/attach`
- `POST /clideck-bridge/sync`

The sync endpoint creates or reuses a local collection, deduplicates papers by
CliDeck ID, DOI, arXiv ID, or exact title, creates missing Zotero items, and
links available PDFs. The attachment endpoints accept only files beneath the
directory recorded in
`%LOCALAPPDATA%\CliDeck\zotero-bridge.json`, requires the matching random token,
and calls Zotero's supported `Zotero.Attachments.linkFromFile` interface. It does
not download files, call Zotero Web API, upload attachments, or write
`zotero.sqlite` directly.

CliDeck builds a stable XPI from `manifest.json` and `bootstrap.js`. Zotero 9 no
longer registers add-ons merely copied into a profile, so the user confirms the
package once through **Tools → Plugins → gear menu → Install Add-on From File**.
CliDeck reports “installed” only after the add-on appears in Zotero's own add-on
registry, and reports “connected” only after the loopback status endpoint is
actually responding.
