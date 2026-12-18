"""Render results as JSON, a terminal summary, or a self-contained HTML report."""

from __future__ import annotations

import html
import json
from datetime import datetime
from typing import Any

from plagcheck import __version__
from plagcheck.engine import CheckResult, CrossResult
from plagcheck.matcher import Config, Passage
from plagcheck.normalize import Tokens

PALETTE = ["#d1495b", "#2e86ab", "#e09f3e", "#3a7d44", "#8e44ad", "#c2185b", "#00838f",
           "#6d4c41", "#5c6bc0", "#7cb342"]
LEVEL_TEXT = {
    "none": "No matching text or images were found in the sources checked.",
    "low": "A small amount of matching material. Usually common phrases or properly reused "
           "material.",
    "moderate": "A noticeable amount of matching material. Review the highlighted passages and "
                "images.",
    "high": "A large share of this document matches other sources. Review carefully.",
}
KIND_LABEL = {
    "text": {"exact": "identical", "near": "near-identical", "paraphrase": "lightly reworded",
             "rewrite": "rewritten sentences"},
    "code": {"exact": "identical code", "near": "lightly edited",
             "paraphrase": "renamed identifiers", "rewrite": "rewritten"},
}
KIND_TAG = {"text": {"exact": "exact", "near": "near", "paraphrase": "paraphrase",
                     "rewrite": "rewritten"},
            "code": {"exact": "exact", "near": "edited", "paraphrase": "renamed",
                     "rewrite": "rewritten"}}
VERDICT_COLOR = {"identical": "#b42318", "near-duplicate": "#c2410c", "transformed": "#a16207",
                 "partial copy": "#7c3aed"}


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%" if 0 < x < 0.1 else f"{x * 100:.0f}%"


def _chars(tokens: Tokens, start: int, end: int) -> tuple[int, int]:
    return tokens.spans[start][0], tokens.spans[end - 1][1]


def _snippet(tokens: Tokens, start: int, end: int) -> str:
    a, b = _chars(tokens, start, end)
    return tokens.text[a:b]


def _flags(r: CheckResult) -> list[str]:
    t = r.query.tokens
    out = list(r.query.doc.warnings)
    if t.zero_width_chars:
        out.append(f"{t.zero_width_chars} invisible zero-width characters were found inside words. "
                   "This is a known trick to defeat plagiarism checkers; they were ignored.")
    if t.homoglyph_chars:
        out.append(f"{t.homoglyph_chars} look-alike Cyrillic or Greek letters were found in Latin "
                   "text. This is a known trick to defeat plagiarism checkers; they were "
                   "read as the Latin letters they imitate.")
    return out


def _image_source_name(r: CheckResult, m) -> str:
    if 0 <= m.source_doc < len(r.image_docs):
        d = r.image_docs[m.source_doc]
        return d.name if d.kind == "image" else f"{d.name} ({m.source.item.origin or 'image'})"
    return m.source.name


# ---------------------------------------------------------------------- JSON


def _image_dict(r: CheckResult, m) -> dict[str, Any]:
    return {"image": m.query.name, "source_document": _image_source_name(r, m),
            "source_image": m.source.name, "score": round(m.score, 4), "verdict": m.verdict,
            "detail": m.detail, "hash_distance": round(m.hash_distance, 2),
            "keypoint_inliers": m.inliers, "image_area_matched": round(m.coverage_q, 4),
            "source_area_matched": round(m.coverage_s, 4)}


