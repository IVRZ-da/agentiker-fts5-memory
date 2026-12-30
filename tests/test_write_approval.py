"""Tests fuer das write_approval-Gate des Providers (memory.write_approval).

Der Host gated nur das Built-in memory-Tool (tools/memory_tool.py). Hier wird der
Vertrag fuer die fts5-Werkzeuge (add/forget), die Auto-Writes der Hooks und das
eigene Pending (list/approve/reject) festgehalten.
"""
import json
import sys
import types

import fts5_memory as plugin
import pytest


class FakeDecision:
    def __init__(self, *, allow=False, blocked=False, stage=False, message=""):
        self.allow = allow
        self.blocked = blocked
        self.stage = stage
        self.message = message


class FakeWA:
    """Minimaler Ersatz fuer tools/write_approval.py des Hosts."""

    MEMORY = "memory"
    SKILLS = "skills"

    def __init__(self, enabled=False, decision="allow", origin="foreground"):
        self.enabled = enabled
        self.decision = decision
        self.origin = origin
        self.calls = []

    def write_approval_enabled(self, subsystem):
        return self.enabled

    def evaluate_gate(self, subsystem, *, inline_summary="", inline_detail=""):
        self.calls.append((subsystem, inline_summary, inline_detail))
        if not self.enabled or self.decision == "allow":
            return FakeDecision(allow=True)
        if self.decision == "blocked":
            return FakeDecision(blocked=True, message="Memory write denied by user.")
        return FakeDecision(stage=True, message="Staged for approval (memory.write_approval is on).")

    def current_origin(self):
        return self.origin


@pytest.fixture()
def gate(monkeypatch, tmp_path):
    wa = FakeWA()
    pkg = types.ModuleType("tools")
    setattr(pkg, "write_approval", wa)
    monkeypatch.setitem(sys.modules, "tools", pkg)
    monkeypatch.setitem(sys.modules, "tools.write_approval", wa)
    pending = tmp_path / "pending"
    monkeypatch.setattr(plugin, "_pending_dir", lambda: str(pending))
    return wa, pending


@pytest.fixture()
def prov(tmp_path, gate):
    settings = dict(plugin.DEFAULTS)
    settings["dbPath"] = str(tmp_path / "wa.db")
    p = plugin.Fts5MemoryProvider(settings)
    p.initialize("wa-session")
    yield p
    p.shutdown()


def _call(prov, name, **args):
    return json.loads(prov.handle_tool_call(name, args))


def _entries(prov):
    return prov._store_instance().stats()["entries"]


# ------------------------------------------------------------------ Gate aus/an

def test_gate_aus_schreibt_direkt(prov, gate):
    wa, pending = gate
    res = _call(prov, "fts5_memory_add", content="Port 4711 test", scope="t")
    assert res["added"] is True
    assert _entries(prov) == 1
    assert not pending.exists()


def test_add_gestaged_schreibt_nicht(prov, gate):
    wa, pending = gate
    wa.enabled, wa.decision = True, "stage"
    res = _call(prov, "fts5_memory_add", content="Port 4711 test", scope="t")
    assert res["success"] is True and res["staged"] is True
    pid = res["pending_id"]
    assert len(pid) == 8 and "approve" in res["hint"]
    assert _entries(prov) == 0
    dateien = list(pending.glob("*.json"))
    assert len(dateien) == 1
    record = json.loads(dateien[0].read_text(encoding="utf-8"))
    assert record["id"] == pid
    assert record["payload"]["action"] == "add"
    assert record["payload"]["content"] == "Port 4711 test"
    assert record["payload"]["scope"] == "t"
    assert record["payload"]["source"] == "manual"
    assert record["origin"] == "foreground"
    # Das Gate wurde mit Zusammenfassung + Ausschnitt gefragt.
    subsystem, summary, detail = wa.calls[0]
    assert subsystem == "memory" and "Port 4711" in summary and "Port 4711" in detail


def test_add_abgelehnt_schreibt_nicht(prov, gate):
    wa, pending = gate
    wa.enabled, wa.decision = True, "blocked"
    res = _call(prov, "fts5_memory_add", content="Port 4711 test")
    assert res["success"] is False and res["blocked"] is True
    assert "denied" in res["message"]
    assert _entries(prov) == 0
    assert not pending.exists() or not list(pending.glob("*.json"))


