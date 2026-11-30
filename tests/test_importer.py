"""Tests fuer importer.py: Block-/Chunk-Zerlegung, Quellen-Iteration, Import, CLI."""
import os
import sys

import pytest

import importer
from importer import chunk_markdown, import_all, iter_sources, main, split_blocks
from store import Store


# ---------------------------------------------------------------- split_blocks
class TestSplitBlocks:
    def test_trenner_zerlegt_bloecke(self):
        text = "Erster Block\n\n§\n\nZweiter Block\n§\nDritter"
        assert split_blocks(text) == ["Erster Block", "Zweiter Block", "Dritter"]

    def test_ohne_trenner_ein_block(self):
        assert split_blocks("Nur ein Block ohne Trenner") == ["Nur ein Block ohne Trenner"]

    def test_leere_und_reine_trenner_bloecke_verschwinden(self):
        text = "\n§\n\n§\nInhalt\n§\n   \n§"
        assert split_blocks(text) == ["Inhalt"]

    def test_leerer_text(self):
        assert split_blocks("") == []
        assert split_blocks("   \n\n  ") == []

    def test_trenner_mit_umgebenden_leerzeichen(self):
        assert split_blocks("A\n   §   \nB") == ["A", "B"]


# ------------------------------------------------------------- chunk_markdown
class TestChunkMarkdown:
    def test_leerer_text_ergibt_keine_chunks(self):
        assert chunk_markdown("") == []
        assert chunk_markdown("   \n\n  ") == []

    def test_kurzer_text_bleibt_ein_chunk(self):
        text = "  Kurzer Text mit Umlauten: Ports, Plaene, Groesse.  "
        chunks = chunk_markdown(text)
        assert chunks == ["Kurzer Text mit Umlauten: Ports, Plaene, Groesse."]

    def test_h2_ueberschriften_trennen_sections(self):
        text = "## Alpha\n" + "A" * 60 + "\n\n## Beta\n" + "B" * 60
        chunks = chunk_markdown(text, max_chars=80)
        assert len(chunks) == 2
        assert chunks[0].startswith("## Alpha")
        assert chunks[1].startswith("## Beta")

    def test_zu_lange_section_wird_an_absaetzen_getrennt(self):
        absatz1 = "Erster Absatz " * 5
        absatz2 = "Zweiter Absatz " * 5
        text = f"## Thema\n{absatz1}\n\n{absatz2}"
        chunks = chunk_markdown(text, max_chars=120)
        assert len(chunks) >= 2
        # Jeder Folgechunk traegt die Ueberschrift als Kontext
        assert all(chunk.startswith("## Thema") for chunk in chunks)
        assert all(len(chunk) <= 200 for chunk in chunks)

    def test_section_ohne_headline_wird_gebuffert(self):
        text = ("Ohne Ueberschrift. " * 8 + "\n\n") * 3
        chunks = chunk_markdown(text.strip(), max_chars=120)
        assert chunks
        assert not any(chunk.startswith("#") for chunk in chunks)

    def test_reine_ueberschriften_chunks_werden_verworfen(self):
        """Ein Chunk ohne eine einzige Inhaltszeile traegt keinen Fakt."""
        text = "## A\n" + "X" * 100 + "\n\n## B\n\n## C\n"
        chunks = chunk_markdown(text, max_chars=60)
        assert chunks
        assert not any(chunk.strip() in {"## B", "## C"} for chunk in chunks)

    def test_kurze_inhalts_chunks_bleiben_erhalten(self):
        """Regression: ein kurzer, aber vollstaendiger Fakt darf nicht verschwinden."""
        text = "## A\n" + "X" * 100 + "\n\n## Ports\nPort 3002"
        chunks = chunk_markdown(text, max_chars=60)
        assert any("Port 3002" in chunk for chunk in chunks)

    def test_ein_satz_absatz_unter_40_zeichen_bleibt(self):
        text = "## Team\nAnna ist dabei."
        chunks = chunk_markdown(text, max_chars=200)
        assert chunks == ["## Team\nAnna ist dabei."]

    def test_leerer_text_und_nur_markup(self):
        assert chunk_markdown("") == []
        assert chunk_markdown("   \n\n  ") == []
        assert chunk_markdown("## Nur eine Ueberschrift") == []

    def test_absaetze_mit_mehrfach_leerzeilen(self):
        text = "## T\n" + ("Y" * 50) + "\n\n\n\n" + ("Z" * 50)
        chunks = chunk_markdown(text, max_chars=70)
        assert len(chunks) == 2