def check_to_dict(r: CheckResult, cfg: Config | None = None) -> dict[str, Any]:
    q = r.query
    return {
        "tool": f"plagcheck {__version__}",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "document": {"name": q.doc.name, "path": q.doc.path, "kind": q.doc.kind,
                     "pages": q.doc.pages, "unit": r.unit, "words": len(q.tokens),
                     "checked_words": r.eligible_words,
                     "excluded_words": len(q.tokens) - r.eligible_words,
                     "template_words": r.template_words, "images": len(r.query_images)},
        "overall": round(r.overall, 4),
        "similarity": round(r.similarity, 4),
        "image_similarity": round(r.image_similarity, 4),
        "level": r.level,
        "by_kind": {k: round(v, 4) for k, v in r.by_kind.items()},
        "sources_checked": r.sources_checked,
        "images_checked": r.images_checked,
        "flags": _flags(r),
        "settings": cfg.__dict__ if cfg else None,
        "sources": [
            {"rank": s.index + 1, "name": s.doc.name, "path": s.doc.path, "words": s.words,
             "share": round(s.share, 4), "overlap": round(s.overlap, 4),
             "source_coverage": round(s.source_coverage, 4), "passages": len(s.passages)}
            for s in r.sources
        ],
        "passages": [
            {"source_rank": p.source + 1, "kind": p.kind, "matched_words": p.matched_words,
             "document_chars": _chars(q.tokens, p.q_start, p.q_end),
             "source_chars": _chars(r.sources[p.source].tokens, p.s_start, p.s_end),
             "document_text": _snippet(q.tokens, p.q_start, p.q_end),
             "source_text": _snippet(r.sources[p.source].tokens, p.s_start, p.s_end)}
            for p in r.passages
        ],
        "images": [_image_dict(r, m) for m in r.images],
    }


def cross_to_dict(c: CrossResult) -> dict[str, Any]:
    return {
        "tool": f"plagcheck {__version__}",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "documents": [{"name": d.name, "path": d.path, "kind": d.kind, "words": w,
                       "images": c.images[i] if c.images else 0}
                      for i, (d, w) in enumerate(zip(c.docs, c.words, strict=True))],
        "shared_boilerplate_ngrams_ignored": c.shared_boilerplate_ngrams,
        "pairs": [
            {"a": c.docs[p.a].name, "b": c.docs[p.b].name, "similarity": round(p.similarity, 4),
             "text_similarity": round(p.text_similarity, 4),
             "a_matches_b": round(p.a_in_b, 4), "b_matches_a": round(p.b_in_a, 4),
             "passages": len(p.detail.passages),
             "image_matches": [{"a_image": m.query.name, "b_image": m.source.name,
                                "score": round(m.score, 4), "verdict": m.verdict,
                                "detail": m.detail} for m in p.images]}
            for p in c.pairs
        ],
    }


def to_json(data: dict[str, Any]) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


# ---------------------------------------------------------------------- terminal


def terminal_check(r: CheckResult, color: bool = True) -> str:
    def c(code: str, s: str) -> str:
        return f"\033[{code}m{s}\033[0m" if color else s

    level_color = {"none": "32", "low": "32", "moderate": "33", "high": "31"}[r.level]
    q = r.query
    head = c("1", f"  {q.doc.name}")
    if q.tokens.words:
        head += (f"   {len(q.tokens):,} {r.unit}, {r.eligible_words:,} checked, "
                 f"{r.sources_checked} source(s) compared")
    if r.query_images:
        head += f"   {len(r.query_images)} image(s), {r.images_checked} source image(s) compared"
    lines = ["", head, ""]
    score = r.overall
    lines.append("  Similarity  " + c("1;" + level_color, f"{_pct(score):>6}") + f"   ({r.level})")
    labels = KIND_LABEL[r.mode]
    if r.has_text:
        lines.append("  " + "   ".join(f"{labels[k]} {_pct(v)}" for k, v in r.by_kind.items()))
    if r.query_images:
        n = len(r.best_image_matches)
        lines.append(f"  images: {n} of {len(r.query_images)} found in sources")
    lines.append("")
    for f in _flags(r):
        lines.append(c("31", "  ! ") + f)
    if r.sources:
        lines.append(c("1", "  Sources"))
        for s in r.sources[:15]:
            bar = "#" * max(1, round(s.share * 30))
            lines.append(f"  {s.index + 1:>2}. {_pct(s.share):>6}  {c('36', bar):<30}  "
                         f"{s.doc.name}  ({len(s.passages)} passage(s))")
        if len(r.sources) > 15:
            lines.append(f"      ... and {len(r.sources) - 15} more")
        lines.append("")
        lines.append(c("1", "  Longest matching passages"))
        for p in sorted(r.passages, key=lambda p: -p.matched_words)[:5]:
            text = " ".join(_snippet(q.tokens, p.q_start, p.q_end).split())
            if len(text) > 150:
                text = text[:147] + "..."
            lines.append(f"  [{p.source + 1}] {KIND_TAG[r.mode][p.kind]:<10} {p.matched_words:>4} "
                         f"{r.unit}  " + c("2", f'"{text}"'))
    if r.images:
        lines.append("")
        lines.append(c("1", "  Matching images"))
        for m in r.images[:15]:
            lines.append(f"  {_pct(m.score):>6}  {m.verdict:<15} {m.query.name}  <->  "
                         f"{_image_source_name(r, m)}")
            lines.append(c("2", f"          {m.detail}"))
    lines.append("")
    return "\n".join(lines)


