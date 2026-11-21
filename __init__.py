"""agentiker-fts5-memory — Hermes memory provider auf SQLite-FTS5-Basis.

Zero-Token-Prinzip: beim Schreiben und beim Lesen wird kein LLM aufgerufen.
BM25 liefert die Rangfolge, das Budget ist hart gedeckelt.

Aktivierung: `memory.provider: fts5_memory` in ~/.hermes/config.yaml.
Ersetzt den externen Provider (z.B. honcho); die built-in MEMORY.md bleibt unberuehrt.
"""
from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Optional

try:  # als Paket geladen (Hermes)
    from .store import DEFAULT_DB, Store, query_terms
except ImportError:  # pragma: no cover - standalone-Fallback (Tests, direkter Import)
    from store import DEFAULT_DB, Store, query_terms  # type: ignore

logger = logging.getLogger(__name__)

PLUGIN_VERSION = "0.1.6"
INDICATOR = "FTS5"

# Origin fuer Fakten, die das built-in memory-Tool schreibt. Steht in
# Store.PROTECTED_ORIGINS, damit der Reindex sie nicht als verwaiste Quelle loescht.
TOOL_ORIGIN = "memory-tool"

DEFAULTS = {
    "enabled": True,
    "prefetchTokens": 400,
    "maxHits": 4,
    "minScore": 0.0,
    "dbPath": DEFAULT_DB,
    "snippetChars": 400,
    "toolMaxChars": 6000,  # Gesamtbudget einer fts5_memory_search-Antwort
    "includeSources": "",  # kommasepariert, leer = alle
    "answerTypeBoost": True,  # Frage nach Port/Unit -> Treffer mit Zahl/.service bevorzugen
}

# Antworttyp-Erkennung: nur zwei enge Muster. Ein breites "Datei"-Muster kostet Recall
# (gemessen: 2 Fragen verloren), Port und Unit kosten nichts.
_PORT_Q = re.compile(r"\bport(s|nummer)?\b|\bauf welchem port\b", re.I)
_UNIT_Q = re.compile(r"systemd[- ]unit|\bunit\b|\.service\b", re.I)
_NUMBER = re.compile(r"\b\d{2,5}\b")
_UNIT_NAME = re.compile(r"\b[a-z0-9][a-z0-9._-]*\.service\b", re.I)


def answer_type(query: str) -> str:
    """'port' | 'unit' | '' — was fuer eine Antwort verlangt die Frage?"""
    q = query or ""
    if _UNIT_Q.search(q):
        return "unit"
    if _PORT_Q.search(q):
        return "port"
    return ""