# --------------------------------------------------------------- iter_sources
@pytest.fixture()
def fake_home(tmp_path, monkeypatch):
    """MEMORIES/SKILLS_ROOT auf tmp-Baum umbiegen (Modul-Globals!)."""
    skills = tmp_path / "skills"
    (skills / "demo-skill" / "references").mkdir(parents=True)
    (skills / "demo-skill" / "SKILL.md").write_text(
        "# Demo Skill\n\nEin Inhalt fuer den Import, lang genug fuer den Chunk-Filter.",
        encoding="utf-8")
    (skills / "demo-skill" / "references" / "api.md").write_text(
        "# API\n\nDer Port ist 8081 und der Pfad /opt/demo.", encoding="utf-8")
    (skills / "notiz.txt").write_text("kein Skill", encoding="utf-8")

    memory = tmp_path / "memories"
    memory.mkdir()
    (memory / "MEMORY.md").write_text("Block eins\n§\nBlock zwei", encoding="utf-8")
    (memory / "USER.md").write_text("Nutzerprofil-Block", encoding="utf-8")

    monkeypatch.setattr(importer, "MEMORIES",
                        [str(memory / "MEMORY.md"), str(memory / "USER.md"),
                         str(memory / "FEHLT.md")])
    monkeypatch.setattr(importer, "SKILLS_ROOT", str(skills))
    return tmp_path


class TestIterSources:
    def test_memory_und_user_bloecke(self, fake_home):
        items = list(iter_sources())
        memory = [i for i in items if i["source"] == "memory"]
        user = [i for i in items if i["source"] == "user"]
        assert [i["content"] for i in memory] == ["Block eins", "Block zwei"]
        assert memory[0]["scope"] == "memory:1" and memory[1]["scope"] == "memory:2"
        assert user[0]["scope"] == "user:1"
        assert memory[0]["origin"].endswith("MEMORY.md")

    def test_fehlende_datei_wird_uebersprungen(self, fake_home):
        assert all("FEHLT" not in i["origin"] for i in iter_sources())

    def test_skills_und_references_mit_origin_praefix(self, fake_home):
        items = list(iter_sources())
        skills = [i for i in items if i["source"] == "skill"]
        refs = [i for i in items if i["source"] == "reference"]
        assert skills and skills[0]["origin"] == "skills/demo-skill/SKILL.md"
        assert skills[0]["scope"] == "demo-skill"
        assert refs and refs[0]["origin"] == "skills/demo-skill/references/api.md"
        # der references-Ordner ist der "Skill-Name" im Origin-Schema von iter_sources
        assert refs[0]["scope"] == "references"
        # nicht-Markdown unter skills/ wird ignoriert
        assert all(not i["origin"].endswith(".txt") for i in items)

    def test_verbose_ausgabe(self, fake_home, capsys):
        list(iter_sources(verbose=True))
        out = capsys.readouterr().out
        assert "MEMORY.md" in out and "demo-skill" in out

    def test_verschachtelte_references_werden_erfasst(self, fake_home):
        """P2: Referenzen in Unterordnern fehlten im Glob.

        Real betroffen waren 140 Dateien, u.a.
        ivory-green/references/deployment-workflow/*.md.
        """
        unter = fake_home / "skills" / "demo-skill" / "references" / "deployment-workflow"
        unter.mkdir(parents=True)
        (unter / "prod-fix.md").write_text(
            "# Prod-Fix\n\nDer Dienst heisst demo.service und laeuft auf Port 9100.",
            encoding="utf-8")

        items = list(iter_sources())

        origins = [i["origin"] for i in items if i["source"] == "reference"]
        assert "skills/demo-skill/references/deployment-workflow/prod-fix.md" in origins, origins

    def test_ohne_quellen_leere_liste(self, tmp_path, monkeypatch):
        monkeypatch.setattr(importer, "MEMORIES", [str(tmp_path / "nichts.md")])
        monkeypatch.setattr(importer, "SKILLS_ROOT", str(tmp_path / "kein-skills"))
        assert list(iter_sources()) == []

    def test_unlesbare_datei_wird_gemeldet(self, fake_home, capsys, monkeypatch):
        real_open = open

        def boom(path, *args, **kwargs):
            if "references" in str(path):
                raise OSError("kaputt")
            return real_open(path, *args, **kwargs)

        monkeypatch.setattr(importer, "open", boom, raising=False)
        items = list(iter_sources())
        # Memory- und SKILL.md-Quellen kommen durch, die defekte Reference wird gemeldet
        assert any(i["source"] == "skill" for i in items)
        assert not any(i["source"] == "reference" for i in items)
        err = capsys.readouterr().err
        assert "WARNUNG" in err and "kaputt" in err