def terminal_cross(cr: CrossResult, color: bool = True, top: int = 20) -> str:
    def c(code: str, s: str) -> str:
        return f"\033[{code}m{s}\033[0m" if color else s

    lines = ["", c("1", f"  {len(cr.docs)} documents cross-checked"),
             f"  {cr.shared_boilerplate_ngrams} shared boilerplate phrases ignored", ""]
    if not cr.pairs:
        lines.append("  No pairs share matching passages or images.")
    for p in cr.pairs[:top]:
        col = "31" if p.similarity >= 0.4 else "33" if p.similarity >= 0.15 else "32"
        extra = f"   ({_pct(p.a_in_b)} / {_pct(p.b_in_a)})" if p.text_similarity else ""
        if p.images:
            extra += f"   {len(p.images)} matching image(s)"
        lines.append(f"  {c(col, f'{_pct(p.similarity):>6}')}  {cr.docs[p.a].name}  <->  "
                     f"{cr.docs[p.b].name}{extra}")
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------- HTML

_CSS = """
:root{--bg:#f7f7f5;--panel:#fff;--ink:#1c1f23;--muted:#62686f;--line:#e4e4e0;--ok:#2f7d4f;
--mid:#b7791f;--bad:#b42318;font-family:ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
@media (prefers-color-scheme:dark){:root{--bg:#121417;--panel:#1a1d21;--ink:#e7e9ec;--muted:#9aa1a9;--line:#2a2f35}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);line-height:1.55}
header{padding:22px 32px;border-bottom:1px solid var(--line);background:var(--panel)}
header h1{margin:0;font-size:20px;overflow-wrap:anywhere}header .meta{color:var(--muted);font-size:13px;margin-top:4px}
main{max-width:1280px;margin:0 auto;padding:24px 32px 60px}
.panel{background:var(--panel);border:1px solid var(--line);border-radius:12px}
.summary{display:grid;grid-template-columns:240px 1fr;gap:24px;padding:22px 24px}
@media (max-width:820px){.summary{grid-template-columns:1fr}main{padding:16px}}
.score{font-size:56px;font-weight:700;line-height:1;font-variant-numeric:tabular-nums}
.level{display:inline-block;margin-top:10px;padding:2px 12px;border-radius:99px;font-size:13px;font-weight:600;color:#fff}
.level.none,.level.low{background:var(--ok)}.level.moderate{background:var(--mid)}.level.high{background:var(--bad)}
.kv{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:12px 18px;font-size:14px}
.kv b{display:block;font-size:18px;font-variant-numeric:tabular-nums}.kv span{color:var(--muted);font-size:12px}
.stack{display:flex;height:10px;border-radius:99px;overflow:hidden;background:var(--line);margin:14px 0 6px}
.stack i{display:block}.legend{font-size:12px;color:var(--muted)}
.flags{margin-top:16px;padding:12px 16px;border-radius:10px;background:color-mix(in srgb,var(--bad) 10%,transparent);
border:1px solid color-mix(in srgb,var(--bad) 40%,transparent);font-size:14px}
.layout{display:grid;grid-template-columns:1fr 330px;gap:20px;margin-top:20px;align-items:start}
@media (max-width:980px){.layout{grid-template-columns:1fr}}
.doc{padding:26px 30px;white-space:pre-wrap;font-family:Georgia,"Times New Roman",serif;font-size:16px;overflow-wrap:anywhere}
.doc.code{font-family:ui-monospace,"Cascadia Code",Consolas,Menlo,monospace;font-size:13.5px;line-height:1.5;tab-size:4;overflow-wrap:normal;overflow-x:auto;white-space:pre}
.doc mark{color:inherit;border-radius:3px;padding:0 1px;cursor:pointer;background:color-mix(in srgb,var(--c) 22%,transparent);
border-bottom:2px solid var(--c)}.doc mark.rewrite{border-bottom-style:dotted;background:color-mix(in srgb,var(--c) 8%,transparent)}.doc mark.paraphrase{border-bottom-style:dashed;background:color-mix(in srgb,var(--c) 12%,transparent)}
.doc.code mark,.doc.code mark.paraphrase{border-bottom:0;border-radius:2px;background:color-mix(in srgb,var(--c) 20%,transparent)}
.doc .ex{color:var(--muted)}.doc mark.dim{background:transparent;border-bottom-color:transparent}
.sources{position:sticky;top:16px;padding:16px;max-height:calc(100vh - 32px);overflow:auto}
.sources h2,.passages h2{font-size:15px;margin:0 0 12px}
.src{display:grid;grid-template-columns:14px 1fr auto;gap:10px;align-items:center;padding:9px 8px;border-radius:8px;cursor:pointer}
.src:hover,.src.on{background:var(--bg)}.dot{width:12px;height:12px;border-radius:50%;background:var(--c)}
.src .name{font-size:14px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.src .sub{font-size:12px;color:var(--muted)}
.src .pct{font-weight:700;font-variant-numeric:tabular-nums}
.passages{margin-top:20px;padding:20px 24px}.pass{border-top:1px solid var(--line);padding:16px 0}
.pass .head{font-size:13px;color:var(--muted);margin-bottom:8px}.pass .cols{display:grid;grid-template-columns:1fr 1fr;gap:16px}
@media (max-width:820px){.pass .cols{grid-template-columns:1fr}}
.pass blockquote{margin:0;padding:10px 14px;border-left:3px solid var(--c);background:var(--bg);border-radius:0 8px 8px 0;font-size:14px;white-space:pre-wrap;overflow-wrap:anywhere}
.pass blockquote.code{font-family:ui-monospace,Consolas,Menlo,monospace;font-size:12.5px;overflow-x:auto;white-space:pre;overflow-wrap:normal}
.pass .lbl{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin-bottom:4px}
.tag{display:inline-block;font-size:11px;padding:1px 8px;border-radius:99px;border:1px solid var(--line);margin-right:6px}
.pass .head{display:flex;align-items:center;gap:4px;flex-wrap:wrap}
.nap{margin-left:auto;font:inherit;font-size:12px;padding:3px 10px;border-radius:99px;border:1px solid var(--line);background:var(--panel);color:var(--muted);cursor:pointer}
.nap:hover{color:var(--ink);border-color:var(--muted)}.nap.done{color:var(--ok);border-color:var(--ok);cursor:default}
.flash{animation:flash 1.2s}@keyframes flash{0%{outline:3px solid var(--c)}100%{outline:3px solid transparent}}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:9px 12px;border-bottom:1px solid var(--line)}
th{font-size:12px;color:var(--muted);text-transform:uppercase;letter-spacing:.04em}
.note{color:var(--muted);font-size:13px;margin-top:22px}
.heat td.cell{text-align:center;font-variant-numeric:tabular-nums;font-size:12px}
.imgs{margin-top:20px;padding:20px 24px}.imgs h2{font-size:15px;margin:0 0 4px}
.imatch{border-top:1px solid var(--line);padding:18px 0}.imatch .head{font-size:14px;margin-bottom:10px;display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.imatch .pair{display:grid;grid-template-columns:1fr 1fr;gap:16px}@media (max-width:820px){.imatch .pair{grid-template-columns:1fr}}
.fig{position:relative;display:inline-block;max-width:100%;line-height:0;border-radius:8px;overflow:hidden;border:1px solid var(--line);background:var(--bg)}
.fig img{display:block;max-width:100%;max-height:320px;height:auto}
.fig svg{position:absolute;inset:0;width:100%;height:100%}
.fig polygon{fill:rgba(124,58,237,.12);stroke:#7c3aed;stroke-width:3;vector-effect:non-scaling-stroke}
.verdict{color:#fff;font-size:12px;font-weight:600;padding:2px 10px;border-radius:99px}
.cap{font-size:12px;color:var(--muted);margin-top:6px;overflow-wrap:anywhere}
.ilbl{font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted);margin-bottom:6px}
.ithumbs{display:flex;flex-wrap:wrap;gap:10px;margin-top:10px}.ithumbs .fig img{max-height:110px}
"""

