"""Dynamic policy PDF indexer, scanned-annexure supplement, and BM25 retriever."""

from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from ridewise_assist.config import POLICIES_DIR


# Verified transcriptions of scanned/visual pages in the provided policy pack
# where pypdf text extraction alone cannot read embedded raster images.
# Kept in application code rather than modifying the original read-only PDFs.
SCANNED_VISUAL_SUPPLEMENTS: dict[tuple[str, int], dict[str, str]] = {
    ("03_Cancellation_and_Refund_Policy_v2.pdf", 2): {
        "section": "Annexure 1: Approved refund schedule (Version 2 - Scanned Copy)",
        "text": (
            "Annexure 1: Refund schedule (Version 2). Applies to bookings made on or after "
            "1 July 2026, 00:00 IST (2026-06-30 18:30:00 UTC). "
            "Cancellation before scheduled pickup -> Refund of rental charge: "
            "48 hours or more -> 100%; "
            "12 hours or more, but less than 48 hours -> 75%; "
            "2 hours or more, but less than 12 hours -> 25%; "
            "Less than 2 hours -> No refund (0%). "
            "Cancelled by RideWise: 100% refund in all cases. "
            "No-show: no refund. "
            "Approved: RideWise Policy Committee, 20 June 2026."
        ),
    },
    ("04_Late_Return_and_Damage_Penalty_Schedule.pdf", 3): {
        "section": "Annexure A: Tier benefits (Scanned Copy)",
        "text": (
            "Annexure A: Tier benefits. Late return grace period by customer tier: "
            "STANDARD -> None; "
            "SILVER -> None; "
            "GOLD -> 30 minutes (up to and including 30 min). "
            "A GOLD return up to 30 minutes late: no late fee. "
            "A GOLD return more than 30 minutes late: the full lateness is charged from the "
            "first minute, as for other tiers. "
            "Approved: RideWise Policy Committee, 15 December 2024."
        ),
    },
    ("05_EV_User_Guide_and_FAQ.pdf", 1): {
        "section": "Figure 1: How to charge a RideWise EV (Diagram)",
        "text": (
            "Figure 1 (How to charge a RideWise EV): "
            "Step 1: Park at a RideWise hub or approved charger. "
            "Step 2: Switch off the vehicle. "
            "Step 3: Connect the RideWise charging cable. "
            "Step 4: Wait for the green light on the dashboard. "
            "Step 5: Unplug and stow the cable under the seat."
        ),
    },
    ("05_EV_User_Guide_and_FAQ.pdf", 2): {
        "section": "Figure 2: Battery level at return and the charging fee (Diagram)",
        "text": (
            "Figure 2 (Battery level at return): "
            "RED (below 10%, 0% to 9%): ₹150 low-battery charging fee applies. "
            "AMBER (10% - 19%): no fee, but please charge before your next trip. "
            "GREEN (20% and above): ideal return level. "
            "Exactly 10% is not below 10%, so no fee is charged."
        ),
    },
}

STOPWORDS = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "be", "by", "for", "from", "has",
        "in", "is", "it", "of", "on", "or", "that", "the", "to", "was", "were",
        "will", "with", "this", "these", "those", "if", "when", "what", "how",
        "can", "does", "do", "any", "all",
    }
)


def _tokenize(text: str) -> list[str]:
    """Tokenize text into normalized lowercase search terms."""
    raw = re.findall(r"[a-z0-9]+", text.lower())
    return [tok for tok in raw if tok not in STOPWORDS and len(tok) > 1]


@dataclass(frozen=True)
class PolicyChunk:
    """A searchable policy section extracted from a RideWise PDF document."""

    chunk_id: str
    doc_id: str
    doc_title: str
    filename: str
    page: int
    section: str
    content: str
    has_visual_supplement: bool = False


