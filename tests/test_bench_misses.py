"""Tests fuer die drei Bench-Misses K07/C01/U08 (0.1.65/T4, Audit 2026-12-23).

U08 ("Wie heisst die systemd-Unit, die Dovecot/IMAP betreibt?") verfehlte die Gold-Antwort
dovecot.service: der answer_type-Boost sortierte nur in "hat Unit-Name"/"nicht", und
innerhalb der passt-Gruppe blieb bm25 — email-processor.service gewann. Zusaetzlich war der
Pool bei kind=unit limit*3 = 12; die dovecot.service-Treffer standen auf Rang 30/37.
Fix: Pool limit*10 bei kind, und in der unit-passt-Gruppe zuerst Treffer, deren Unit-Name
einen Suchbegriff traegt.
"""

from __future__ import annotations

from fts5_memory import DEFAULTS, Fts5MemoryProvider, prefer_answer_type


def _h(content):
    return {"id": 1, "content": content, "score": -10.0}


def test_unit_mit_query_term_gewinnt_gegen_fremde_unit():
    hits = [
        _h("## email-processor.service - pollt alle Mailboxen via IMAP (lokaler Dovecot)"),
        _h("## Dovecot 2.4 - journalctl -u dovecot.service --no-pager"),
        _h("irrelevant ohne Antwortform"),
    ]
    out = prefer_answer_type("unit", hits, "Wie heisst die systemd-Unit, die Dovecot/IMAP betreibt?")
    assert "dovecot.service" in out[0]["content"]


def test_ohne_query_bleibt_bm25_reihenfolge_innerhalb_der_gruppe():
    # Abwaertskompatibel: ohne query termes kein Umbau innerhalb der passt-Gruppe.
    hits = [
        _h("email-processor.service IMAP Dovecot"),
        _h("dovecot.service no-pager"),
        _h("ohne unit"),
    ]
    out = prefer_answer_type("unit", hits)
    assert out[0]["content"].startswith("email-processor.service")
    assert out[2]["content"] == "ohne unit"


def test_ohne_passende_antwortform_bleibt_liste_unveraendert():
    hits = [_h("nur prosa"), _h("auch prosa")]
    assert prefer_answer_type("unit", hits, "Dovecot/IMAP") == hits


def test_prefetch_findet_dovecot_service_in_mini_db(tmp_path):
    db = str(tmp_path / "p.db")
    settings = dict(DEFAULTS)
    settings.update({"dbPath": db, "queryLog": False})
    p = Fts5MemoryProvider(settings)
    p.initialize("s-t4")
    store = p._store_instance()
    store.add("## email-processor.service - pollt alle Mailboxen via IMAP, lokaler Dovecot", scope="s")
    store.add("## Dovecot 2.4 Konfiguration - Diagnose: journalctl -u dovecot.service --no-pager", scope="s")
    out = p.prefetch("Wie heisst die systemd-Unit, die Dovecot/IMAP betreibt?")
    assert "dovecot.service" in out