_JS = """
if (location.protocol.startsWith('http')) document.querySelectorAll('.nap').forEach(b=>{
  b.hidden=false;
  b.addEventListener('click',async()=>{
    if(b.classList.contains('done')) return;
    const f=new FormData(); f.append('text', b.dataset.t);
    const r=await fetch('/api/ignore',{method:'POST',body:f});
    if(r.ok){b.textContent='✓ Will be ignored in future checks'; b.classList.add('done');}
  });
});
document.querySelectorAll('.src').forEach(el=>el.addEventListener('click',()=>{
  const s=el.dataset.s, on=!el.classList.contains('on');
  document.querySelectorAll('.src').forEach(x=>x.classList.remove('on'));
  if(on) el.classList.add('on');
  document.querySelectorAll('.doc mark').forEach(m=>m.classList.toggle('dim', on && m.dataset.s!==s));
  if(on){const first=document.querySelector('.doc mark[data-s="'+s+'"]'); if(first) first.scrollIntoView({behavior:'smooth',block:'center'});}
}));
document.querySelectorAll('.doc mark').forEach(m=>m.addEventListener('click',()=>{
  const t=document.getElementById('p'+m.dataset.p); if(!t) return;
  t.scrollIntoView({behavior:'smooth',block:'center'}); t.classList.remove('flash'); void t.offsetWidth; t.classList.add('flash');
}));
"""