def prefer_answer_type(kind: str, hits: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Treffer mit passender Antwortform nach vorn, Rest hinten anhaengen.

    Die Reihenfolge innerhalb der beiden Gruppen bleibt die bm25-Reihenfolge. Wuerde der
    Filter alles wegnehmen (kein Treffer enthaelt die Antwortform), bleibt die Liste
    unveraendert — der Filter darf nie einen Treffer kosten, nur umsortieren.
    """
    if not hits or kind not in ("port", "unit"):
        return hits
    passt, rest = [], []
    for h in hits:
        text = h.get("content") or ""
        ok = bool(_NUMBER.search(text)) if kind == "port" else bool(_UNIT_NAME.search(text))
        (passt if ok else rest).append(h)
    return passt + rest if passt else hits



def _load_settings() -> dict[str, Any]:
    """Liest memory.fts5Memory aus config.yaml; jeder Fehler faellt auf Defaults zurueck."""
    cfg = dict(DEFAULTS)
    try:
        from hermes_cli.config import load_config_readonly

        raw = load_config_readonly() or {}
        section = (raw.get("memory") or {}).get("fts5Memory") or {}
        if isinstance(section, dict):
            for key, value in section.items():
                if key in cfg and value is not None:
                    cfg[key] = value
    except Exception:  # Konfiguration ist optional
        pass
    # Umgebung ueberschreibt Config (praktisch fuer Tests)
    for key, env in (("dbPath", "FTS5_MEMORY_DB"), ("prefetchTokens", "FTS5_MEMORY_TOKENS"),
                     ("maxHits", "FTS5_MEMORY_MAX_HITS")):
        val = os.environ.get(env)
        if not val:
            continue
        if key == "dbPath":
            cfg[key] = val
            continue
        # Ein kaputter Env-Wert darf nicht das ganze Plugin ausschalten: register()
        # ruft diese Funktion ohne try, ein ValueError hier verhindert das Laden.
        try:
            cfg[key] = int(val)
        except (TypeError, ValueError):
            logger.warning("fts5_memory: %s=%r ist keine Zahl, bleibe bei %s",
                           env, val, cfg[key])
    return cfg


def _truncate(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)].rsplit(" ", 1)[0] + "…"


def _snippet(text: str, limit: int, terms: Optional[list[str]] = None) -> str:
    """Fenster-Ausschnitt statt Kopf-Abschnitt: das Fenster, das die meisten Frageterme zeigt.

    Der Kopf eines Chunks enthaelt oft nur die Überschrift; der gesuchte Port, Pfad oder
    Unit-Name steht weiter unten. Deshalb gleitet ein Fenster der Breite `limit` über den
    Text und die Stelle mit der besten Term-Abdeckung gewinnt. Gleichstand -> frueheste
    Stelle, damit das Verhalten deterministisch bleibt.
    """
    flat = " ".join((text or "").split())
    if len(flat) <= limit:
        return flat
    terms = [t for t in (terms or []) if t]
    if not terms:
        return _truncate(flat, limit)
    low = flat.lower()
    positions = {0}
    for term in terms:
        start = 0
        while len(positions) < 48:
            p = low.find(term, start)
            if p < 0:
                break
            positions.add(max(0, p - limit // 4))
            start = p + 1
    best, best_hits = 0, -1
    for pos in sorted(positions):
        window = low[pos: pos + limit]
        hits = sum(1 for term in terms if term in window)
        if hits > best_hits:
            best, best_hits = pos, hits
    end = min(len(flat), best + limit)
    piece = flat[best:end].strip()
    if best > 0:
        piece = "…" + piece.split(" ", 1)[-1]
    if end < len(flat):
        piece = piece.rsplit(" ", 1)[0] + "…"
    return piece


class Fts5MemoryProvider:
    """MemoryProvider-Implementierung. Haelt genau eine Store-Instanz pro Agent."""

    def __init__(self, settings: Optional[dict[str, Any]] = None):
        self._settings = settings or _load_settings()
        self._store: Optional[Store] = None
        self._session_id = ""
        self._turns = 0
        self._last_hits = 0

    # ------------------------------------------------------------ ABC-Vertrag
    @property
    def name(self) -> str:
        return "fts5_memory"

    def is_available(self) -> bool:
        if not self._settings.get("enabled", True):
            return False
        try:
            self._store_instance()
            return True
        except Exception as exc:  # pragma: no cover - Umgebungsfehler
            logger.debug("fts5_memory nicht verfuegbar: %s", exc)
            return False

    def unavailable_reason(self) -> str:
        if not self._settings.get("enabled", True):
            return "fts5Memory.enabled ist false"
        return "SQLite-Datei nicht beschreibbar"

    def initialize(self, session_id: str, **kwargs) -> None:
        self._session_id = session_id or ""
        try:
            stats = self._store_instance().stats()
            logger.debug("fts5_memory: %s Eintraege (%s)", stats["entries"], stats["db_path"])
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory initialize: %s", exc)

    def identity_signature(self) -> dict[str, Any]:
        return {"provider": "fts5_memory", "version": PLUGIN_VERSION, "indicator": INDICATOR}

    def shutdown(self) -> None:
        if self._store is not None:
            self._store.close()
            self._store = None

    def backup_paths(self) -> list[str]:
        """DB ausserhalb von HERMES_HOME, damit `hermes backup` sie mitschreibt.

        Bewusst ohne initialize(): Pfad kommt aus den Settings (dbPath), die Datei muss
        nicht existieren. Ohne diesen Hook lag der komplette FTS5-Bestand ausserhalb
        jedes Backups.
        """
        path = str(self._settings.get("dbPath") or DEFAULT_DB)
        return [os.path.abspath(os.path.expanduser(path))]

    # ------------------------------------------------------------- Prompt-Teil
    def system_prompt_block(self) -> str:
        """Bewusst klein: laeuft in jedem Turn mit."""
        try:
            total = self._store_instance().stats()["entries"]
        except Exception:
            total = 0
        if not total:
            return ""
        return (f"FTS5-Memory aktiv ({total} Eintraege). Fuer exakte Fakten (Ports, Pfade, "
                f"Unit-Namen, Regeln) fts5_memory_search nutzen — schneller und verlaesslicher "
                f"als Raten.")

    def prefetch(self, query: str, *, session_id: str = "") -> str:
        """BM25-Suche mit hartem Budget. Leerer String = kein Kontext, keine Tokens."""
        if not self._settings.get("enabled", True):
            return ""
        budget_tokens = int(self._settings.get("prefetchTokens", 400))
        if budget_tokens <= 0:
            return ""
        try:
            limit = int(self._settings.get("maxHits", 4))
            # Antworttyp-Regel (0.1.6): die Frage nach einem Port oder einer systemd-Unit
            # wird mit einem groesseren Pool beantwortet und dann umsortiert, damit Chunks
            # mit Zahl bzw. `.service` im Block stehen. Kostet 0 Tokens, nur etwas SQLite-
            # Arbeit — gemessen +2 Fragen ohne Verlust (88er-Gold-Set).
            kind = answer_type(query) if self._settings.get("answerTypeBoost", True) else ""
            hits = self._store_instance().search(query, limit=limit * 3 if kind else limit)
            if kind:
                hits = prefer_answer_type(kind, hits)[:limit]
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory prefetch: %s", exc)
            return ""
        # bm25 liefert negative Werte, kleiner = besser. minScore ist die Mindest-Relevanz:
        # 0 laesst alles durch, 1.0 nur Treffer mit -bm25 >= 1. Vorher stand hier
        # "score <= minScore" — ein positiver minScore warf damit genau die besten Treffer weg
        # und behielt die schlechten.
        min_score = float(self._settings.get("minScore", 0.0) or 0.0)
        if min_score > 0:
            hits = [h for h in hits if -h["score"] >= min_score]
        include = (self._settings.get("includeSources") or "").strip()
        if include:
            allowed = {s.strip() for s in include.split(",") if s.strip()}
            hits = [h for h in hits if h["source"] in allowed]
        if not hits:
            self._last_hits = 0
            return ""

        snippet = int(self._settings.get("snippetChars", 400))
        budget_chars = budget_tokens * 4
        try:
            terms = query_terms(query)
        except Exception:  # pragma: no cover - defensiv
            terms = []
        lines, used = ["<fts5-memory>"], len("<fts5-memory>")
        for hit in hits:
            # Label bewusst aus scope/source, NICHT aus skill: der Skill-Name ist laenger
            # ("ivory-green" statt "references") und kostet im 400-Token-Budget messbar
            # Recall (86,7 % -> 84,4 %). Im Tool-Output steht skill weiterhin drin.
            label = hit.get("scope") or hit.get("source") or "memory"
            line = f"- [{label}] {_snippet(hit['content'], snippet, terms)}"
            if used + len(line) + 1 > budget_chars:
                break
            lines.append(line)
            used += len(line) + 1
        if len(lines) == 1:
            self._last_hits = 0
            return ""
        lines.append("</fts5-memory>")
        self._last_hits = len(lines) - 2
        return "\n".join(lines)

    def recall_status(self):
        try:
            from agent.memory_provider import RecallStatus
        except Exception:  # pragma: no cover
            return None
        if not self._last_hits:
            return None
        return RecallStatus(provider_label=INDICATOR, count=self._last_hits, glyph="⌕")

    def sync_turn(self, *args, **kwargs) -> None:
        """Bewusst leer: Turn-Texte sind Rauschen. Persistenz laeuft ueber on_memory_write
        oder das Tool fts5_memory_add."""
        self._turns += 1

    def on_memory_write(self, action: str, target: str, content: str,
                        metadata: Optional[dict[str, Any]] = None) -> None:
        """Spiegelt Writes des built-in memory-Tools in den Index.

        Vertrag (agent/memory_provider.py): ``action`` ist ``add | replace | remove``.
        Ein memory-tool-patch kommt als ``replace`` mit dem vollstaendigen neuen Eintrag
        in ``content``; der alte steht in ``metadata["previous_content"]``.

        ``replace`` und ``remove`` MUESSEN den alten Eintrag loeschen, sonst stehen beide
        Fassungen im Index und das Gedaechtnis liefert widerspruechliche "exakte Fakten".

        Der Origin ist ``memory-tool`` und steht in ``Store.PROTECTED_ORIGINS``: diese
        Fakten haben keine Quelldatei und wuerden vom Reindex sonst geloescht.
        """
        try:
            store = self._store_instance()
            scope = target or "memory"
            source = target or "memory"
            meta = metadata or {}
            previous = str(meta.get("previous_content") or meta.get("old_text") or "")

            if action == "add":
                if content:
                    store.add(content, source=source, origin=TOOL_ORIGIN, scope=scope)
                return

            # "patch" ist kein Vertragswert, wird aber wie "replace" behandelt, damit
            # aeltere Caller den alten Eintrag ebenfalls verlieren.
            if action in {"replace", "patch", "remove"}:
                removed = store.forget_content(previous, origin=TOOL_ORIGIN) if previous else 0
                if action != "remove" and content:
                    store.add(content, source=source, origin=TOOL_ORIGIN, scope=scope)
                if action != "remove" and not removed and previous:
                    logger.debug("fts5_memory on_memory_write: previous_content ohne Treffer "
                                 "(%d Zeichen), neue Fassung trotzdem gespiegelt", len(previous))
                return

            logger.debug("fts5_memory on_memory_write: unbekannte action %r ignoriert", action)
        except Exception as exc:  # pragma: no cover
            logger.debug("fts5_memory on_memory_write: %s", exc)

    # ------------------------------------------------------------------- Tools
    def get_tool_schemas(self) -> list[dict[str, Any]]:
        def schema(name: str, description: str, props: dict[str, Any],
                   required: list[str] | None = None) -> dict[str, Any]:
            return {"name": name, "description": description,
                    "parameters": {"type": "object", "properties": props,
                                   "required": required or []}}

        return [
            schema("fts5_memory_search",
                   "Exakte Volltextsuche im lokalen FTS5-Memory (BM25). Nutze es fuer Ports, "
                   "Pfade, systemd-Unit-Namen, Regeln und fruehere Fakten statt zu raten.",
                   {"query": {"type": "string", "description": "Suchbegriffe, Freitext"},
                    "limit": {"type": "integer", "description": "Treffer (default 6)"},
                    "scope": {"type": "string", "description": "optional: nur ein Scope"},
                    "skill": {"type": "string",
                              "description": "optional: nur ein Skill (auch dessen references)"},
                    "snippet": {"type": "integer",
                                "description": "Zeichen pro Treffer (default 400, 0 = voller Chunk)"},
                    "max_chars": {"type": "integer",
                                  "description": "Gesamtbudget der Antwort (default 6000 Zeichen)"}},
                   ["query"]),
            schema("fts5_memory_add",
                   "Speichert einen Fakt idempotent im FTS5-Memory (Dedupe ueber Inhalts-Hash).",
                   {"content": {"type": "string", "description": "Der Fakt, ein bis drei Saetze"},
                    "scope": {"type": "string", "description": "optional: Thema/Skill"},
                    "source": {"type": "string", "description": "manual|skill|reference|memory"}},
                   ["content"]),
            schema("fts5_memory_list",
                   "Listet die zuletzt gespeicherten Eintraege (chronologisch).",
                   {"limit": {"type": "integer"}, "scope": {"type": "string"}}),
            schema("fts5_memory_forget",
                   "Loescht einen Eintrag per ID (siehe fts5_memory_search/list).",
                   {"id": {"type": "integer"}}, ["id"]),
            schema("fts5_memory_stats",
                   "Zeigt Anzahl, Quellen, Scopes und Dateigroesse des FTS5-Memory.", {}),
        ]

    def handle_tool_call(self, tool_name: str, args: dict[str, Any], **kwargs) -> str:
        try:
            store = self._store_instance()
            if tool_name == "fts5_memory_search":
                query = str(args.get("query", ""))
                hits = store.search(query,
                                    limit=int(args.get("limit", self._settings.get("maxHits", 4))),
                                    scope=str(args.get("scope", "") or ""),
                                    skill=str(args.get("skill", "") or ""))
                if not hits:
                    return json.dumps({"results": [], "hint": "kein Treffer"}, ensure_ascii=False)
                # Budget auch fuer das Tool: ein Volltext-Chunk kann bis 9.000 Zeichen haben,
                # zehn Treffer waeren ~2.400 Tokens. Default: 400 Zeichen pro Treffer (Fenster
                # an der term-dichtesten Stelle) und 6.000 Zeichen fuer die ganze Antwort.
                terms = query_terms(query)
                snippet_chars = int(args.get("snippet", self._settings.get("snippetChars", 400)))
                budget = int(args.get("max_chars", self._settings.get("toolMaxChars", 6000)))
                results: list[dict[str, Any]] = []
                used = 0
                for hit in hits:
                    text = (_snippet(hit["content"], snippet_chars, terms)
                            if snippet_chars > 0 else hit["content"])
                    size = len(text) + 120  # JSON-Rahmen je Treffer
                    if results and used + size > budget:
                        break
                    results.append({"id": hit["id"], "score": round(hit["score"], 3),
                                    "scope": hit["scope"], "skill": hit.get("skill", ""),
                                    "source": hit["source"], "content": text})
                    used += size
                payload: dict[str, Any] = {"results": results,
                                           "chars": used,
                                           "omitted": max(0, len(hits) - len(results))}
                return json.dumps(payload, ensure_ascii=False)

            if tool_name == "fts5_memory_add":
                new_id = store.add(str(args.get("content", "")),
                                   source=str(args.get("source", "manual")),
                                   scope=str(args.get("scope", "") or ""), origin="tool",
                                   skill=str(args.get("skill", "") or ""))
                return json.dumps({"added": new_id is not None, "id": new_id}, ensure_ascii=False)

            if tool_name == "fts5_memory_list":
                rows = store.list_recent(limit=int(args.get("limit", 20)),
                                         scope=str(args.get("scope", "") or ""),
                                         skill=str(args.get("skill", "") or ""))
                return json.dumps({"entries": rows}, ensure_ascii=False)

            if tool_name == "fts5_memory_forget":
                ok = store.forget(int(args.get("id", 0)))
                return json.dumps({"deleted": ok}, ensure_ascii=False)

            if tool_name == "fts5_memory_stats":
                return json.dumps(store.stats(), ensure_ascii=False)
        except Exception as exc:
            return json.dumps({"error": str(exc)}, ensure_ascii=False)
        return json.dumps({"error": f"unbekanntes Tool: {tool_name}"}, ensure_ascii=False)

    # ---------------------------------------------------------------- intern
    def _store_instance(self) -> Store:
        if self._store is None:
            self._store = Store(str(self._settings.get("dbPath") or DEFAULT_DB))
        return self._store


def create_provider(settings: Optional[dict[str, Any]] = None) -> Fts5MemoryProvider:
    """Fabrik fuer Tests und fuer register()."""
    return Fts5MemoryProvider(settings)


def register(ctx) -> None:
    """Hermes-Plugin-Einstiegspunkt."""
    ctx.register_memory_provider(Fts5MemoryProvider(_load_settings()))
