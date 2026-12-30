"""Deklaratives Config-Schema fuer das Dashboard-Panel (surface=declared).

Hermes laedt diese Datei per Pfad neben ``__init__.py`` (siehe
``plugins/memory/config_schema.py:get_provider_config_schema``) und darf dabei
NUR das reine Datenmodul ``plugins.memory.config_schema`` importieren — nicht
das Plugin selbst. Deshalb stehen die Felder hier statisch; die Parity zu
``DEFAULTS``/``CONFIG_FELDER`` in ``__init__.py`` erzwingt
``tests/test_config_schema.py``.

``storage=STORAGE_PROVIDER``: der Host ruft zum Lesen/Schreiben
``Fts5MemoryProvider.read_config_fields``/``write_config_fields`` auf und oeffnet
selbst keine Datei — die Konfig bleibt unter ``memory.fts5Memory`` in config.yaml.
"""
from plugins.memory.config_schema import (
    KIND_BOOL,
    KIND_NUMBER,
    KIND_SELECT,
    KIND_TEXT,
    STORAGE_PROVIDER,
    ProviderConfigSchema,
    ProviderField,
    ProviderFieldOption,
)

CONFIG_SCHEMA = ProviderConfigSchema(
    name="fts5_memory",
    label="agentiker fts5 memory",
    storage=STORAGE_PROVIDER,
    fields=(
        ProviderField(
            key="enabled", label="Memory-Provider aktiv", kind=KIND_BOOL, default="true",
            description="Memory-Provider aktiv", inline=True,
        ),
        ProviderField(
            key="readOnly", label="Nur lesend oeffnen", kind=KIND_BOOL, default="false",
            description="Nur lesend oeffnen (mode=ro, keine Migration)",
            info="Schreibende Werkzeuge (add/forget) antworten dann mit einem Fehler.",
        ),
        ProviderField(
            key="prefetchTokens", label="Token-Budget Prefetch pro Turn", kind=KIND_NUMBER,
            default="350", description="Token-Budget des Prefetch pro Turn",
            info="Erlaubt 0-4000, Schritt 50. 0 = Prefetch aus.", inline=True,
            env_fallbacks=("FTS5_MEMORY_TOKENS",),
        ),
        ProviderField(
            key="maxHits", label="Treffer pro Turn", kind=KIND_NUMBER, default="5",
            description="Treffer pro Turn im Prefetch", info="Erlaubt 1-20, Schritt 1.",
            inline=True, env_fallbacks=("FTS5_MEMORY_MAX_HITS",),
        ),
        ProviderField(
            key="minScore", label="Mindestqualitaet", kind=KIND_NUMBER, default="0.0",
            description="Relative Mindestqualitaet (0 = alles, 1 = nur der beste Treffer)",
            info="0.0-1.0, Schritt 0.05.",
        ),
        ProviderField(
            key="dbPath", label="Store-Pfad", kind=KIND_TEXT,
            default="~/.hermes/fts5_memory/memory.db", description="Pfad zur SQLite-Datei",
            placeholder="~/.hermes/fts5_memory/memory.db", inline=True,
            env_fallbacks=("FTS5_MEMORY_DB",),
        ),
        ProviderField(
            key="snippetChars", label="Zeichen pro Treffer", kind=KIND_NUMBER, default="250",
            description="Zeichen pro Treffer", info="Erlaubt 0-4000, Schritt 50.",
        ),
        ProviderField(
            key="toolMaxChars", label="Zeichenbudget Tool-Antwort", kind=KIND_NUMBER, default="6000",
            description="Zeichenbudget einer Tool-Antwort", info="Erlaubt 200-200000, Schritt 100.",
        ),
        ProviderField(
            key="includeSources", label="Nur diese Quellen", kind=KIND_TEXT, default="",
            description="Nur diese Quellen, Komma-Liste (leer = alle)",
            placeholder="skill,reference,manual",
        ),
        ProviderField(
            key="prefetchExcludeOrigins", label="Prefetch: Origins ausschliessen",
            kind=KIND_TEXT, default="session:,delegation:,plan_follow/",
            description="Prefetch: Origins mit diesen Praefixen ueberspringen (Komma-Liste, leer = aus)",
            info="Betrifft nur den automatischen Prefetch; die Tool-Suche filtert nicht.",
            placeholder="session:,delegation:,plan_follow/",
        ),
        ProviderField(
            key="answerTypeBoost", label="Antworttyp-Boost", kind=KIND_BOOL, default="true",
            description="Treffer nach Antworttyp umsortieren",
        ),
        ProviderField(
            key="snippetAnchor", label="Snippet-Anker", kind=KIND_SELECT, default="coverage",
            description="Fenster-Anker im Snippet: coverage (Termzahl) oder seltenheit",
            options=(
                ProviderFieldOption("coverage", "coverage", "Termzahl im Fenster (Standard)"),
                ProviderFieldOption("seltenheit", "seltenheit",
                                    "Gewichtung nach Seltenheit im Kandidaten-Set"),
            ),
            env_fallbacks=("FTS5_SNIPPET_ANCHOR",),
        ),
        ProviderField(
            key="answerTypeAnchor", label="Antworttyp-Anker", kind=KIND_BOOL, default="true",
            description="Snippet-Fenster an den Antworttyp haengen (Port/Unit/Pfad)",
        ),
        ProviderField(
            key="queryNormalize", label="Anfragen normalisieren", kind=KIND_BOOL, default="true",
            description="Anfragen normalisieren (System-Bloecke entfernen)",
        ),
        ProviderField(
            key="profileIsolation", label="Profile getrennt halten", kind=KIND_BOOL, default="false",
            description="Profile getrennt halten",
            info="true = eigene Store-Datei pro Profil (<hermes_home>/fts5_memory/memory.db).",
        ),
        ProviderField(
            key="queryLog", label="Anfragen protokollieren", kind=KIND_BOOL, default="true",
            description="Anfragen protokollieren (Grundlage fuer den Miss-Report)",
        ),
    ),
)