# ---------------------------------------------------------------- import_all
class TestImportAll:
    @pytest.fixture()
    def store(self, tmp_path):
        s = Store(str(tmp_path / "import.db"))
        yield s
        s.close()

    def test_dry_run_schreibt_nichts(self, fake_home, store):
        result = import_all(store, dry_run=True)
        assert result["dry_run"] is True
        assert result["candidates"] == len(list(iter_sources()))
        assert result["unique"] <= result["candidates"]
        assert result["by_source"]["memory"] == 2
        assert result["by_source"]["user"] == 1
        assert store.stats()["entries"] == 0

    def test_dry_run_zaehlt_dubletten_einmal(self, tmp_path, monkeypatch, store):
        mem = tmp_path / "memories" / "MEMORY.md"
        mem.parent.mkdir(parents=True)
        mem.write_text("Gleicher Inhalt\n§\nGleicher Inhalt", encoding="utf-8")
        monkeypatch.setattr(importer, "MEMORIES", [str(mem)])
        monkeypatch.setattr(importer, "SKILLS_ROOT", str(tmp_path / "leer"))
        result = import_all(store, dry_run=True)
        assert result["candidates"] == 2
        assert result["unique"] == 1

    def test_echter_import_und_idempotenz(self, fake_home, store):
        first = import_all(store)
        assert first["dry_run"] is False
        assert first["added"] == first["candidates"] > 0
        assert first["stats"]["entries"] == first["candidates"]
        second = import_all(store)
        assert second["added"] == 0
        assert second["stats"]["entries"] == first["stats"]["entries"]

    def test_verbose_import(self, fake_home, store, capsys):
        import_all(store, verbose=True)
        assert "MEMORY.md" in capsys.readouterr().out


# ----------------------------------------------------------------------- main
class TestMain:
    def test_dry_run_ausgabe(self, fake_home, tmp_path, monkeypatch, capsys):
        db = str(tmp_path / "cli.db")
        monkeypatch.setattr(sys, "argv", ["importer.py", "--db", db, "--dry-run"])
        assert main() == 0
        out = capsys.readouterr().out
        assert "DRY-RUN" in out and "memory" in out
        assert not os.path.exists(db) or os.path.getsize(db) >= 0

    def test_echter_lauf_zeigt_bestand(self, fake_home, tmp_path, monkeypatch, capsys):
        db = str(tmp_path / "cli2.db")
        monkeypatch.setattr(sys, "argv", ["importer.py", "--db", db])
        assert main() == 0
        out = capsys.readouterr().out
        assert "importiert:" in out and "Bestand:" in out
        assert os.path.exists(db)


class TestReconcile:
    """import_all haelt den Store deckungsgleich mit den Quelldateien."""

    def _store(self, tmp_path):
        import os as _os

        from store import Store

        return Store(_os.path.join(tmp_path, "reconcile.db"))

    def test_geaenderte_datei_ersetzt_alten_chunk(self, tmp_path, monkeypatch):
        mem = tmp_path / "MEMORY.md"
        mem.write_text("Block alt\n", encoding="utf-8")
        monkeypatch.setattr(importer, "MEMORIES", [str(mem)])
        monkeypatch.setattr(importer, "SKILLS_ROOT", str(tmp_path / "keine-skills"))

        store = self._store(tmp_path)
        import_all(store)
        assert {r["content"] for r in store.list_recent(limit=10)} == {"Block alt"}

        mem.write_text("Block neu\n", encoding="utf-8")
        result = import_all(store)
        inhalte = {r["content"] for r in store.list_recent(limit=10)}
        assert inhalte == {"Block neu"}, "der alte Chunk muss verschwunden sein"
        assert result["added"] == 1
        # Seit 0.1.21 wird die alte Fassung geschlossen, nicht geloescht.
        assert result["superseded"] == 1
        assert result["removed"] == 0
        store.close()

    def test_geloeschte_datei_faellt_aus_dem_index(self, tmp_path, monkeypatch):
        a, b = tmp_path / "A.md", tmp_path / "B.md"
        a.write_text("Inhalt A\n", encoding="utf-8")
        b.write_text("Inhalt B\n", encoding="utf-8")
        monkeypatch.setattr(importer, "MEMORIES", [str(a), str(b)])
        monkeypatch.setattr(importer, "SKILLS_ROOT", str(tmp_path / "keine-skills"))

        store = self._store(tmp_path)
        import_all(store)
        assert len(store.list_recent(limit=10)) == 2

        b.unlink()
        result = import_all(store)
        assert result["stale"] == 1
        assert {r["content"] for r in store.list_recent(limit=10)} == {"Inhalt A"}
        store.close()

    def test_import_all_schreibt_frische_metadaten(self, tmp_path, monkeypatch):
        mem = tmp_path / "MEMORY.md"
        mem.write_text("Ein Block\n", encoding="utf-8")
        monkeypatch.setattr(importer, "MEMORIES", [str(mem)])
        monkeypatch.setattr(importer, "SKILLS_ROOT", str(tmp_path / "keine-skills"))

        store = self._store(tmp_path)
        import_all(store)
        stats = store.stats()
        assert stats["last_indexed"], "last_indexed muss nach dem Lauf gesetzt sein"
        assert store.get_meta("last_index_added") == "1"
        store.close()