def _e(s: Any) -> str:
    return html.escape(str(s), quote=True)


def _page(title: str, body: str) -> str:
    return (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{_e(title)}</title><style>{_CSS}</style></head><body>{body}"
            f"<script>{_JS}</script></body></html>")


def _src_name(doc) -> str:
    """A source's name, linked when it came from the internet."""
    if doc.path.startswith(("http://", "https://")):
        return (f"<a href='{_e(doc.path)}' target='_blank' rel='noopener noreferrer' "
                f"style='color:inherit'>{_e(doc.name)} ↗</a>")
    return _e(doc.name)


def _color(i: int) -> str:
    return PALETTE[i % len(PALETTE)]


def _highlighted_text(r: CheckResult) -> str:
    """The document text with each matched word wrapped in a <mark> for its passage."""
    t = r.query.tokens
    passages = r.passages
    pid = [-1] * len(t)
    for k, p in sorted(enumerate(passages), key=lambda kp: -kp[1].matched_words):
        for i in range(p.q_start, p.q_end):
            if pid[i] == -1 and r.owner[i] == p.source:
                pid[i] = k

    labels = KIND_LABEL[r.mode]
    out: list[str] = []
    pos = 0
    open_key = None  # ("m", passage) or ("ex",) currently open

    def close():
        nonlocal open_key
        if open_key is not None:
            out.append("</mark>" if open_key[0] == "m" else "</span>")
            open_key = None

    for i, (a, b) in enumerate(t.spans):
        if r.owner[i] >= 0 and pid[i] >= 0:
            key = ("m", pid[i])
        elif r.owner[i] == -2:
            key = ("ex",)
        else:
            key = None
        if key != open_key:
            close()
            out.append(_e(t.text[pos:a]))
            if key is not None and key[0] == "m":
                p = passages[key[1]]
                out.append(f"<mark class='{p.kind}' style='--c:{_color(p.source)}' "
                           f"data-s='{p.source}' data-p='{key[1]}' "
                           f"title='Source {p.source + 1}: {_e(r.sources[p.source].doc.name)} "
                           f"({labels[p.kind]})'>")
            elif key is not None:
                out.append("<span class='ex' title='Excluded: quotation, bibliography or "
                           "template text'>")
            open_key = key
        else:
            out.append(_e(t.text[pos:a]))
        out.append(_e(t.text[a:b]))
        pos = b
    close()
    out.append(_e(t.text[pos:]))
    return "".join(out)


def _passage_blocks(r: CheckResult, passages: list[Passage], limit: int = 200) -> str:
    q = r.query.tokens
    code = " class='code'" if r.mode == "code" else ""
    blocks = []
    for k, p in enumerate(passages[:limit]):
        src = r.sources[p.source]
        blocks.append(
            f"<div class='pass' id='p{k}' style='--c:{_color(p.source)}'>"
            f"<div class='head'><span class='tag'>{KIND_TAG[r.mode][p.kind]}</span>"
            f"{p.matched_words} matching {r.unit} · source {p.source + 1}: "
            f"<b>{_src_name(src.doc)}</b><button class='nap' hidden "
            f"data-t='{_e(_snippet(q, p.q_start, p.q_end))}' title='Ignore this text in all future "
            f"checks (a common phrase, cited or permitted material)'>Not plagiarism</button></div>"
            f"<div class='cols'>"
            f"<div><div class='lbl'>This document</div><blockquote{code}>"
            f"{_e(_snippet(q, p.q_start, p.q_end))}</blockquote></div>"
            f"<div><div class='lbl'>Source</div><blockquote{code}>"
            f"{_e(_snippet(src.tokens, p.s_start, p.s_end))}</blockquote></div></div></div>"
        )
    if len(passages) > limit:
        blocks.append(f"<p class='note'>{len(passages) - limit} more passages not shown.</p>")
    return "".join(blocks)


