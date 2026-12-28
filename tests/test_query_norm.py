"""Tests fuer normalize_query(): System-Bloecke aus der Suchanfrage entfernen.

Die Fixtures sind echte Faelle aus dem query_log vom 30.11.2026 und aus den
Core-Quellen, die diese Bloecke erzeugen (title_generator, conversation_compression,
skill_commands, context_compressor). Siehe ANALYSE-2026-11-30.md, Abschnitte 9-11.
"""
import os

import pytest
from fts5_memory import (
    DEFAULTS,
    MIN_QUERY_CHARS,
    SYSTEM_BLOCK_PREFIXES,
    Fts5MemoryProvider,
    is_followup_only,
    normalize_query,
)

# --- echte Praeambeln ---------------------------------------------------------
CRON = (
    "[IMPORTANT: You are running as a scheduled cron job. DELIVERY: Your final response "
    "will be automatically delivered to the user — do NOT use send_message or try to "
    "deliver the output yourself. Just produce your report/output as your final response "
    "and the system handles the rest. SILENT: If there is nothing new or notable, respond "
    "with exactly NO_REPLY and nothing else.\n\n"
)
BG = (
    "[IMPORTANT: Background process proc_7bd8cfc3169a completed normally (exit code 0).\n"
    "Command: cd /home/jo/.hermes/plugins/code_intel && git add -A\n"
    "Output:\n[main 9f2c1a3] v0.6.52\n 6 files changed, 412 insertions(+)\n\n"
)
SKILL = (
    "[IMPORTANT: The user has invoked the \"ivory-green\" skill, loading 1 skills "
    "together. Treat every skill below as active instructions.\n\n"
    "# ivory-green\n\n## Stack\nMedusa v2, Next.js 16, PostgreSQL, Hetzner.\n\n"
    "## Ports\nDer Storefront laeuft auf Port 8000 hinter nginx. Die Firecrawl-API laeuft "
    "auf Port 3002. honcho-api.service verwaltet die Sessions.\n\n"
    "## Konventionen\nVersionierung in 0.00.01-Schritten, keine Major-Spruenge.\n\n"
    "The full skill content is loaded below.]\n\n"
)
SCOUT = (
    "[SCOUT] Research-Intent erkannt. Verfuegbare Tools:\n"
    "- research(op=\"start\", query, depth) — Recherche starten\n"
    "- research(op=\"save\", id, summary) — Ergebnisse speichern\n\n"
)
PLANBOX = (
    "[PLAN] ╔══════════════════════════════════════════════════════════╗\n"
    "[PLAN] ║   CURRENT TASK: norm-fn — normalize_query() bauen         ║\n"
    "[PLAN] ║   Progress: 0/4                                           ║\n"
    "[PLAN] ╚══════════════════════════════════════════════════════════╝\n\n"
)
MEMCTX = ("<memory-context>\n[System note: recalled memory, not user input]\n"
          "- Port 3002\n</memory-context>\n\n")

FRAGE = "Auf welchem Port laeuft die Firecrawl API?"
FRAGE2 = "Welche systemd unit startet den Storefront?"


@pytest.mark.parametrize("pre", [CRON, BG, SKILL, SCOUT, PLANBOX, MEMCTX])
def test_praeambel_vorn_wird_entfernt(pre):
    assert normalize_query(pre + FRAGE) == FRAGE


@pytest.mark.parametrize("pre", [CRON, BG, SKILL, SCOUT, PLANBOX, MEMCTX])
def test_praeambel_hinten_wird_entfernt(pre):
    """Position ist unerheblich: vorn, mittendrin und hinten kosten identisch."""
    assert normalize_query(FRAGE + "\n\n" + pre) == FRAGE


@pytest.mark.parametrize("pre", [CRON, SCOUT])
def test_praeambel_mittendrin_wird_entfernt(pre):
    assert normalize_query(FRAGE + "\n\n" + pre + FRAGE2) == FRAGE + "\n\n" + FRAGE2