class PolicyIndex:
    """In-memory BM25 index over dynamically loaded policy PDFs."""

    def __init__(self, policies_dir: Path = POLICIES_DIR) -> None:
        self.policies_dir = policies_dir
        self.chunks: list[PolicyChunk] = []
        self.documents: list[dict[str, Any]] = []
        self._doc_freqs: Counter[str] = Counter()
        self._chunk_tfs: list[Counter[str]] = []
        self._chunk_lens: list[int] = []
        self._avg_len: float = 1.0
        self.reload()

    def reload(self) -> None:
        """Scan policies_dir for PDFs, extract text + supplements, and rebuild BM25 index."""
        self.chunks.clear()
        self.documents.clear()

        if not self.policies_dir.exists():
            return

        pdf_files = sorted(self.policies_dir.glob("*.pdf"))
        for pdf_path in pdf_files:
            reader = PdfReader(str(pdf_path))
            first_page_text = (reader.pages[0].extract_text() or "").strip() if reader.pages else ""
            doc_id_match = re.search(r"(RW-POL-\d+(?:\s*·\s*v[\d.]+)?)", first_page_text)
            doc_id = doc_id_match.group(1) if doc_id_match else pdf_path.stem
            doc_title = pdf_path.stem.replace("_", " ")

            self.documents.append(
                {
                    "doc_id": doc_id,
                    "title": doc_title,
                    "filename": pdf_path.name,
                    "pages": len(reader.pages),
                }
            )

            for idx, page in enumerate(reader.pages, start=1):
                raw_text = (page.extract_text() or "").strip()
                cleaned_text = re.sub(r"\s+", " ", raw_text).strip()
                supplement = SCANNED_VISUAL_SUPPLEMENTS.get((pdf_path.name, idx))

                if cleaned_text:
                    # Split long pages into overlapping paragraph/section chunks (~900 chars)
                    parts = self._split_into_chunks(cleaned_text, max_chars=950, overlap=150)
                    for part_idx, part in enumerate(parts, start=1):
                        section_label = self._infer_section(part, idx, part_idx)
                        self.chunks.append(
                            PolicyChunk(
                                chunk_id=f"{pdf_path.stem}_p{idx}_{part_idx}",
                                doc_id=doc_id,
                                doc_title=doc_title,
                                filename=pdf_path.name,
                                page=idx,
                                section=section_label,
                                content=part,
                                has_visual_supplement=False,
                            )
                        )

                if supplement:
                    self.chunks.append(
                        PolicyChunk(
                            chunk_id=f"{pdf_path.stem}_p{idx}_visual",
                            doc_id=doc_id,
                            doc_title=doc_title,
                            filename=pdf_path.name,
                            page=idx,
                            section=supplement["section"],
                            content=supplement["text"],
                            has_visual_supplement=True,
                        )
                    )

        self._build_bm25()

    @staticmethod
    def _infer_section(text: str, page: int, part_idx: int) -> str:
        match = re.search(r"(\d+\.\s+[A-Z][A-Za-z0-9 ,&-]{2,45})", text)
        if match:
            return match.group(1).strip()
        return f"Page {page} (Section {part_idx})"

    @staticmethod
    def _split_into_chunks(text: str, max_chars: int = 950, overlap: int = 150) -> list[str]:
        if len(text) <= max_chars:
            return [text]
        chunks: list[str] = []
        start = 0
        while start < len(text):
            end = min(start + max_chars, len(text))
            if end < len(text):
                space_idx = text.rfind(" ", start + max_chars // 2, end)
                if space_idx > start:
                    end = space_idx
            chunks.append(text[start:end].strip())
            if end >= len(text):
                break
            start = max(end - overlap, start + 1)
        return chunks

    def _build_bm25(self) -> None:
        self._doc_freqs.clear()
        self._chunk_tfs.clear()
        self._chunk_lens.clear()

        for chunk in self.chunks:
            tokens = _tokenize(f"{chunk.doc_title} {chunk.section} {chunk.content}")
            tf = Counter(tokens)
            self._chunk_tfs.append(tf)
            self._chunk_lens.append(len(tokens))
            for term in tf.keys():
                self._doc_freqs[term] += 1

        total_len = sum(self._chunk_lens)
        self._avg_len = (total_len / len(self.chunks)) if self.chunks else 1.0

    def search(self, query: str, top_k: int = 5) -> list[dict[str, Any]]:
        """Return top-k policy chunks ranked by BM25 with domain keyword boosting."""
        if not self.chunks or not query.strip():
            return []

        q_tokens = _tokenize(query)
        if not q_tokens:
            return []

        n_docs = len(self.chunks)
        k1 = 1.5
        b = 0.75
        scored: list[tuple[float, int]] = []

        for idx, chunk in enumerate(self.chunks):
            tf = self._chunk_tfs[idx]
            dl = self._chunk_lens[idx]
            score = 0.0
            for term in q_tokens:
                if term not in tf:
                    continue
                df = self._doc_freqs[term]
                idf = math.log((n_docs - df + 0.5) / (df + 0.5) + 1.0)
                freq = tf[term]
                denom = freq + k1 * (1.0 - b + b * (dl / self._avg_len))
                score += idf * ((freq * (k1 + 1.0)) / denom)

            # Slight boost for visual/scanned annexures when query mentions tier, grace, v2, or battery
            if chunk.has_visual_supplement and any(
                kw in query.lower()
                for kw in ("gold", "silver", "grace", "tier", "v2", "july", "48", "12", "battery", "red", "amber", "charge")
            ):
                score *= 1.25

            if score > 0:
                scored.append((score, idx))

        scored.sort(key=lambda item: item[0], reverse=True)
        results: list[dict[str, Any]] = []
        for score, idx in scored[:top_k]:
            ch = self.chunks[idx]
            results.append(
                {
                    "chunk_id": ch.chunk_id,
                    "doc_id": ch.doc_id,
                    "filename": ch.filename,
                    "page": ch.page,
                    "section": ch.section,
                    "score": round(score, 3),
                    "has_visual_supplement": ch.has_visual_supplement,
                    "content": ch.content,
                }
            )
        return results
