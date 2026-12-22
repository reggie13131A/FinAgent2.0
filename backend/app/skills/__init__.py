"""方法卡加载器：按当前问题加载一张主卡，特殊方法按需读取。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

SKILLS_DIR = Path(__file__).resolve().parent

PRICE_KEYWORDS = ("涨价", "提价", "调价", "价格", "售价", "报价", "涨价函", "利润", "收入", "毛利率")


@dataclass
class SkillCard:
    id: str
    version: str
    scope: str
    tools: list[str] = field(default_factory=list)
    output_type: str = "FindingBatch"
    body: str = ""

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "version": self.version,
            "scope": self.scope,
            "tools": list(self.tools),
            "output_type": self.output_type,
            "body": self.body,
        }


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    meta: dict[str, str] = {}
    body = text
    if text.startswith("---"):
        parts = text.split("---", 2)
        if len(parts) == 3:
            for line in parts[1].strip().splitlines():
                if ":" in line:
                    key, value = line.split(":", 1)
                    meta[key.strip()] = value.strip().strip('"')
            body = parts[2].lstrip("\n")
    return meta, body


def _parse_list(raw: str) -> list[str]:
    raw = raw.strip()
    if raw.startswith("[") and raw.endswith("]"):
        return [item.strip().strip('"') for item in raw[1:-1].split(",") if item.strip()]
    return [item.strip() for item in raw.split(",") if item.strip()]


def load_card(skill_id: str) -> SkillCard:
    path = SKILLS_DIR / f"{skill_id}.md"
    if not path.exists():
        raise FileNotFoundError(f"方法卡 {skill_id} 不存在")
    meta, body = _parse_frontmatter(path.read_text(encoding="utf-8"))
    return SkillCard(
        id=meta.get("id", skill_id),
        version=meta.get("version", "1.0"),
        scope=meta.get("scope", ""),
        tools=_parse_list(meta.get("tools", "")),
        output_type=meta.get("output_type", "FindingBatch"),
        body=body,
    )


def list_cards() -> list[dict]:
    cards = []
    for path in sorted(SKILLS_DIR.glob("*.md")):
        meta, _ = _parse_frontmatter(path.read_text(encoding="utf-8"))
        cards.append({"id": meta.get("id", path.stem), "version": meta.get("version", "1.0"), "scope": meta.get("scope", "")})
    return cards


def select_main_card(question: str, mode: str, chapters: list[str] | None = None, collect_only: bool = False) -> str:
    """按当前问题选择一张主卡。"""
    if collect_only:
        return "business"
    if mode == "coverage":
        first = (chapters or ["company"])[0]
        return {
            "company": "business",
            "thesis": "thesis",
            "financials": "financial",
            "risks": "challenge",
            "conclusion": "thesis",
        }.get(first, "business")
    if any(k in question for k in ("涨价", "提价", "调价", "售价", "报价")):
        return "price_transmission"
    if any(k in question for k in ("利润", "收入", "毛利率", "业绩")):
        return "price_transmission"
    return "thesis"
