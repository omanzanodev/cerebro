#!/usr/bin/env python3
"""Tests de Cerebro. Ejecutar: cd ~/cerebro && python3 -m unittest -v test_cerebro.py"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="cerebro-test-"))
VAULT = TMP / "vault"
VAULT.mkdir()
os.environ["CEREBRO_VAULTS"] = str(VAULT)
os.environ["CEREBRO_DB"] = str(TMP / "index.db")
os.environ["CEREBRO_TRASH"] = str(TMP / "trash")
os.environ["CEREBRO_TOKEN_FILE"] = str(TMP / "token")
os.environ["CEREBRO_LOGS"] = str(TMP / "logs")
sys.path.insert(0, str(Path(__file__).parent))

import cerebro  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        for p in VAULT.rglob("*.md"):
            p.unlink()
        cerebro.init_db()
        cerebro.scan(False)


class TestUtilidades(Base):
    def test_slugify_acentos(self):
        self.assertEqual(cerebro.slugify("Ñandú y acción"), "nandu-y-accion")

    def test_parse_tags(self):
        meta = cerebro.parse_front("---\ntipo: nota\ntags: [a, b, c]\n---\n# T\n")
        self.assertEqual(cerebro.parse_tags(meta), ["a", "b", "c"])

    def test_titulo_desde_h1(self):
        p = VAULT / "x.md"
        p.write_text("---\ntipo: nota\n---\n# Título real\n\ncuerpo\n")
        self.assertEqual(cerebro.note_title(p, p.read_text()), "Título real")


class TestCaptura(Base):
    def test_capture_y_busqueda(self):
        r = cerebro.capture("Esto habla de zanahorias azules.", "Zanahorias", ["test"], "test")
        self.assertTrue(Path(r["path"]).exists())
        txt = Path(r["path"]).read_text()
        self.assertIn("tipo: captura", txt)
        self.assertIn("# Zanahorias", txt)
        hits = cerebro.search("zanahorias")
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["title"], "Zanahorias")

    def test_sin_duplicar_titulo(self):
        r = cerebro.capture("# Ya tiene titulo\n\ncuerpo", "Ya tiene titulo")
        txt = Path(r["path"]).read_text()
        self.assertEqual(txt.count("# Ya tiene titulo"), 1)

    def test_capture_vacio(self):
        with self.assertRaises(ValueError):
            cerebro.capture("   ")


class TestEdicion(Base):
    def test_rename_actualiza_wikilinks(self):
        a = cerebro.capture("nota a", "Nota A")["path"]
        b = cerebro.capture("ver [[Nota A]] y [[nota-a|alias]]", "Nota B")["path"]
        r = cerebro.rename(a, "Nota Renombrada", force=True)
        txt = Path(b).read_text()
        self.assertIn("[[Nota Renombrada]]", txt)
        self.assertIn("[[Nota Renombrada|alias]]", txt)
        self.assertTrue(Path(r["path"]).exists())

    def test_delete_a_papelera(self):
        p = cerebro.capture("temporal", "Temporal")["path"]
        r = cerebro.delete(p, force=True)
        self.assertFalse(Path(p).exists())
        self.assertTrue(Path(r["trash"]).exists())

    def test_raw_inmutable_bloquea(self):
        p = cerebro.capture("original raw", "Raw Test")["path"]
        with self.assertRaises(ValueError):
            cerebro.save(p, "---\ninmutable: true\n---\n# cambiada\n")
        with self.assertRaises(ValueError):
            cerebro.delete(p)
        cerebro.delete(p, force=True)

    def test_save_fuera_del_vault(self):
        with self.assertRaises(ValueError):
            cerebro.save("/etc/passwd", "x")

    def test_scan_incremental(self):
        cerebro.capture("hola", "Hola")
        self.assertEqual(cerebro.scan(True)["cambiadas"], 0)
        (VAULT / "nuevo.md").write_text("# Nuevo\n")
        self.assertEqual(cerebro.scan(True)["cambiadas"], 1)


class TestIndice(Base):
    def test_tags_y_arbol(self):
        cerebro.capture("con etiquetas", "Con Etiquetas", ["alfa", "beta"])
        self.assertIn("alfa", [t["tag"] for t in cerebro.tags()])
        self.assertTrue(any(f["n"] >= 1 for f in cerebro.tree()))

    def test_backlinks(self):
        a = cerebro.capture("destino", "Destino")["path"]
        cerebro.capture("voy a [[Destino]]", "Origen")
        n = cerebro.note(a)
        self.assertEqual(len(n["backlinks"]), 1)


if __name__ == "__main__":
    unittest.main()
