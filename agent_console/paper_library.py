from __future__ import annotations

import io
import json
import re
import zipfile
from dataclasses import dataclass
from typing import Any, Iterable


KNOWLEDGE_SCHEMA = "clideck.paper-knowledge/v1"


@dataclass(frozen=True)
class KnowledgeExport:
    """A fully rendered, transport-agnostic paper-library export."""

    filename: str
    media_type: str
    content: bytes


class PaperKnowledgeLibrary:
    """Turn normalized paper records into durable AI and citation assets.

    The interface deliberately accepts ordinary dictionaries so the Idea Scout
    adapter remains the only place that knows about the external SQLite schema.
    """

    def paper_status(self, paper: dict[str, Any]) -> dict[str, bool]:
        reports = paper.get("reports") if isinstance(paper.get("reports"), dict) else {}
        identifiers = self._identifiers(paper)
        metadata = bool(self._text(paper.get("title"))) and bool(
            paper.get("authors") or paper.get("year") or paper.get("venue") or identifiers
        )
        abstract = bool(self._text(paper.get("abstract")))
        fulltext = self._text(paper.get("fulltext_status")).lower() in {
            "available",
            "complete",
            "completed",
            "done",
            "ready",
            "success",
        } or bool(self._text(paper.get("fulltext_source_url")))
        analysis = self._text(paper.get("analysis_status")).lower() == "ready" or any(
            bool(value) for value in reports.values()
        )
        pdf_source = bool(self._text(paper.get("pdf_url")))
        traceable = bool(identifiers or self._text(paper.get("url")) or paper.get("provenance"))
        return {
            "metadata": metadata,
            "abstract": abstract,
            "pdf_source": pdf_source,
            "fulltext": fulltext,
            "analysis": analysis,
            "traceable": traceable,
            "ai_ready": bool(metadata and (abstract or analysis)),
            "zotero_ready": bool(metadata and traceable),
        }

    def summarize(self, library: dict[str, Any], papers: Iterable[dict[str, Any]]) -> dict[str, Any]:
        rows = list(papers)
        statuses = [self.paper_status(paper) for paper in rows]
        count = len(rows)
        coverage = {
            key: sum(1 for status in statuses if status[key])
            for key in (
                "metadata",
                "abstract",
                "pdf_source",
                "fulltext",
                "analysis",
                "traceable",
                "ai_ready",
                "zotero_ready",
            )
        }
        return {
            "schema": KNOWLEDGE_SCHEMA,
            "library_id": self._text(library.get("library_id")),
            "paper_count": count,
            "coverage": coverage,
            "formats": ["markdown", "csl-json", "bibtex", "bundle"],
            "bundle_contents": ["manifest", "ai_markdown", "csl_json", "bibtex"],
            "zotero": {
                "import_ready": coverage["zotero_ready"],
                "format": "BibTeX + CSL JSON",
                "live_sync": False,
            },
        }

    def export(
        self,
        library: dict[str, Any],
        papers: Iterable[dict[str, Any]],
        export_format: str,
        *,
        paper: dict[str, Any] | None = None,
    ) -> KnowledgeExport:
        rows = sorted(list(papers), key=lambda item: int(item.get("id") or 0))
        kind = self._text(export_format).lower().replace("_", "-")
        library_slug = self._safe_filename(library.get("library_id") or "paper-library")

        if kind in {"markdown", "md"}:
            if paper is None:
                raise ValueError("markdown export requires one paper")
            article_id = int(paper.get("id") or 0)
            return KnowledgeExport(
                filename=f"paper-{article_id}.md",
                media_type="text/markdown; charset=utf-8",
                content=self._markdown(library, paper).encode("utf-8"),
            )
        if kind in {"bibtex", "bib", "zotero"}:
            return KnowledgeExport(
                filename=f"{library_slug}.bib",
                media_type="application/x-bibtex; charset=utf-8",
                content=self._bibtex(rows).encode("utf-8"),
            )
        if kind in {"csl", "csl-json"}:
            return KnowledgeExport(
                filename=f"{library_slug}.csl.json",
                media_type="application/json; charset=utf-8",
                content=self._json_bytes([self._csl_item(item) for item in rows]),
            )
        if kind in {"manifest", "json"}:
            return KnowledgeExport(
                filename=f"{library_slug}.knowledge.json",
                media_type="application/json; charset=utf-8",
                content=self._json_bytes(self._manifest(library, rows)),
            )
        if kind in {"bundle", "zip"}:
            return KnowledgeExport(
                filename=f"{library_slug}-knowledge.zip",
                media_type="application/zip",
                content=self._bundle(library, rows),
            )
        raise ValueError(f"unsupported paper-library export format: {export_format}")

    def _bundle(self, library: dict[str, Any], papers: list[dict[str, Any]]) -> bytes:
        target = io.BytesIO()
        with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            archive.writestr("README.md", self._bundle_readme(library, papers))
            archive.writestr("manifest.json", self._json_bytes(self._manifest(library, papers)))
            archive.writestr("references.csl.json", self._json_bytes([self._csl_item(item) for item in papers]))
            archive.writestr("references.bib", self._bibtex(papers).encode("utf-8"))
            for item in papers:
                article_id = int(item.get("id") or 0)
                archive.writestr(f"papers/{article_id:04d}.md", self._markdown(library, item).encode("utf-8"))
        return target.getvalue()

    def _manifest(self, library: dict[str, Any], papers: list[dict[str, Any]]) -> dict[str, Any]:
        return {
            "schema": KNOWLEDGE_SCHEMA,
            "library": {
                "id": self._text(library.get("library_id")),
                "name": self._text(library.get("display_name")),
                "description": self._text(library.get("description")),
                "created_at": self._text(library.get("created_at")),
                "sources": [self._text(value) for value in library.get("sources", []) if self._text(value)],
            },
            "summary": self.summarize(library, papers),
            "papers": [
                {
                    "id": int(item.get("id") or 0),
                    "title": self._text(item.get("title")),
                    "authors": self._authors(item),
                    "year": item.get("year"),
                    "identifiers": self._identifiers(item),
                    "source_url": self._text(item.get("url")),
                    "pdf_url": self._text(item.get("pdf_url")),
                    "status": self.paper_status(item),
                    "assets": {
                        "markdown": f"papers/{int(item.get('id') or 0):04d}.md",
                        "csl_json": "references.csl.json",
                        "bibtex": "references.bib",
                    },
                }
                for item in papers
            ],
        }

    def _markdown(self, library: dict[str, Any], paper: dict[str, Any]) -> str:
        identifiers = self._identifiers(paper)
        frontmatter = {
            "schema": KNOWLEDGE_SCHEMA,
            "library_id": self._text(library.get("library_id")),
            "paper_id": int(paper.get("id") or 0),
            "title": self._text(paper.get("title")),
            "authors": self._authors(paper),
            "year": paper.get("year"),
            "venue": self._text(paper.get("venue")),
            "identifiers": identifiers,
            "source_url": self._text(paper.get("url")),
            "pdf_url": self._text(paper.get("pdf_url")),
            "priority": self._text(paper.get("priority")),
            "rank_score": paper.get("rank_score"),
        }
        lines = ["---"]
        lines.extend(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in frontmatter.items())
        lines.extend(["---", "", f"# {self._text(paper.get('title')) or 'Untitled paper'}", ""])

        citation = self._citation_line(paper)
        if citation:
            lines.extend([citation, ""])
        self._markdown_section(lines, "Abstract", paper.get("abstract"))
        self._markdown_section(lines, "Core idea", paper.get("idea_core"))
        self._markdown_section(lines, "Transferable mechanism", paper.get("transferable_mechanism"))
        self._markdown_section(lines, "Why it is in this library", paper.get("fit_reason"))
        self._markdown_section(lines, "Risks and limitations", paper.get("risk_or_limitation"))
        self._research_fields(lines, paper.get("research_fields"))
        self._fulltext_review(lines, paper.get("fulltext_review"))

        report = self._preferred_report(paper)
        if report:
            lines.extend(["## Full analysis", "", report.strip(), ""])

        lines.extend(["## Traceability", ""])
        trace_rows = [
            ("Landing page", paper.get("url")),
            ("PDF", paper.get("pdf_url")),
            ("Full-text source", paper.get("fulltext_source_url")),
            ("Provider", paper.get("source")),
            ("Discovery query", paper.get("source_query")),
            ("Discovery method", paper.get("discovery_method")),
        ]
        for label, value in trace_rows:
            text = self._text(value)
            if text:
                lines.append(f"- **{label}:** {text}")
        provenance = paper.get("provenance") if isinstance(paper.get("provenance"), list) else []
        if provenance:
            lines.extend(["", "### Discovery provenance", ""])
            for record in provenance:
                lines.append(f"- `{json.dumps(record, ensure_ascii=False, sort_keys=True)}`")
        lines.extend(["", f"_Generated from {KNOWLEDGE_SCHEMA}; source records remain unchanged._", ""])
        return "\n".join(lines)

    def _bibtex(self, papers: list[dict[str, Any]]) -> str:
        entries: list[str] = []
        used: set[str] = set()
        for paper in papers:
            key = self._citation_key(paper)
            base = key
            suffix = 2
            while key in used:
                key = f"{base}{suffix}"
                suffix += 1
            used.add(key)
            identifiers = self._identifiers(paper)
            fields: list[tuple[str, Any]] = [
                ("title", paper.get("title")),
                ("author", " and ".join(self._authors(paper))),
                ("year", self._year(paper.get("year"))),
                ("journal", paper.get("venue")),
                ("doi", identifiers.get("doi")),
                ("eprint", identifiers.get("arxiv")),
                ("archivePrefix", "arXiv" if identifiers.get("arxiv") else ""),
                ("url", paper.get("url")),
                ("abstract", paper.get("abstract")),
                ("keywords", ", ".join(topic.get("label", "") for topic in paper.get("topics", []) if isinstance(topic, dict))),
                ("note", f"Idea Scout rank {paper.get('rank_score')} · {paper.get('priority')}"),
            ]
            body = [f"@article{{{key},"]
            body.extend(
                f"  {name} = {{{self._bibtex_escape(value)}}},"
                for name, value in fields
                if self._text(value)
            )
            body.append("}")
            entries.append("\n".join(body))
        return "\n\n".join(entries) + ("\n" if entries else "")

    def _csl_item(self, paper: dict[str, Any]) -> dict[str, Any]:
        identifiers = self._identifiers(paper)
        item: dict[str, Any] = {
            "id": self._citation_key(paper),
            "type": "article-journal",
            "title": self._text(paper.get("title")),
            "author": [self._csl_author(value) for value in self._authors(paper)],
        }
        year = self._year(paper.get("year"))
        optional = {
            "abstract": self._text(paper.get("abstract")),
            "container-title": self._text(paper.get("venue")),
            "DOI": identifiers.get("doi", ""),
            "URL": self._text(paper.get("url")),
            "note": f"Idea Scout rank {paper.get('rank_score')} · {paper.get('priority')}",
        }
        item.update({key: value for key, value in optional.items() if self._text(value)})
        if year:
            item["issued"] = {"date-parts": [[int(year)]]}
        if identifiers.get("arxiv"):
            item["archive"] = "arXiv"
            item["archive_location"] = identifiers["arxiv"]
        return item

    def _bundle_readme(self, library: dict[str, Any], papers: list[dict[str, Any]]) -> str:
        summary = self.summarize(library, papers)
        return "\n".join(
            [
                f"# {self._text(library.get('display_name')) or 'Paper library'}",
                "",
                self._text(library.get("description")),
                "",
                "This local-first knowledge pack keeps citation metadata and AI-readable notes together.",
                "",
                f"- Papers: {summary['paper_count']}",
                f"- AI-ready records: {summary['coverage']['ai_ready']}",
                f"- Full-text records: {summary['coverage']['fulltext']}",
                f"- Deep-analysis records: {summary['coverage']['analysis']}",
                "- `papers/`: one traceable Markdown record per paper",
                "- `references.bib`: Zotero/Better BibTeX compatible bibliography",
                "- `references.csl.json`: structured citation metadata",
                "- `manifest.json`: machine-readable asset and readiness index",
                "",
                "PDF binaries are referenced by URL and are not duplicated in this pack.",
                "",
            ]
        )

    def _research_fields(self, lines: list[str], value: Any) -> None:
        if not isinstance(value, dict) or not value:
            return
        labels = {
            "core_problem": "Core problem",
            "core_insight": "Core insight",
            "method_mechanism": "Method mechanism",
            "strongest_evidence": "Strongest evidence",
            "main_limitation": "Main limitation",
            "direction_relevance": "Direction relevance",
            "research_questions": "Research questions",
        }
        lines.extend(["## Structured research reading", ""])
        for key, item in value.items():
            if item in (None, "", [], {}):
                continue
            lines.extend([f"### {labels.get(key, key.replace('_', ' ').title())}", ""])
            lines.extend(self._markdown_value(item))
            lines.append("")

    def _fulltext_review(self, lines: list[str], value: Any) -> None:
        if not isinstance(value, dict) or not value:
            return
        lines.extend(["## Full-text review evidence", ""])
        for key, item in value.items():
            if item in (None, "", [], {}):
                continue
            lines.extend([f"### {key.replace('_', ' ').title()}", ""])
            lines.extend(self._markdown_value(item))
            lines.append("")

    def _markdown_section(self, lines: list[str], title: str, value: Any) -> None:
        text = self._text(value)
        if text:
            lines.extend([f"## {title}", "", text, ""])

    def _markdown_value(self, value: Any) -> list[str]:
        if isinstance(value, list):
            return [f"- {self._text(item)}" for item in value if self._text(item)]
        if isinstance(value, dict):
            return ["```json", json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True), "```"]
        return [self._text(value)]

    def _preferred_report(self, paper: dict[str, Any]) -> str:
        reports = paper.get("reports_markdown") if isinstance(paper.get("reports_markdown"), dict) else {}
        for key in ("paper_analysis_zh", "deep_analysis_zh", "paper_analysis_en", "deep_analysis_en"):
            if self._text(reports.get(key)):
                return self._text(reports[key])
        return ""

    def _citation_line(self, paper: dict[str, Any]) -> str:
        parts = []
        authors = self._authors(paper)
        if authors:
            parts.append(", ".join(authors))
        if self._year(paper.get("year")):
            parts.append(str(self._year(paper.get("year"))))
        if self._text(paper.get("venue")):
            parts.append(self._text(paper.get("venue")))
        return " · ".join(parts)

    def _identifiers(self, paper: dict[str, Any]) -> dict[str, str]:
        result: dict[str, str] = {}
        doi = self._normalize_doi(paper.get("doi"))
        arxiv = self._normalize_arxiv(paper.get("arxiv_id"))
        if doi:
            result["doi"] = doi
        if arxiv:
            result["arxiv"] = arxiv
        paper_id = self._text(paper.get("source_paper_id"))
        if paper_id:
            result["source"] = paper_id
        return result

    def _citation_key(self, paper: dict[str, Any]) -> str:
        authors = self._authors(paper)
        author = authors[0].split()[-1] if authors else "paper"
        author_token = "".join(re.findall(r"[a-z0-9]+", author.lower())) or "paper"
        year = self._year(paper.get("year")) or "nd"
        title_tokens = re.findall(r"[a-z0-9]+", self._text(paper.get("title")).lower())
        title = next((token for token in title_tokens if len(token) > 2), "work")
        return f"{author_token}{year}{title}{int(paper.get('id') or 0)}"

    @classmethod
    def _authors(cls, paper: dict[str, Any]) -> list[str]:
        values = paper.get("authors") if isinstance(paper.get("authors"), list) else []
        return [cls._text(value) for value in values if cls._text(value)]

    @classmethod
    def _csl_author(cls, value: str) -> dict[str, str]:
        name = cls._text(value)
        if not name or (not name.isascii() and " " not in name):
            return {"literal": name}
        if "," in name:
            family, given = (part.strip() for part in name.split(",", 1))
            return {"family": family, "given": given}
        parts = name.split()
        if len(parts) == 1:
            return {"literal": name}
        return {"family": parts[-1], "given": " ".join(parts[:-1])}

    @classmethod
    def _normalize_doi(cls, value: Any) -> str:
        text = cls._text(value)
        text = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", text, flags=re.IGNORECASE)
        return text.strip()

    @classmethod
    def _normalize_arxiv(cls, value: Any) -> str:
        text = cls._text(value)
        text = re.sub(r"^(?:arxiv:|https?://arxiv\.org/(?:abs|pdf)/)", "", text, flags=re.IGNORECASE)
        return text.removesuffix(".pdf").strip()

    @staticmethod
    def _year(value: Any) -> str:
        match = re.search(r"(?:19|20)\d{2}", str(value or ""))
        return match.group(0) if match else ""

    @classmethod
    def _bibtex_escape(cls, value: Any) -> str:
        text = cls._text(value)
        return text.replace("\\", r"\textbackslash{}") \
            .replace("{", r"\{").replace("}", r"\}") \
            .replace("&", r"\&").replace("%", r"\%").replace("#", r"\#")

    @staticmethod
    def _safe_filename(value: Any) -> str:
        cleaned = re.sub(r"[^A-Za-z0-9._-]+", "-", str(value or "")).strip("-._")
        return cleaned[:120] or "paper-library"

    @staticmethod
    def _json_bytes(value: Any) -> bytes:
        return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")

    @staticmethod
    def _text(value: Any) -> str:
        return str(value or "").strip()
