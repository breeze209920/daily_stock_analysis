# -*- coding: utf-8 -*-
"""爬取结果增量导出：JSONL / CSV / manifest。

每抓到一页就立即落盘，长任务中途失败也不会丢掉已完成页面；结构化数据集与原始
数据集分开写，便于下游分别做全文检索和字段消费。
"""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import CrawlConfig
from .models import CrawlFailure, CrawlPage, CrawlStats, now_iso
from .urls import host_of

PAGES_CSV_FIELDS = [
    "url",
    "finalUrl",
    "depth",
    "taskKind",
    "statusCode",
    "engine",
    "contentType",
    "title",
    "pageType",
    "priority",
    "wordCount",
    "linkCount",
    "llmSource",
    "summary",
    "ok",
    "error",
]

LINKS_CSV_FIELDS = ["fromUrl", "toUrl", "anchor", "kind", "depth", "source"]


class RunWriter:
    def __init__(self, config: CrawlConfig) -> None:
        site = host_of(config.start_url) or "site"
        safe_site = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in site)[:50] or "site"
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        self.run_dir = config.output_path / f"{safe_site}_{stamp}"
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.pages_path = self.run_dir / "pages.jsonl"
        self.structured_path = self.run_dir / "structured.jsonl"
        self.pages_csv_path = self.run_dir / "pages.csv"
        self.links_csv_path = self.run_dir / "links.csv"
        self.manifest_path = self.run_dir / "manifest.json"

        self._pages_file = self.pages_path.open("w", encoding="utf-8", newline="\n")
        self._structured_file = self.structured_path.open("w", encoding="utf-8", newline="\n")
        self._pages_csv_file = self.pages_csv_path.open("w", encoding="utf-8", newline="")
        self._links_csv_file = self.links_csv_path.open("w", encoding="utf-8", newline="")
        self._pages_csv = csv.DictWriter(self._pages_csv_file, fieldnames=PAGES_CSV_FIELDS, extrasaction="ignore")
        self._links_csv = csv.DictWriter(self._links_csv_file, fieldnames=LINKS_CSV_FIELDS, extrasaction="ignore")
        self._pages_csv.writeheader()
        self._links_csv.writeheader()
        self.pages_written = 0
        self.links_written = 0
        self._closed = False

    def write_page(self, page: CrawlPage, *, inline_html: bool = True) -> None:
        raw = page.to_raw_dict(inline_html=inline_html)
        self._pages_file.write(json.dumps(raw, ensure_ascii=False) + "\n")
        self._structured_file.write(json.dumps(page.to_structured_dict(), ensure_ascii=False) + "\n")

        extract = page.extract
        llm = page.llm or {}
        structured = page.structured or {}
        self._pages_csv.writerow(
            {
                "url": page.url,
                "finalUrl": page.final_url,
                "depth": page.depth,
                "taskKind": page.task_kind,
                "statusCode": page.status_code,
                "engine": page.engine,
                "contentType": page.content_type,
                "title": (extract.title if extract else "")[:500],
                "pageType": (extract.priority.get("page_type") if extract else ""),
                "priority": (extract.priority.get("level") if extract else ""),
                "wordCount": (extract.word_count if extract else 0),
                "linkCount": (len(extract.links) if extract else 0),
                "llmSource": llm.get("source", ""),
                "summary": str(structured.get("summary") or "")[:1000],
                "ok": page.ok,
                "error": page.error or "",
            }
        )
        for link in page.links_out:
            self._links_csv.writerow(
                {
                    "fromUrl": page.url,
                    "toUrl": link.get("url", ""),
                    "anchor": str(link.get("anchor") or "")[:300],
                    "kind": link.get("kind", ""),
                    "depth": page.depth,
                    "source": link.get("source", ""),
                }
            )
            self.links_written += 1
        self.pages_written += 1

    def finalize(
        self,
        *,
        config: CrawlConfig,
        stats: CrawlStats,
        failures: List[CrawlFailure],
        extra: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        if self._closed:
            return self._manifest()
        stats.finished_at = stats.finished_at or now_iso()
        manifest = {
            "schemaVersion": 1,
            "generatedAt": now_iso(),
            "runDir": str(self.run_dir),
            "config": config.to_dict(),
            "stats": stats.to_dict(),
            "failures": [failure.to_dict() for failure in failures],
            "outputs": {
                "pages": str(self.pages_path),
                "structured": str(self.structured_path),
                "pagesCsv": str(self.pages_csv_path),
                "linksCsv": str(self.links_csv_path),
                "manifest": str(self.manifest_path),
            },
            "extra": extra or {},
        }
        self._close_files()
        self.manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return manifest

    def _close_files(self) -> None:
        if self._closed:
            return
        self._closed = True
        for handle in (
            self._pages_file,
            self._structured_file,
            self._pages_csv_file,
            self._links_csv_file,
        ):
            try:
                handle.close()
            except Exception:  # noqa: BLE001 - 关闭失败不阻断 manifest
                pass

    def _manifest(self) -> Dict[str, Any]:
        try:
            return json.loads(Path(self.manifest_path).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    def __enter__(self) -> "RunWriter":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:  # noqa: ANN001
        self._close_files()