class TestHuntRegressionen:
    """Regressionen aus dem Bug-Hunt 2026-11-21 (Belege: BUGHUNT-2026-11-21.md)."""

    def test_chunk_markdown_haelt_max_chars_auch_bei_einem_riesen_absatz(self):
        """P3: ein einzelner Absatz ueber max_chars wurde nie geteilt (10k-Chunks im Bestand)."""
        chunks = chunk_markdown("## Titel\n\n" + "x" * 5000, max_chars=800)
        assert len(chunks) > 1
        assert all(len(c) <= 800 for c in chunks), [len(c) for c in chunks]

    def test_split_long_trennt_an_zeilen_und_woertern(self):
        from importer import _split_long

        assert _split_long("kurz", 10) == ["kurz"]
        zeilen = _split_long("aaaa\nbbbb\ncccc", 6)
        assert all(len(t) <= 6 for t in zeilen)
        assert "".join(zeilen).replace(" ", "").replace("\n", "") == "aaaabbbbcccc"
        # ein einziges langes Wort wird hart geschnitten, nicht verworfen
        assert _split_long("y" * 25, 10) == ["y" * 10, "y" * 10, "y" * 5]

    def test_unlesbare_datei_verliert_ihren_index_anteil_nicht(
            self, tmp_path, monkeypatch):
        """P2: eine existierende, nur unlesbare Datei darf purge nicht als geloescht werten."""
        a, b = tmp_path / "A.md", tmp_path / "B.md"
        a.write_text("Inhalt A\n", encoding="utf-8")
        b.write_text("Inhalt B\n", encoding="utf-8")
        monkeypatch.setattr(importer, "MEMORIES", [str(a), str(b)])
        monkeypatch.setattr(importer, "SKILLS_ROOT", str(tmp_path / "keine-skills"))

        store = Store(str(tmp_path / "unlesbar.db"))
        import_all(store)
        assert len(store.list_recent(limit=10)) == 2

        echt = importer._lies

        def kaputt(path):
            if path == str(b):
                raise PermissionError("kein Zugriff")
            return echt(path)

        monkeypatch.setattr(importer, "_lies", kaputt)
        result = import_all(store)
        assert result["stale"] == 0
        assert {r["content"] for r in store.list_recent(limit=10)} == {"Inhalt A", "Inhalt B"}
        store.close()

    def test_main_schliesst_den_store_auch_bei_fehler(self, tmp_path, monkeypatch):
        """INFO: ohne try/finally blieb die WAL-Verbindung bei einer Exception offen."""
        geschlossen = []
        echt_close = Store.close

        def merke_close(self):
            geschlossen.append(True)
            return echt_close(self)

        def boom(*args, **kwargs):
            raise RuntimeError("disk full")

        monkeypatch.setattr(Store, "close", merke_close)
        monkeypatch.setattr(importer, "import_all", boom)
        monkeypatch.setattr(sys, "argv", ["importer.py", "--db", str(tmp_path / "cli.db")])
        with pytest.raises(RuntimeError):
            main()
        assert geschlossen, "close() muss auch im Fehlerfall laufen"