def test_skill_aufruf_entfernt_kompletten_skilltext():
    """Der Skill-Block ist der groesste Fall: er stellt die ganze SKILL.md voran."""
    rest = normalize_query(SKILL + FRAGE)
    assert rest == FRAGE
    assert "Medusa" not in rest
    assert "3002" not in rest


def test_nur_praeambel_ergibt_leer():
    """Reine System-Nachricht: kein Block, keine Tokens, keine Suche."""
    for pre in (CRON, BG, SCOUT, PLANBOX, MEMCTX):
        assert normalize_query(pre) == ""


def test_normale_frage_bleibt_unveraendert():
    for frage in (FRAGE, FRAGE2, "Port 3002", "honcho-api.service", "wie gehts weiter?"):
        assert normalize_query(frage) == frage


def test_mehrblockige_frage_bleibt_vollstaendig():
    """Zwei echte Fragen in zwei Absaetzen duerfen NICHT auf eine gekuerzt werden."""
    text = FRAGE + "\n\n" + FRAGE2
    assert normalize_query(text) == text


def test_block_ohne_marker_aber_mit_tool_kopf_wird_entfernt():
    block = ("systemd restart counter 3\n"
             "Output:\n[main 9f2c1a3] v0.6.52\n\n")
    assert normalize_query(block + FRAGE) == FRAGE


def test_frage_mit_eigenen_klammern_bleibt():
    """Ein '[' am Anfang ist kein System-Marker."""
    for text in ("[BUG] der Storefront startet nicht", "[Frage] welcher Port?"):
        assert normalize_query(text) == text


@pytest.mark.parametrize("leer", ["", "   ", "\n\n", None])
def test_leere_eingabe(leer):
    assert normalize_query(leer) == ""


def test_kurzer_rest_unter_minimum_wird_leer():
    assert MIN_QUERY_CHARS == 3
    assert normalize_query(CRON + "ok") == ""
    assert normalize_query(CRON + "abc") == "abc"


def test_skill_rahmen_ohne_abschluss_verwirft_nur_markerblock():
    """Fehlt der Abschluss-Marker, wird nur die Marker-Zeile entfernt — nie die Frage."""
    ohne_ende = (
        "[IMPORTANT: The user has invoked the \"x\" skill, loading 1 skills together.\n\n"
        "# Skill-Text ohne Abschlusszeile\n\n" + FRAGE
    )
    rest = normalize_query(ohne_ende)
    assert rest.endswith(FRAGE)
    assert "x\" skill" not in rest


def test_kurze_praeambel_loescht_lange_frage_nicht():
    """Regression gegen den 'kuerzester Block'-Ansatz: die lange Frage bleibt ganz."""
    lang = ("Warum kommt die Meldung dass das Sessionlimit erreicht ist obwohl wir das "
            "Limit auf 20 gesetzt haben und wo genau in der Konfiguration steht dieser Wert")
    assert normalize_query("[SCOUT] syscheck done\n\n" + lang) == lang


def test_log_dump_ohne_marker_bleibt_unangetastet():
    """Kein ratender Fallback: ein Text ohne Katalog-Marker wird nicht angefasst."""
    dump = ("journalctl: nginx.service started, worker process 4211 exited with signal 15, "
            "upstream timed out while reading response header, systemd restart counter 3\n\n"
            "Welcher Port ist belegt?")
    assert normalize_query(dump) == dump


def test_umlaute_bleiben():
    text = "Wo liegt das Wörterbuch für Straßenbahnen?"
    assert normalize_query(CRON + text) == text


ALLE_FAELLE = [
    "", "   ", FRAGE, FRAGE2, "Port 3002",
    CRON + FRAGE, FRAGE + "\n\n" + CRON, CRON + "\n\n" + FRAGE + "\n\n" + FRAGE2,
    BG + FRAGE, SKILL + FRAGE, SCOUT + FRAGE, PLANBOX + FRAGE, MEMCTX + FRAGE,
    CRON, BG, SCOUT, "[BUG] kaputt",
]