def _figure(f, region: list[tuple[float, float]], show_region: bool) -> str:
    poly = ""
    if show_region and region:
        pts = " ".join(f"{x * 100:.2f},{y * 100:.2f}" for x, y in region)
        poly = (f"<svg viewBox='0 0 100 100' preserveAspectRatio='none'>"
                f"<polygon points='{pts}'/></svg>")
    return f"<div class='fig'><img src='{f.thumb_uri()}' alt='{_e(f.name)}'>{poly}</div>"


def _image_blocks(matches: list, name_of, limit: int = 60) -> str:
    out = []
    for m in matches[:limit]:
        partial = m.verdict == "partial copy"
        out.append(
            f"<div class='imatch'><div class='head'>"
            f"<span class='verdict' style='background:{VERDICT_COLOR.get(m.verdict, '#555')}'>"
            f"{_e(m.verdict)}</span><b>{_pct(m.score)}</b> confidence"
            f"<span class='legend'>{_e(m.detail)}</span></div><div class='pair'>"
            f"<div><div class='ilbl'>This document</div>"
            f"{_figure(m.query, m.region_q, partial)}<div class='cap'>{_e(m.query.name)} · "
            f"{m.query.width}×{m.query.height}</div></div>"
            f"<div><div class='ilbl'>Source</div>"
            f"{_figure(m.source, m.region_s, partial)}<div class='cap'>{_e(name_of(m))} · "
            f"{m.source.width}×{m.source.height}</div></div></div></div>"
        )
    if len(matches) > limit:
        out.append(f"<p class='note'>{len(matches) - limit} more image matches not shown.</p>")
    return "".join(out)


def _images_panel(r: CheckResult) -> str:
    if not r.query_images:
        return ""
    matched = {id(m.query) for m in r.images}
    unmatched = [f for f in r.query_images if id(f) not in matched]
    body = _image_blocks(r.images, lambda m: _image_source_name(r, m))
    if not r.images:
        body = (f"<p class='legend'>None of the {len(r.query_images)} image(s) were found among "
                f"{r.images_checked} source image(s).</p>")
    rest = ""
    if unmatched and r.images:
        rest = ("<div class='imatch'><div class='ilbl'>No match found for</div>"
                "<div class='ithumbs'>" + "".join(_figure(f, [], False) for f in unmatched[:40])
                + "</div></div>")
    elif unmatched:
        rest = ("<div class='ithumbs'>" + "".join(_figure(f, [], False) for f in unmatched[:40])
                + "</div>")
    return (f"<div class='panel imgs'><h2>Images</h2><p class='legend' style='margin:0 0 8px'>"
            f"{len(r.best_image_matches)} of {len(r.query_images)} image(s) found in the sources. "
            f"Edited copies (resized, recoloured, flipped, rotated, cropped or pasted into another "
            f"picture) are detected; a purple outline marks the region that matches.</p>"
            f"{body}{rest}</div>")


