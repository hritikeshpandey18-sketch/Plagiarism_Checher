"""Tokenise source code for plagiarism detection (the approach behind MOSS and JPlag).

Comments and whitespace are dropped, so reformatting or rewriting comments changes nothing.
Two views, mirroring the two views of prose in `normalize`:

- words:   the tokens as written. Catches verbatim and near-verbatim copying.
- content: identifiers replaced by V, strings by S, numbers by N; keywords and operators
           kept. Catches copying disguised by renaming variables, functions and classes or
           changing literal values ("renamed" matches in reports).

Works on any C-like, Python-like or shell-like language without a per-language parser.
"""

from __future__ import annotations

import re

from plagcheck.normalize import Tokens

HASH_COMMENT = {"py", "pyw", "ipynb", "rb", "sh", "bash", "r", "pl", "ps1", "jl", "ex", "exs",
                "yaml", "yml", "toml", "coffee", "nim", "cr", "tcl", "mk", "dockerfile"}
DASH_COMMENT = {"sql", "lua", "hs", "elm", "ada", "vhdl"}
SEMI_COMMENT = {"asm", "clj", "lisp", "scm", "el"}
PERCENT_COMMENT = {"m", "erl", "tex", "pro"}

KEYWORDS = frozenset("""
abstract and as assert async await auto base begin bool boolean break byte case catch char
class const constexpr continue def default defer del delete do double elif else elsif end
enum except explicit export extends extern false final finally float fn for foreach from func
function global go goto if impl implements import in inline instanceof int interface internal
is lambda let long loop match mod module mut namespace native new nil none nonlocal not null
object of operator or out override package pass private protected pub public raise readonly
record ref register repeat require rescue return sealed select self short signed sizeof static
string struct super switch synchronized template then this throw throws trait transient true try
type typedef typeof union unless unsigned until use using val var virtual void volatile when
where while with yield print println printf len range list dict set tuple str
select insert update delete from where join group order by having values into create table
""".split())

_STRING = (r'"""[\s\S]*?"""|\'\'\'[\s\S]*?\'\'\'|"(?:\\.|[^"\\\n])*"|\'(?:\\.|[^\'\\\n])*\''
           r"|`(?:\\.|[^`\\])*`")
_NUMBER = r"0[xXbBoO][0-9a-fA-F_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?[a-zA-Z]*|\.\d+"
_IDENT = r"[A-Za-z_$@][\w$]*"
_OP = (r"\*\*=|>>>=|<<=|>>=|\.\.\.|===|!==|<=>|->|=>|::|\+\+|--|&&|\|\||==|!=|<=|>=|\+=|-=|\*=|"
       r"/=|%=|&=|\|=|\^=|<<|>>|\*\*|//|:=|\?\?|\?\.|[^\s\w]")


def _pattern(lang: str) -> re.Pattern[str]:
    comments = [r"/\*[\s\S]*?\*/"]
    if lang in HASH_COMMENT:
        comments.append(r"#[^\n]*")
    else:
        comments.append(r"//[^\n]*")
    if lang in DASH_COMMENT:
        comments.append(r"--[^\n]*")
    if lang in SEMI_COMMENT:
        comments.append(r";[^\n]*")
    if lang in PERCENT_COMMENT:
        comments.append(r"%[^\n]*")
    if lang in ("html", "xml", "vue", "svelte"):
        comments.append(r"<!--[\s\S]*?-->")
    return re.compile(
        rf"(?P<c>{'|'.join(comments)})|(?P<s>{_STRING})|(?P<n>{_NUMBER})|(?P<i>{_IDENT})|(?P<o>{_OP})"
    )


_CACHE: dict[str, re.Pattern[str]] = {}


def tokenize_code(text: str, language: str = "") -> Tokens:
    lang = language.lower().lstrip(".")
    pat = _CACHE.get(lang)
    if pat is None:
        pat = _CACHE[lang] = _pattern(lang)
    words: list[str] = []
    spans: list[tuple[int, int]] = []
    content: list[str] = []
    for m in pat.finditer(text):
        kind = m.lastgroup
        if kind == "c":
            continue
        tok = m.group()
        words.append(tok)
        spans.append(m.span())
        if kind == "s":
            content.append("S")
        elif kind == "n":
            content.append("N")
        elif kind == "i":
            content.append(tok if tok.lower() in KEYWORDS else "V")
        else:
            content.append(tok)
    return Tokens(text, words, spans, content, list(range(len(words))))