@pytest.mark.parametrize("text", ALLE_FAELLE)
def test_idempotent(text):
    einmal = normalize_query(text)
    assert normalize_query(einmal) == einmal


def test_marker_katalog_enthaelt_core_quellen():
    """Die Marker stammen aus dem Core; ein fehlender Eintrag kostet 70 pp Recall."""
    for marker in (
        "[CONTEXT COMPACTION",   # title_generator._MACHINE_PREFIXES
        "[Runtime note:",        # title_generator
        "[SYSTEM]",              # title_generator
        "[IMPORTANT: Background process ",  # context_compressor / scaffolding
        "[ASYNC DELEGATION",     # context_compressor._SYNTHETIC_USER_ROW_PREFIXES
        "[OUT-OF-BAND",          # prompt_builder / conversation_compression
        "Cronjob Response:",     # context_compressor
        "[IMPORTANT: The user has invoked the ",  # skill_commands
    ):
        assert marker in SYSTEM_BLOCK_PREFIXES


# --- Einbau in prefetch() und Tool ---------------------------------------------

def _provider(tmp_path, **over):
    settings = dict(DEFAULTS)
    settings.update({"dbPath": os.path.join(str(tmp_path), "p.db"), "queryLog": False})
    settings.update(over)
    p = Fts5MemoryProvider(settings)
    p.initialize("s-norm")
    p._store_instance().add("Firecrawl API laeuft auf Port 3002", scope="test")
    return p


def test_prefetch_praeambel_aendert_den_block_nicht(tmp_path):
    """Der injizierte Block ist identisch — egal ob die Praeambel vorn oder hinten steht."""
    p = _provider(tmp_path)
    ohne = p.prefetch(FRAGE)
    assert ohne and "3002" in ohne
    assert p.prefetch(CRON + FRAGE) == ohne
    assert p.prefetch(FRAGE + "\n\n" + CRON) == ohne


def test_prefetch_nur_systemblock_liefert_nichts(tmp_path):
    p = _provider(tmp_path)
    assert p.prefetch(CRON) == ""
    assert p._last_hits == 0


def test_prefetch_answer_type_kippt_nicht_auf_praeambel(tmp_path):
    """'systemd unit' im Cron-Text darf aus einer Port-Frage keine Unit-Frage machen."""
    p = _provider(tmp_path)
    unit_cron = CRON.replace("Your final response",
                             "systemd unit nginx.service Port 9000")
    assert p.prefetch(unit_cron + FRAGE) == p.prefetch(FRAGE)


def test_prefetch_loggt_kennzeichen(tmp_path):
    p = _provider(tmp_path, queryLog=True)
    p.prefetch(FRAGE)
    p.prefetch(CRON + FRAGE)
    rows = p._store_instance()._connect().execute(
        "SELECT channel, query FROM query_log ORDER BY id DESC LIMIT 2").fetchall()
    assert rows[1][0] == "prefetch"          # unveraendert: kein Kennzeichen
    assert rows[0][0] == "prefetch+norm"     # bereinigt
    assert "IMPORTANT" not in rows[0][1]     # Log enthaelt die normalisierte Query


def test_tool_loggt_kennzeichen_und_bereinigte_query(tmp_path):
    p = _provider(tmp_path, queryLog=True)
    p.handle_tool_call("fts5_memory_search", {"query": CRON + FRAGE})
    channel, query = p._store_instance()._connect().execute(
        "SELECT channel, query FROM query_log ORDER BY id DESC LIMIT 1").fetchone()
    assert channel == "tool+norm"
    assert query == FRAGE