def test_duplikat_staged_bleibt_ein_record(prov, gate):
    wa, pending = gate
    wa.enabled, wa.decision = True, "stage"
    r1 = _call(prov, "fts5_memory_add", content="Port 4711 test", scope="t")
    r2 = _call(prov, "fts5_memory_add", content="Port 4711 test", scope="t")
    assert r1["pending_id"] == r2["pending_id"]
    assert len(list(pending.glob("*.json"))) == 1


def test_gate_fehler_failt_offen(prov, gate):
    wa, _pending = gate
    wa.enabled = True

    def kaputt(*a, **k):
        raise RuntimeError("gate kaputt")

    wa.evaluate_gate = kaputt
    res = _call(prov, "fts5_memory_add", content="Port 4711 test")
    assert res["added"] is True
    assert _entries(prov) == 1


def test_staging_fehler_verhindert_write(prov, gate, monkeypatch):
    wa, _pending = gate
    wa.enabled, wa.decision = True, "stage"

    def kaputt(*a, **k):
        raise OSError("Platte voll")

    monkeypatch.setattr(plugin, "_pending_write", kaputt)
    res = _call(prov, "fts5_memory_add", content="Port 4711 test")
    assert res["success"] is False and res["staged"] is False
    assert "Staging fehlgeschlagen" in res["error"]
    assert _entries(prov) == 0


def test_ohne_host_modul_wird_geschrieben(prov, monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "tools", None)
    monkeypatch.setitem(sys.modules, "tools.write_approval", None)
    res = _call(prov, "fts5_memory_add", content="Port 4711 test")
    assert res["added"] is True
    assert _entries(prov) == 1


# ------------------------------------------------------------------ forget + Pending

def test_forget_gestaged_dann_approve(prov, gate):
    wa, pending = gate
    res = _call(prov, "fts5_memory_add", content="Port 4711 alt")
    entry_id = res["id"]
    wa.enabled, wa.decision = True, "stage"
    res = _call(prov, "fts5_memory_forget", id=entry_id)
    assert res["staged"] is True
    assert _entries(prov) == 1, "staged forget darf nicht loeschen"
    pid = res["pending_id"]
    assert json.loads((pending / f"{pid}.json").read_text())["payload"] == {
        "action": "forget", "id": entry_id}
    # approve
    aproved = _call(prov, "fts5_memory_pending", action="approve", id=pid)
    assert aproved["approved"] is True and aproved["deleted"] is True
    assert _entries(prov) == 0
    assert not (pending / f"{pid}.json").exists()


def test_approve_add_landet_im_store(prov, gate):
    wa, pending = gate
    wa.enabled, wa.decision = True, "stage"
    res = _call(prov, "fts5_memory_add", content="Port 4711 test", scope="t", skill="s1")
    pid = res["pending_id"]
    got = _call(prov, "fts5_memory_pending", action="approve", id=pid)
    assert got["approved"] is True and got["added"] is True and got["id"]
    assert _entries(prov) == 1
    # skill/scope sind mitgewandert
    rows = prov._store_instance().list_recent(limit=5)
    assert rows[0]["scope"] == "t" and rows[0]["skill"] == "s1" and rows[0]["origin"] == "tool"


def test_list_und_reject(prov, gate):
    wa, pending = gate
    wa.enabled, wa.decision = True, "stage"
    res = _call(prov, "fts5_memory_add", content="Port 4711 test")
    pid = res["pending_id"]
    liste = _call(prov, "fts5_memory_pending")
    assert liste["count"] == 1 and liste["pending"][0]["id"] == pid
    assert liste["pending"][0]["summary"].startswith("add to fts5 memory")
    abgelehnt = _call(prov, "fts5_memory_pending", action="reject", id=pid)
    assert abgelehnt["rejected"] is True
    assert _entries(prov) == 0
    assert not (pending / f"{pid}.json").exists()
    assert _call(prov, "fts5_memory_pending")["count"] == 0


def test_pending_fehlerfaelle(prov, gate):
    wa, _pending = gate
    assert "error" in _call(prov, "fts5_memory_pending", action="approve")           # id fehlt
    assert "unbekannte Pending-ID" in _call(prov, "fts5_memory_pending",
                                            action="approve", id="../../etc/passwd")["error"]
    assert "unbekannte Aktion" in _call(prov, "fts5_memory_pending", action="loeschen")["error"]


