"""skills2.5 写作规范加载器：把券商基本面分析写作基准注入 LLM 写作上下文。

skills2.5 是「基本面分析」模块（公司深度 / 首次覆盖）的写作基准，取代 skills2.4。
目录含 ch0（全文约束）、ch1—ch5（对应章节约束）、版式与排版规范、溯源与交叉验证手册、
三表联动与 Shortcut 调用手册。

写作时按任务对应的章节注入四件套：
- ch0 全文约束（口径/时点/复算/归因三态/回环矩阵）
- 对应 chN 章节约束
- 版式与排版规范
- 溯源与交叉验证手册
"""
from __future__ import annotations

from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SKILLS25_DIR = PROJECT_ROOT / "skills2.5"

# 章节 → 对应写作约束文件（基本面分析 coverage 模式）
CHAPTER_FILES = {
    "company": "ch1-公司质地.md",
    "thesis": "ch2-投资逻辑.md",
    "financials": "ch3-财务估值.md",
    "risks": "ch4-风险因素.md",
    "conclusion": "ch5-核心结论.md",
}

# 任务 → 章节（与 use_cases.CHAPTER_TASK 对齐）
TASK_CHAPTER = {
    "T-BUSINESS": "company",
    "T-THESIS": "thesis",
    "T-FINANCIALS": "financials",
    "T-RISK": "risks",
    "T-CONCLUSION": "conclusion",
}

_COMMON_FILES = (
    "ch0-全局约束与口径管理.md",
    "版式与排版规范.md",
    "溯源与交叉验证手册.md",
)

_HEADER = (
    "以下是「基本面分析」模块必须严格遵循的 skills2.5 写作规范（v2.5 基准，取代 2.4）。"
    "这是写作规则，不是本次研究的材料或证据来源；其中出现的示例数值、示例公司、registry/sources 示例均为规范示意，"
    "严禁照抄示例数值当作真实数据，也不得据此编造证据 ID 或来源。真实数字只能来自本次授权的已准入证据。\n"
)

_cache: dict[str, str] = {}


def _read(name: str) -> str:
    if name not in _cache:
        path = SKILLS25_DIR / name
        _cache[name] = path.read_text(encoding="utf-8") if path.exists() else ""
    return _cache[name]


def available() -> bool:
    return (SKILLS25_DIR / "ch0-全局约束与口径管理.md").exists()


def chapter_for_task(task_id: str) -> str:
    return TASK_CHAPTER.get(task_id, "company")


def writing_context(task_id: str) -> str:
    """按任务返回 skills2.5 写作上下文（ch0 全文约束 + 对应章节约束 + 版式 + 溯源）。

    T-FACTS 没有独立章节，只注入 ch0 全文约束 + 版式 + 溯源（基期事实仍受 ch0 口径约束）。
    """
    parts: list[str] = []
    ch0 = _read("ch0-全局约束与口径管理.md")
    if ch0:
        parts.append("【skills2.5 · ch0 全文约束（口径/时点/复算/归因三态/回环）】\n" + ch0)
    chapter_name = CHAPTER_FILES.get(chapter_for_task(task_id))
    if chapter_name:
        chapter_body = _read(chapter_name)
        if chapter_body:
            parts.append(f"【skills2.5 · 本章约束（{chapter_for_task(task_id)}）】\n" + chapter_body)
    layout = _read("版式与排版规范.md")
    if layout:
        parts.append("【skills2.5 · 版式与排版规范】\n" + layout)
    trace = _read("溯源与交叉验证手册.md")
    if trace:
        parts.append("【skills2.5 · 溯源与交叉验证手册】\n" + trace)
    if not parts:
        return ""
    return _HEADER + "\n\n".join(parts)
