"""Tests fuer den Miss-Report (Auswertung des query_log)."""
import json
import os

import miss_report
import store as store_mod


def _store(tmp_path, name="m.db"):
    return store_mod.Store(os.path.join(tmp_path, name))


class TestReport:
    def test_leeres_log(self, tmp_path):
        s = _store(tmp_path)
        daten = miss_report.report(s)
        assert daten["stats"]["queries"] == 0
        assert "Miss-Log ist leer" in miss_report.render(daten)
        s.close()

    def test_misses_und_treffer_getrennt(self, tmp_path):
        s = _store(tmp_path)
        s.log_query("gibts nicht", 0, 0.0, channel="prefetch")
        s.log_query("gibts nicht", 0, 0.0, channel="prefetch")
        s.log_query("Port 3002", 3, -18.4, channel="tool")
        daten = miss_report.report(s)
        assert daten["stats"]["queries"] == 3
        assert daten["stats"]["without_hits"] == 2
        assert [e["query"] for e in daten["misses"]] == ["gibts nicht"]
        assert daten["misses"][0]["n"] == 2
        # R5-14: der "Mit Treffern"-Abschnitt darf keine Anfragen ohne Treffer zeigen.
        # Vorher stand "gibts nicht" in beiden Listen (gleiche WHERE-Klausel, kein HAVING).
        assert {e["query"] for e in daten["hits"]} == {"Port 3002"}
        assert "Gefiltert: letzte 30 Tage" in miss_report.render(daten)
        text = miss_report.render(daten)
        assert "2 ohne Treffer" in text and "gibts nicht" in text
        s.close()

    def test_nur_treffer_zeigt_keine_misses(self, tmp_path):
        s = _store(tmp_path)
        s.log_query("Port 3002", 2, -9.0)
        text = miss_report.render(miss_report.report(s))
        assert "Ohne jeden Treffer" in text and "(keine)" in text
        s.close()

    def test_json_ausgabe_ist_serialisierbar(self, tmp_path):
        s = _store(tmp_path)
        s.log_query("egal", 0)
        assert json.loads(json.dumps(miss_report.report(s), ensure_ascii=False))
        s.close()


class TestCli:
    def test_fehlende_db(self, tmp_path):
        assert miss_report.main(["--db", str(tmp_path / "nix.db")]) == 2

    def test_text_und_json(self, tmp_path, capsys):
        db = str(tmp_path / "c.db")
        s = store_mod.Store(db)
        s.log_query("nicht im bestand", 0)
        s.close()
        assert miss_report.main(["--db", db]) == 0
        assert "Ohne jeden Treffer" in capsys.readouterr().out
        assert miss_report.main(["--db", db, "--json"]) == 0
        daten = json.loads(capsys.readouterr().out)
        assert daten["stats"]["queries"] == 1

    def test_env_pfad(self, tmp_path, monkeypatch, capsys):
        db = str(tmp_path / "e.db")
        s = store_mod.Store(db)
        s.log_query("env test", 0)
        s.close()
        monkeypatch.setenv("FTS5_MEMORY_DB", db)
        assert miss_report.main([]) == 0
        assert "env test" in capsys.readouterr().out