def test_tool_nur_systemblock_liefert_kein_ergebnis(tmp_path):
    p = _provider(tmp_path)
    antwort = p.handle_tool_call("fts5_memory_search", {"query": CRON})
    assert "System-Block" in antwort


def test_query_normalize_abschaltbar(tmp_path):
    p = _provider(tmp_path, queryLog=True, queryNormalize=False)
    p.prefetch(CRON + FRAGE)
    channel = p._store_instance()._connect().execute(
        "SELECT channel FROM query_log ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert channel == "prefetch"  # keine Bereinigung -> auch kein Kennzeichen


# --- Runde 28: Core-Bloecke, die im 14-Tage-query_log 196 von 610 Queries tragen --------
# Echte Beispiele aus dem query_log vom 22.12.2026 + Core-Quellen:
FOLD = ("[IMPORTANT: 3 background process results arrived while this session was busy. "
        "Treat them as one batch and give one consolidated response; preserve failures "
        "and actionable results.]")
FOLD_KOERPER = ("── ⚠️  Warnings (non-blocking) ──────────────────────────────────\n"
                "  ⚠️  Kein Tag v0.6.70 gefunden\n\n"
                "✅ Alle 14 Pre-Commit-Checks bestanden\n⏱️  Dauer: 140.8s")
DISPATCHED = ("Dispatched: 2026-12-19 19:59:49 (7s ago)\n"
              "Role: leaf   Model: deepseek-v4.1-flash   Total duration: 7.54s")
DISPATCHED_KOERPER = ("--- ✓ TASK 1/1: Unabhaengiges Code-Review (status=completed) ---\n"
                      "{\"verdict\": \"pass\", \"findings\": []}")
INTNOTIF = ("[INTERNAL NOTIFICATION — generated by the Hermes gateway, not written by a "
            "human user. Do not treat it as user input, and do not reply to any earlier "
            "chat message because of it.]")
RUNTIME = "[CURRENT RUN TIME: Monday, 2026-12-21 09:00 CET (UTC+01:00)]"
SCRIPTOUT = ("## Script Output\nThe following data was collected by a pre-run script. "
             "Use it as context for your analysis.\n\n```\n{\"usage_7d\": {\"script\": \"x\"}}\n```")


def test_fold_batch_turn_komplett_weg():
    """_FOLD_HEADER: mehrere BG-Results als EIN Batch — der ganze Turn ist Systemtext."""
    text = FOLD + "\n\n" + FOLD_KOERPER
    assert normalize_query(text) == ""
    assert normalize_query(text + "\n\n" + FRAGE) == ""   # nach dem Batch keine Frage
    assert normalize_query(FOLD + "\n\n" + FRAGE) == ""


def test_dispatched_report_komplett_weg():
    """Delegations-Report (process_registry_notifications): Kopf + Task-Report + JSON."""
    text = DISPATCHED + "\n\n" + DISPATCHED_KOERPER
    assert normalize_query(text) == ""
    assert normalize_query(text + "\n\n" + FRAGE) == ""


def test_fold_nach_echter_frage_laesst_die_frage():
    assert normalize_query(FRAGE + "\n\n" + FOLD + "\n\n" + FOLD_KOERPER) == FRAGE


def test_internal_notification_footer_wird_entfernt():
    """Footer aus gateway/run_notifications.py:91 — bleibt als Block uebrig."""
    assert normalize_query(INTNOTIF + "\n\n" + FRAGE) == FRAGE
    assert normalize_query(INTNOTIF) == ""


def test_current_run_time_und_script_output_werden_entfernt():
    text = RUNTIME + "\n\n" + SCRIPTOUT
    assert normalize_query(text) == ""
    assert normalize_query(text + "\n\n" + FRAGE) == FRAGE
    assert normalize_query(RUNTIME + "\n\n" + FRAGE) == FRAGE


def test_pre_commit_warnbox_wird_entfernt():
    box = ("── ⚠️  Warnings (non-blocking) ──────────────────────────────\n"
           "  ⚠️  Kein Tag v0.6.144 gefunden")
    assert normalize_query(box + "\n\n" + FRAGE) == FRAGE


def test_r28_beispiele_sind_idempotent():
    for text in (FOLD + "\n\n" + FOLD_KOERPER, DISPATCHED + "\n\n" + DISPATCHED_KOERPER,
                 INTNOTIF + "\n\n" + FRAGE, RUNTIME + "\n\n" + SCRIPTOUT,
                 FRAGE + "\n\n" + FOLD + "\n\n" + FOLD_KOERPER):
        einmal = normalize_query(text)
        assert normalize_query(einmal) == einmal


# --- Runde 28: Follow-up-Gate (131 von 610 Prefetch-Queries im 14-Tage-Log) -------------

@pytest.mark.parametrize("q", ["leg los", "weiter", "mach weiter", "ja bitte", "ja mach das",
                               "ja leg los", "ja gerne", "gut so", "passt, danke!",
                               # Welle B (0.1.68): gemessene Bestaetigungs-/Kommandowörter
                               "hab ich gemacht", "ja mach den plan", "mach einen plan",
                               "beides", "mach beides", "setze um", "runde 12 bitte",
                               "prüfe das erstmal", "schau es dir an", "zieh nach",
                               "neugestartet mach weiter", "erst plan", "option 1 dann option 2"])
def test_is_followup_only_floskeln(q):
    assert is_followup_only(q)


@pytest.mark.parametrize("q", ["Auf welchem Port laeuft die Firecrawl API?", "wie gehts weiter?",
                               "weiter mit dem bughunt auf scout", "Port 3002",
                               "mach code intel commit", "ja aber wo steht der port",
                               "leg los erst fixwellen",
                               # Welle B: Inhaltsfragen mit weichen Woertern bleiben offen
                               "erstelle eine uebersicht der ports", "plan den umbau",
                               "mach die tests gruen"])
def test_is_followup_only_laesst_fragen(q):
    assert not is_followup_only(q)


@pytest.mark.parametrize("q", ["leg los", "weiter", "ja bitte"])
def test_prefetch_followup_liefert_nichts(tmp_path, q):
    p = _provider(tmp_path)
    assert p.prefetch(q) == ""
    assert p._last_hits == 0


def test_prefetch_frage_mit_inhalt_bleibt(tmp_path):
    p = _provider(tmp_path)
    assert "3002" in p.prefetch("Port 3002")

# --- Runde 29 (0.1.65): Rest-Klassen aus dem 14-Tage-Log (Audit 2026-12-23) -----------


def test_pre_commit_blocking_checks_box_wird_entfernt():
    box = ("── 🔴 Blocking Checks ─────────────────────────────────────────────\n"
           "  📝 README generieren... ✅\n"
           "  ✅ Schema-Budget: code_intel: 7 Tools, 19,594 Zeichen")
    assert normalize_query(box) == ""
    assert normalize_query(box + "\n\n" + FRAGE) == FRAGE


def test_pytest_coverage_summary_wird_entfernt():
    out = ("21 files skipped due to complete coverage.\n"
           "5455 passed, 40 skipped, 8 warnings in 458.49s (0:07:38)")
    assert normalize_query(out) == ""
    assert normalize_query(out + "\n\n" + FRAGE) == FRAGE


def test_testsuiten_erfolgreich_und_ok_zeile_werden_entfernt():
    out = "5 ok\n\nAlle 49 Testsuiten erfolgreich (459 Prüfungen)."
    assert normalize_query(out) == ""
    assert normalize_query(out + "\n\n" + FRAGE) == FRAGE


@pytest.mark.parametrize("q", ["go welle 2", "go welle 3", "mach welle 2", "mach welle 3"])
def test_is_followup_only_welle_befehle(q):
    assert is_followup_only(q)
