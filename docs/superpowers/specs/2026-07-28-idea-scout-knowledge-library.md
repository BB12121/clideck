# Idea Scout knowledge library

Date: 2026-07-28

## Product direction

Idea Scout should not end at a ranked search result. A completed search becomes a durable research shelf whose papers can be read by a person, cited through Zotero, and consumed by AI without losing provenance.

The first implementation introduces a local-first paper asset layer. It derives assets from the existing Idea Scout databases without altering them:

- one traceable Markdown record per paper;
- a machine-readable manifest with readiness and source links;
- CSL JSON and BibTeX for Zotero-compatible import;
- a single ZIP bundle containing all of the above.

The module interface is deliberately format-oriented. Callers ask for a summary or an export; SQLite column mapping, identifier normalization, citation keys, Markdown structure, and ZIP layout remain inside the module.

## Open-source landscape snapshot

The following projects were checked against their GitHub repositories and current documentation on 2026-07-28. Star counts are only an activity signal and will change.

| Project | Role worth borrowing | License | Activity snapshot | Integration decision |
|---|---|---|---|---|
| [Zotero](https://github.com/zotero/zotero) | Canonical personal bibliography, collections, annotations, attachments and Web API | Zotero source license; verify the repository `COPYING` before code reuse | ~14.8k stars, active main branch | Treat as the user's canonical citation shelf; use supported import/API surfaces, never write its SQLite database directly |
| [Better BibTeX](https://github.com/retorquere/zotero-better-bibtex) | Stable citation keys, BibTeX/BibLaTeX import/export and collection auto-export | MIT | ~7.0k stars, active | Emit conventional UTF-8 BibTeX now; later accept Zotero-native citation keys during sync |
| [Zotero MCP](https://github.com/54yyyu/zotero-mcp) | Local or Web library access, metadata/full text/annotations, hybrid local-read + Web-write model | MIT | ~4.5k stars, active | Reuse the hybrid architecture concept; do not couple the console to its MCP implementation |
| [Better Notes](https://github.com/windingwind/zotero-better-notes) | Two-way Zotero note ↔ Markdown sync and knowledge-fragment links | AGPL-3.0 | ~8.0k stars, active | Keep our Markdown stable enough to become a future note-sync adapter; avoid copying plugin code |
| [PaperQA2](https://github.com/Future-House/paper-qa) | Scientific-document RAG with contextual retrieval and grounded in-text citations | Apache-2.0 | ~8.9k stars, active | Best reference for a later evidence-aware question-answering layer |
| [Docling](https://github.com/docling-project/docling) | PDF layout, reading order, tables, formulas, OCR, Markdown and lossless JSON | MIT | ~63.9k stars, active | Preferred default parser adapter for AI-ready full text |
| [MinerU](https://github.com/opendatalab/MinerU) | High-accuracy Markdown/JSON conversion, hybrid/VLM engines and broad language support | MinerU Open Source License, based on Apache 2.0 | ~76.0k stars, active | Optional parser adapter for difficult PDFs; review its custom license before redistribution |
| [RAGFlow](https://github.com/infiniflow/ragflow) | Visual chunk inspection, grounded citations and configurable retrieval workflows | Apache-2.0 | ~86.2k stars, active | Too heavy to embed in phase one; useful as an optional external index target later |
| [Khoj](https://github.com/khoj-ai/khoj) | Self-hosted personal second brain across documents, agents and automations | AGPL-3.0 | ~36.1k stars, active | Product reference, not a dependency; CliDeck needs research-specific traceability rather than a general knowledge app |
| [RAG Assistant for Zotero](https://github.com/Quiet-Signals-Lab/RAG-Assistant-for-Zotero) | Zotero PDF indexing, hybrid BM25/vector retrieval, reranking and page-number attribution | Apache-2.0 | ~140 stars, active | Useful reference for local retrieval and page-level evidence UX |

## Architecture path

### Phase 1 — durable assets (implemented)

`PaperKnowledgeLibrary` is a deep module with two public operations: summarize readiness and export an asset format. Idea Scout is the adapter that normalizes its external SQLite records before crossing that seam.

Exports use schema `clideck.paper-knowledge/v1`. The ZIP layout is stable:

```text
README.md
manifest.json
references.bib
references.csl.json
papers/
  0001.md
  0002.md
```

### Phase 2 — full-text knowledge

Add two parser adapters behind one internal seam:

- Docling for the normal local path;
- MinerU for complex or failed documents.

Store page-aware structured text and content hashes. Chunking must retain paper ID, page span, section path and parser version so every generated answer can link back to evidence.

### Phase 3 — Zotero linkage

The first local-linkage slice is implemented. `LocalZoteroLibrary` hides two read adapters behind one interface:

- Zotero's Local API at `127.0.0.1:23119` while the desktop app is running;
- an immutable, read-only `zotero.sqlite` snapshot while it is closed.

Idea Scout papers are matched by normalized DOI, then arXiv ID, then exact normalized title. Matching records expose a safe `zotero://select/...` link, PDF/full-text readiness, and a missing-only BibTeX export. The implementation follows lessons from Zotero MCP, zotero-cli-cc and RAG Assistant for Zotero: serialize Local API access, never write SQLite, resolve managed attachments beneath `storage/<attachment-key>/`, and reuse `.zotero-ft-cache` before reparsing PDFs.

The second collection-write slice is also implemented. `ZoteroCollectionSync` has a deliberately small interface (`status` and `sync`) over a real external seam:

- `ZoteroWebApiTransport` is the production Web API adapter;
- the in-memory transport used by tests exercises the same interface.

Every sync first reads the remote catalog and returns a dry-run plan. The UI then asks for explicit confirmation before it can create or update anything. The implementation reuses an exact-name top-level collection, matches remote papers by DOI/arXiv/title, adds existing remote items to the collection, creates only missing items in Zotero-sized batches of 50, and returns partial-failure details. A paper found locally but not yet in the Web library is deliberately deferred until Zotero cloud sync catches up, preventing a local/cloud duplicate.

PDF source linkage is included in the same preview-and-confirm transaction. For every paper with a valid HTTP(S) `pdf_url`, the sync creates a child Zotero attachment with `linkMode: linked_url`, `contentType: application/pdf`, and the resolved parent item key. Existing attachments are deduplicated by parent key plus normalized URL, new parent keys are taken from Zotero's batch response, and attachment writes retain Zotero's 50-item batch limit. The report separates source coverage, already-linked PDFs, planned links, deferred links, missing sources, successful links, and failures. These are direct PDF entry points rather than uploaded files: they do not consume Zotero Storage and require network access when opened.

Personal-library writes are normally configured from the Idea Scout “馆藏通行证” panel. The backend validates the credentials against Zotero before saving. It returns only status and the numeric library ID; the API key is never returned to the browser. On Windows the key is encrypted with current-user DPAPI and stored beneath `%LOCALAPPDATA%\CliDeck`; other platforms use a permission-restricted local settings file.

Server-side environment variables remain available for headless deployments and override local settings:

```text
CLIDECK_ZOTERO_USER_ID=<numeric-user-id>
CLIDECK_ZOTERO_API_KEY=<write-enabled-key>
```

Group libraries can instead set `CLIDECK_ZOTERO_LIBRARY_TYPE=group` and `CLIDECK_ZOTERO_LIBRARY_ID=<group-id>`. Credentials never appear in workspace responses or browser storage. Local reads and Web API writes remain deliberately separate, following Zotero MCP and zotero-cli-cc's hybrid model.

Downloaded local-file attachments, notes, stable Better BibTeX citation keys and explicit field-level conflict resolution remain later increments. True offline PDFs should be downloaded into a user-controlled directory and registered as Zotero `linked_file` attachments through a small Zotero plugin/bridge using supported Zotero internals. The console must never mutate Zotero's SQLite database directly.

Zotero's built-in Connector endpoints (`/connector/saveItems` followed by `/connector/saveAttachment`) were evaluated for the offline increment. They create managed `imported_file` attachments through `Zotero.Attachments.importFromNetworkStream`, which can participate in Zotero file sync and therefore do not by themselves satisfy the zero-cloud-storage requirement. ZotMoov demonstrates the appropriate local model by moving managed attachments into a user-selected directory and replacing them with linked-file attachments. CliDeck should follow the same boundary directly: its backend owns bounded PDF downloading into a user-controlled folder, while a token-protected loopback Zotero plugin bridge calls the supported `Zotero.Attachments.linkFromFile` API for the matched parent item. This preserves Zotero's built-in PDF reader and annotations without uploading the binary or writing SQLite.

### Phase 4 — research retrieval

Start with local lexical/hybrid search and add embeddings as an index adapter. The answer interface should follow PaperQA2 and RAG Assistant's strongest property: every claim returns paper, section and page-level evidence. RAGFlow remains an optional external target rather than a required runtime.

## Non-goals for the first phase

- No automatic upload of papers or private notes to a cloud service.
- No background embedding/model download.
- No Zotero credentials required for local reading, matching or BibTeX/CSL export; Web API credentials are optional and used only for an explicitly confirmed collection sync.
- No modification of the independently maintained `D:\research-idea-scout` project.
- No replacement of the current search, constellation, citation-map or full-text-analysis features.