def test_approve_unbekannte_payload_aktion(prov, gate):
    wa, pending = gate
    record = plugin._pending_write({"action": "quatsch"}, summary="x", origin="test")
    res = _call(prov, "fts5_memory_pending", action="approve", id=record["id"])
    assert res["approved"] is False and "unbekannte Aktion" in res["error"]
    assert (pending / f"{record['id']}.json").exists(), "Record bleibt bei Fehler stehen"


def test_pending_tool_im_schema(prov, gate):
    # 0.1.70: Schema nur bei aktivem Gate — ohne Gate waere es tote Eager-Flaeche.
    wa, _pending = gate
    wa.enabled = True
    namen = {s["name"] for s in prov.get_tool_schemas()}
    assert "fts5_memory_pending" in namen
    wa.enabled = False
    namen = {s["name"] for s in prov.get_tool_schemas()}
    assert "fts5_memory_pending" not in namen


def test_write_approval_aktiv_faellt_ohne_hostmodul_auf_false(monkeypatch):
    # Kein Host-Modul importierbar -> Gate gilt als aus (wie _hook_gate: direkt schreiben).
    monkeypatch.setitem(sys.modules, "tools", None)
    monkeypatch.setitem(sys.modules, "tools.write_approval", None)
    assert plugin._write_approval_aktiv() is False


# ------------------------------------------------------------------ Hooks

def test_hook_session_end_gestaged_dann_approve(prov, gate):
    wa, pending = gate
    wa.enabled = True
    prov.on_session_end([{"role": "user", "content": "Port 8080 und Unit foo.service"}])
    assert _entries(prov) == 0
    records = plugin._pending_records()
    assert len(records) == 1
    rec = records[0]
    assert rec["origin"] == "hook:on_session_end"
    assert rec["payload"]["action"] == "auto_add"
    assert rec["payload"]["scope"] == "session"
    assert rec["payload"]["origin"] == "session:wa-session"
    got = _call(prov, "fts5_memory_pending", action="approve", id=rec["id"])
    assert got["approved"] is True and got["added"] is True
    assert _entries(prov) == 1
    assert not list(pending.glob("*.json"))


def test_hook_session_end_ohne_gate_schreibt_direkt(prov, gate):
    wa, pending = gate
    wa.enabled = False
    prov.on_session_end([{"role": "user", "content": "Port 8080 und Unit foo.service"}])
    assert _entries(prov) == 1
    assert not pending.exists()


def test_hook_pre_compress_gestaged(prov, gate):
    wa, pending = gate
    wa.enabled = True
    assert prov.on_pre_compress([{"role": "user", "content": "Datei ~/.hermes/config.yaml"}]) == ""
    assert _entries(prov) == 0
    records = plugin._pending_records()
    assert len(records) == 1 and records[0]["origin"] == "hook:on_pre_compress"


def test_hook_delegation_gestaged(prov, gate):
    wa, pending = gate
    wa.enabled = True
    prov.on_delegation("Pruefe Ports", "Der Dienst laeuft auf Port 8891.", child_session_id="c1")
    assert _entries(prov) == 0
    records = plugin._pending_records()
    assert len(records) == 1 and records[0]["origin"] == "hook:on_delegation"
    assert records[0]["payload"]["scope"] == "delegation"
    assert records[0]["payload"]["origin"] == "delegation:c1"


def test_hook_duplikat_bleibt_ein_record(prov, gate):
    wa, pending = gate
    wa.enabled = True
    msg = [{"role": "user", "content": "Port 8080 und Unit foo.service"}]
    prov.on_session_end(msg)
    prov.on_session_end(msg)
    assert len(plugin._pending_records()) == 1


def test_hook_staging_fehler_schreibt_nicht(prov, gate, monkeypatch):
    wa, _pending = gate
    wa.enabled = True

    def kaputt(*a, **k):
        raise OSError("Platte voll")

    monkeypatch.setattr(plugin, "_pending_write", kaputt)
    prov.on_session_end([{"role": "user", "content": "Port 8080 und Unit foo.service"}])
    assert _entries(prov) == 0
