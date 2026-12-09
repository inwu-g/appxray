"""One scanned source file: what the JS/TS scanner fills in and the graph reads."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field


@dataclass
class FileInfo:
    path: str                       # relative to repo root
    lines: int
    types: set[str] = field(default_factory=set)      # types declared here
    methods: set[str] = field(default_factory=set)    # functions declared here
    idents: Counter = field(default_factory=Counter)  # every identifier used
    imports: Counter = field(default_factory=Counter)    # resolved repo path -> weight: exact dependencies
    raw_imports: list = field(default_factory=list)      # (module, [(imported name, local name)])
    exports: set = field(default_factory=set)            # names this file exports
    reexports: list = field(default_factory=list)        # (module, name, exported-as) for barrel files
    renders_raw: list = field(default_factory=list)      # (element name, line) for each capitalised JSX element
    renders: Counter = field(default_factory=Counter)    # resolved repo path -> times rendered (set by link)
    render_line: dict = field(default_factory=dict)      # resolved repo path -> first line that renders it (set by link)
    hooks: Counter = field(default_factory=Counter)      # resolved repo path -> weight of `use[A-Z]*` named imports from it
    strings: list = field(default_factory=list)          # (text, line, kind): visible text, see scan_js.py