def _summary(r: CheckResult) -> str:
    q = r.query
    labels = KIND_LABEL[r.mode]
    colors = {"exact": "#b42318", "near": "#d97706", "paraphrase": "#7c3aed",
              "rewrite": "#0e7490"}
    flags = _flags(r)
    flag_html = ("<div class='flags'><b>Warnings</b><ul style='margin:6px 0 0'>"
                 + "".join(f"<li>{_e(f)}</li>" for f in flags) + "</ul></div>") if flags else ""
    tiles = []
    text_part = ""
    if q.tokens.words:
        u = r.unit
        tiles += [
            f"<div><b>{_pct(r.similarity)}</b><span>{'code' if r.mode == 'code' else 'text'} "
            f"similarity</span></div>",
            f"<div><b>{len(q.tokens):,}</b><span>{u} in document</span></div>",
            f"<div><b>{r.eligible_words:,}</b><span>{u} checked</span></div>",
        ]
        if r.mode == "text":
            tiles.append(f"<div><b>{len(q.tokens) - r.eligible_words:,}</b><span>excluded (quotes, "
                         f"references, template)</span></div>")
        tiles += [f"<div><b>{r.sources_checked}</b><span>sources compared</span></div>",
                  f"<div><b>{len(r.passages)}</b><span>matching passages</span></div>"]
        stack = "".join(f"<i style='width:{v * 100:.2f}%;background:{colors[k]}'></i>"
                        for k, v in r.by_kind.items())
        legend = " · ".join(f"<span style='color:{colors[k]}'>■</span> {labels[k]} {_pct(v)}"
                            for k, v in r.by_kind.items())
        text_part = f"<div class='stack'>{stack}</div><div class='legend'>{legend}</div>"
    if r.query_images:
        tiles += [f"<div><b>{len(r.best_image_matches)} / {len(r.query_images)}</b>"
                  f"<span>images found in sources</span></div>",
                  f"<div><b>{r.images_checked}</b><span>source images compared</span></div>"]
    label = "similarity index" if r.has_text else "image similarity"
    return (
        f"<div class='panel summary'><div><div class='score'>{_pct(r.overall)}</div>"
        f"<div class='legend'>{label}</div><span class='level {r.level}'>{r.level}</span>"
        f"</div><div><div class='kv'>{''.join(tiles)}</div>{text_part}"
        f"<p style='margin:12px 0 0;font-size:14px'>{_e(LEVEL_TEXT[r.level])}</p>{flag_html}</div></div>"
    )


def _where(r: CheckResult) -> str:
    n = sum(1 for s in r.sources if s.doc.path.startswith(("http://", "https://")))
    if getattr(r, "web_searched", False):
        cov = getattr(r, "coverage", None)
        scope = f" Searched: {', '.join(cov)}." if cov else ""
        gap = (" Websites were not searched, so text copied from a website would not be found."
               if cov is not None and "the whole web" not in cov else "")
        return (f"The internet was searched for this document ({r.web_pages} page(s) and papers "
                f"downloaded, {n} with matches).{scope}{gap} Everything else was processed "
                "locally.")
    return "Everything was processed locally; nothing left this computer."


def check_html(r: CheckResult) -> str:
    q = r.query
    text_html = ""
    if q.tokens.words:
        sources = "".join(
            f"<div class='src' data-s='{s.index}' style='--c:{_color(s.index)}'><span class='dot'></span>"
            f"<div style='min-width:0'><div class='name' title='{_e(s.doc.path or s.doc.name)}'>"
            f"{s.index + 1}. {_src_name(s.doc)}</div><div class='sub'>{len(s.passages)} passage(s) · "
            f"{_pct(s.source_coverage)} of source matched</div></div>"
            f"<div class='pct'>{_pct(s.share)}</div></div>"
            for s in r.sources
        ) or "<p class='legend'>No sources with matching text.</p>"
        reworded = ("Code is matched ignoring comments, layout and identifier names." if r.mode == "code"
                    else "Dashed underline = reworded match.")
        doc_cls = "panel doc code" if r.mode == "code" else "panel doc"
        text_html = (
            f"<div class='layout'><div class='{doc_cls}'>{_highlighted_text(r)}</div>"
            f"<aside class='panel sources'><h2>Sources</h2>{sources}<p class='legend' "
            f"style='margin-top:14px'>Click a source to show only its matches. Click highlighted "
            f"text to jump to the side-by-side comparison. {reworded}</p></aside></div>"
            f"<div class='panel passages'><h2>Matching passages</h2>"
            f"{_passage_blocks(r, r.passages) or '<p class=legend>None.</p>'}</div>"
        )
    images_html = _images_panel(r)
    if r.query_images and not r.has_text:
        body_parts = images_html + text_html
    else:
        body_parts = text_html + images_html
    body = (
        f"<header><h1>Similarity report: {_e(q.doc.name)}</h1><div class='meta'>Generated "
        f"{datetime.now():%d %b %Y %H:%M} by plagcheck {__version__}. {_where(r)}</div></header><main>{_summary(r)}{body_parts}"
        f"<p class='note'>A similarity score is not a verdict. Matches can be properly cited "
        f"material, common phrases, shared assignment text or licensed images. A person should "
        f"review the matches before drawing conclusions.</p></main>"
    )
    return _page(f"Similarity report: {q.doc.name}", body)


def cross_html(cr: CrossResult, detail_threshold: float = 0.10, max_details: int = 25) -> str:
    def imgs_cell(p) -> str:
        return str(len(p.images)) if p.images else ""

    rows = "".join(
        f"<tr><td><b>{_pct(p.similarity)}</b></td><td>{_e(cr.docs[p.a].name)}</td>"
        f"<td>{_e(cr.docs[p.b].name)}</td><td>{_pct(p.a_in_b)}</td><td>{_pct(p.b_in_a)}</td>"
        f"<td>{len(p.detail.passages)}</td><td>{imgs_cell(p)}</td><td>"
        + (f"<a href='#pair{k}'>view</a>" if k < max_details and p.similarity >= detail_threshold
           else "") + "</td></tr>"
        for k, p in enumerate(cr.pairs)
    ) or "<tr><td colspan='8'>No pairs share matching passages or images.</td></tr>"

    heat = ""
    n = len(cr.docs)
    if 2 <= n <= 40:
        sim = {(p.a, p.b): p.similarity for p in cr.pairs}
        sim |= {(p.b, p.a): p.similarity for p in cr.pairs}

        def cell(i: int, j: int) -> str:
            if i == j:
                return "<td class='cell' style='background:var(--line)'></td>"
            v = sim.get((i, j), 0.0)
            return (f"<td class='cell' title='{_e(cr.docs[i].name)} / {_e(cr.docs[j].name)}' "
                    f"style='background:rgba(180,35,24,{min(1, v * 1.6):.2f});"
                    f"color:{'#fff' if v > 0.35 else 'inherit'}'>{_pct(v) if v else ''}</td>")

        heat = ("<div class='panel' style='padding:18px 20px;margin-top:20px;overflow:auto'>"
                "<h2 style='font-size:15px;margin:0 0 10px'>Similarity matrix</h2>"
                "<table class='heat'><tr><th></th>"
                + "".join(f"<th title='{_e(d.name)}'>{i + 1}</th>" for i, d in enumerate(cr.docs))
                + "</tr>"
                + "".join(f"<tr><th>{i + 1}. {_e(d.name)}</th>"
                          + "".join(cell(i, j) for j in range(n)) + "</tr>"
                          for i, d in enumerate(cr.docs))
                + "</table></div>")

    details = []
    for k, p in enumerate(cr.pairs[:max_details]):
        if p.similarity < detail_threshold:
            break
        img = ""
        if p.images:
            img = ("<h2 style='margin-top:18px'>Matching images</h2>"
                   + _image_blocks(p.images, lambda m, b=p.b: cr.docs[b].name, limit=12))
        details.append(
            f"<div class='panel passages' id='pair{k}'><h2>{_e(cr.docs[p.a].name)} ↔ "
            f"{_e(cr.docs[p.b].name)} · {_pct(p.similarity)}</h2>"
            f"{_passage_blocks(p.detail, p.detail.passages, limit=40)}{img}</div>"
        )

    body = (
        f"<header><h1>Cross-check of {n} documents</h1><div class='meta'>Generated "
        f"{datetime.now():%d %b %Y %H:%M} by plagcheck {__version__}. "
        f"{cr.shared_boilerplate_ngrams} phrases shared by most documents (e.g. the assignment "
        f"question) were ignored.</div></header><main>"
        f"<div class='panel' style='padding:18px 20px;overflow:auto'><h2 style='font-size:15px;margin:0 0 10px'>"
        f"Most similar pairs</h2><table><tr><th>Similarity</th><th>Document A</th>"
        f"<th>Document B</th><th>A found in B</th><th>B found in A</th><th>Passages</th>"
        f"<th>Images</th><th></th></tr>{rows}</table></div>{heat}{''.join(details)}"
        f"<p class='note'>Pairs are compared in both directions; the similarity shown is the "
        f"larger of the two, or the strongest image match. High similarity between two "
        f"submissions shows shared material, not who copied whom.</p></main>"
    )
    return _page(f"Cross-check of {n} documents", body)
