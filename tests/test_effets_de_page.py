# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Miguel
"""
Tests de « Effets de page », sans GIMP.

    python3 -m unittest discover -s tests -t tests              moteur seul
    xvfb-run -a python3 -m unittest discover -s tests -t tests  moteur + greffon + fenêtre

Les tests du greffon demandent PyGObject et GTK 3 ; ceux de la fenêtre, un
écran réel ou virtuel. Ils sont sautés, en le disant, quand cela manque.
"""
import ast
import json
import os
import sys
import tempfile
import time
import types
import unittest

os.environ["LANGUAGE"] = "fr"               # les tests lisent les textes français
RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, RACINE)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import cairo  # noqa: E402
import effets_de_page_core as core  # noqa: E402

try:
    import faux_gimp
    PROFIL = tempfile.mkdtemp(prefix="faux-profil-gimp-")
    greffon, Gimp = faux_gimp.charger("effets-de-page.py", PROFIL)
    from gi.repository import Gdk, Gtk
    RAISON = None
except Exception as e:  # noqa: BLE001 — PyGObject ou GTK 3 absents
    greffon = None
    RAISON = "PyGObject / GTK 3 indisponibles (%s)" % e

EFFETS = [k for k, _n in core.EFFETS]
W, H = 300, 200


def reglages(**k):
    return core.normalize(k)


def octets(surf, x, y):
    """Pixel BGRA d'une surface ARGB32."""
    surf.flush()
    i = y * surf.get_stride() + x * 4
    return tuple(bytes(surf.get_data()[i:i + 4]))


def masque(surf, x, y):
    surf.flush()
    return bytes(surf.get_data())[y * surf.get_stride() + x]


def unie(w, h, rgb, a=1.0):
    s = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(s)
    c.set_source_rgba(*rgb, a)
    c.paint()
    s.flush()
    return s


class Moteur(unittest.TestCase):
    def test_reglages_complets_et_bornes(self):
        p = core.normalize({"taille": 500, "ombre": -3, "couleur": [2, -1, 0.5], "inconnu": 1,
                            "_date": "x", "graine": 12.7})
        self.assertEqual(set(p) - {"_date"}, set(core.DEFAULTS))
        self.assertEqual((p["taille"], p["ombre"], p["graine"]), (core.TAILLE_MAX, 0.0, 12))
        self.assertEqual(p["couleur"], [1.0, 0.0, 0.5, 1.0])

    def test_mauvaises_valeurs_ignorees(self):
        p = core.normalize({"taille": "large", "effet": "autre", "coin": ["bd"], "couleur": "rouge",
                            "ombre": float("nan"), "x": None})
        self.assertEqual(p, core.DEFAULTS)
        self.assertIsNot(p["couleur"], core.DEFAULTS["couleur"])

    def test_peu_de_reglages(self):
        """La promesse du greffon : six réglages visibles et un bouton, pas trente."""
        self.assertLessEqual(len(set(core.DEFAULTS) - set(core.SOURIS_KEYS)), 7)

    def test_le_coin_choisi_se_decouvre_et_lui_seul(self):
        ou = {"hg": (2, 2), "hd": (W - 3, 2), "bg": (2, H - 3), "bd": (W - 3, H - 3)}
        for effet in ("tourne", "arrache"):
            for coin in ou:
                m = core.dessine_masque(core.prepare(reglages(effet=effet, coin=coin), W, H))
                for autre, (x, y) in ou.items():
                    self.assertEqual(masque(m, x, y), 0 if autre == coin else 255, (effet, coin, autre))

    def test_quatre_coins(self):
        for effet in ("tourne", "arrache"):
            scene = core.prepare(reglages(effet=effet, coin="tous", taille=100), W, H)
            self.assertTrue(scene["info"]["limite"])
            m = core.dessine_masque(scene)
            for x, y in ((2, 2), (W - 3, 2), (2, H - 3), (W - 3, H - 3)):
                self.assertEqual(masque(m, x, y), 0)
            for x, y in ((W // 2, H // 2), (W // 2, 2), (2 if effet == "tourne" else 20, H // 2)):
                self.assertEqual(masque(m, x, y), 255, (effet, x, y))

    def test_plus_grand_decouvre_plus(self):
        for effet in EFFETS:
            vus = [sum(bytes(core.dessine_masque(core.prepare(
                reglages(effet=effet, taille=t), W, H)).get_data())) for t in (15, 30, 60)]
            self.assertGreater(vus[0], vus[1], effet)
            self.assertGreater(vus[1], vus[2], effet)

    def test_le_coin_arrive_sous_la_souris(self):
        for coin, (cx, cy) in core.POSITION_COINS.items():
            x, y = W * (0.6 if cx else 0.4), H * (0.55 if cy else 0.45)
            p = core.saisit(reglages(), x, y, W, H, coin)
            self.assertEqual(p["coin"], coin)
            dos = core.prepare(p, W, H)["rabats"][0]["dos"]
            self.assertLess(min(abs(a - x) + abs(b - y) for a, b in dos), 1.0, coin)

    def test_la_souris_place_le_trou(self):
        p = core.saisit(reglages(effet="trou", taille=20), 60, 150, W, H)
        m = core.dessine_masque(core.prepare(p, W, H))
        self.assertEqual((masque(m, 60, 150), masque(m, 150, 100)), (0, 255))

    def test_coin_proche(self):
        self.assertEqual([core.coin_proche(x, y, W, H) for x, y in ((1, 1), (299, 1), (1, 199), (299, 199))],
                         ["hg", "hd", "bg", "bd"])

    def test_meme_graine_meme_dechirure(self):
        for effet in core.UTILE["graine"]:
            a, b, c = [bytes(core.dessine_masque(core.prepare(
                reglages(effet=effet, graine=g), W, H)).get_data()) for g in (3, 3, 4)]
            self.assertEqual(a, b, effet)
            self.assertNotEqual(a, c, effet)

    def test_meme_forme_a_toutes_les_definitions(self):
        """Une image quatre fois plus définie donne la même découpe."""
        for effet in EFFETS:
            p = reglages(effet=effet)
            a = bytes(core.dessine_masque(core.prepare(p, W, H)).get_data())
            b = bytes(core.dessine_masque(core.prepare(p, W * 4, H * 4), 0.25).get_data())
            ecart = sum(abs(x - y) for x, y in zip(a, b)) / 255.0 / (W * H)
            self.assertLess(ecart, 0.01, effet)

    def test_la_frange_borde_la_dechirure(self):
        p = reglages(effet="trou", taille=60)
        surf, x, y = core.dessine_papier(core.prepare(p, W, H), p)
        self.assertEqual((x, y), (0, 0))
        self.assertEqual(octets(surf, W // 2, H // 2)[3], 0, "rien au fond du trou")
        self.assertEqual(octets(surf, 3, 3)[3], 0, "rien sous une image restée entière")
        self.assertGreater(max(bytes(surf.get_data())[3::4]), 250)

    def test_ombre_a_zero(self):
        for effet in EFFETS:
            p = reglages(effet=effet, ombre=0)
            self.assertIsNone(core.dessine_ombre(core.prepare(p, W, H), p))

    def test_ombre_de_dechirure_reste_dans_la_page(self):
        for effet in ("arrache", "bords", "trou"):
            p = reglages(effet=effet, ombre=100)
            surf, x, y = core.dessine_ombre(core.prepare(p, W, H), p)
            self.assertEqual((x, y, surf.get_width(), surf.get_height()), (0, 0, W, H))

    def test_ombre_au_fond_de_la_dechirure(self):
        """L'ombre se voit dans la partie découverte, et jamais sur le papier resté en place."""
        for effet in core.UTILE["graine"]:
            p = reglages(effet=effet, ombre=100, coin="bd", taille=50)
            scene = core.prepare(p, W, H)
            scene["porte_ombre"] = []               # sans l'ombre du rabat ni du rouleau
            surf, _x, _y = core.dessine_ombre(scene, p)
            papier = cairo.ImageSurface(cairo.FORMAT_A8, W, H)
            core._region(cairo.Context(papier), scene, scene["papier"])
            papier.flush()
            pas, plein = papier.get_stride(), bytes(papier.get_data())
            ombre = bytes(surf.get_data())[3::4]
            dedans = [ombre[y * W + x] for y in range(H) for x in range(W) if plein[y * pas + x] == 0]
            dessus = [ombre[y * W + x] for y in range(H) for x in range(W) if plein[y * pas + x] == 255]
            self.assertGreater(max(dedans), 100, effet)
            self.assertLessEqual(max(dessus), 1, effet)

    def test_composition(self):
        rouge, vert = unie(W, H, (1, 0, 0)), unie(W, H, (0, 1, 0))
        p = reglages(effet="trou", ombre=0, taille=50)
        s = core.compose(core.prepare(p, W, H), p, rouge, vert)
        self.assertEqual(octets(s, W // 2, H // 2), (0, 255, 0, 255), "on voit le dessous")
        self.assertEqual(octets(s, 3, 3), (0, 0, 255, 255), "le reste est la photo")
        s = core.compose(core.prepare(p, 100, 80), p, rouge, None, (100, 60))
        self.assertEqual(octets(s, 150, 100)[3], 0, "sans dessous : transparent")
        self.assertEqual(octets(s, 20, 20), (0, 0, 255, 255), "hors de la sélection : intact")

    def test_une_photo_transparente_le_reste(self):
        for effet in EFFETS:
            p = reglages(effet=effet, ombre=0)
            s = core.compose(core.prepare(p, W, H), p, unie(W, H, (0, 0, 0), 0.0))
            self.assertEqual(octets(s, 30, 50)[3], 0, effet)

    def test_extremes_sans_planter(self):
        for effet in EFFETS:
            for taille in (0, 100):
                for w, h in ((16, 16), (900, 20), (20, 900)):
                    for x in (0, 100):
                        p = reglages(effet=effet, taille=taille, inclinaison=40, coin="hg", x=x, y=x)
                        s = core.compose(core.prepare(p, w, h), p, unie(w, h, (1, 1, 1)))
                        self.assertEqual((s.get_width(), s.get_height()), (w, h))

    def test_page_trop_petite_est_dite(self):
        scene = core.prepare(reglages(), 8, 300)
        self.assertIn("trop petite", core.summary(scene, reglages(), True))

    def test_la_ligne_d_etat_parle_du_dessous(self):
        scene = core.prepare(reglages(), W, H)
        self.assertIn("transparent", core.summary(scene, reglages(), False))
        self.assertNotIn("transparent", core.summary(scene, reglages(), True))

    def test_garde_fou_de_duree(self):
        p = reglages(effet="tourne_dechire", coin="tous")
        t = time.time()
        core.compose(core.prepare(p, 4000, 3000), p, unie(4000, 3000, (1, 0, 0)))
        self.assertLess(time.time() - t, 20)


class Langue(unittest.TestCase):
    def test_detection(self):
        self.assertEqual(core.detect_language({"LANGUAGE": "fr_CA:en"}), "fr")
        self.assertEqual(core.detect_language({"LANG": "de_DE.UTF-8"}), "en")

    def test_tout_est_traduit(self):
        """Chaque texte passé à _() a sa version anglaise, avec les mêmes variables."""
        textes = [n for liste in (core.EFFETS, core.COINS) for _k, n in liste] + list(core.AIDES.values())
        for nom in ("effets-de-page.py", "effets_de_page_core.py"):
            with open(os.path.join(RACINE, nom), encoding="utf-8") as f:
                arbre = ast.parse(f.read())
            for n in ast.walk(arbre):
                if (isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_"
                        and isinstance(n.args[0], ast.Constant)):
                    textes.append(n.args[0].value)
        self.assertGreater(len(textes), 50)
        for t in textes:
            self.assertIn(t, core.EN)
            self.assertEqual(t.count("%s"), core.EN[t].count("%s"))
            self.assertEqual(t.count("%d"), core.EN[t].count("%d"))


def lancer(image, calque=None, **settings):
    proc = greffon.EffetsDePage().do_create_procedure(greffon.PROC)
    return proc.run_func(proc, Gimp.RunMode.NONINTERACTIVE, image,
                         [calque] if calque else image.get_selected_layers(),
                         faux_gimp.FauxConfig(settings=json.dumps(settings)), None)


def profil_neuf():
    faux_gimp.MESSAGES.clear()
    faux_gimp.HORS_GROUPE.clear()
    for nom in (greffon.LAST_FILE, greffon.LOG_FILE):
        if os.path.exists(os.path.join(PROFIL, nom)):
            os.remove(os.path.join(PROFIL, nom))


@unittest.skipIf(greffon is None, RAISON)
class Greffon(unittest.TestCase):
    def setUp(self):
        profil_neuf()
        self.pixels = bytes((200, 80, 40, 255)) * (120 * 80)
        self.image, self.photo = faux_gimp.image_avec_calque(self.pixels, 120, 80)
        self.photo.set_offsets(7, 3)

    def noms(self):
        return [c.get_name().replace("Effets de page : ", "") for c in self.image.layers]

    def test_enregistrement(self):
        proc = greffon.EffetsDePage().do_create_procedure(greffon.PROC)
        self.assertEqual(proc.menu_paths, ["<Image>/Filters/Decor/"])
        self.assertEqual(proc.menu_label, "_Effets de page…")
        self.assertEqual(list(proc.arguments), ["settings"])

    def test_calques_crees_par_effet(self):
        attendu = {"tourne": ["rabat", "ombre", "page", "Photo"],
                   "tourne_dechire": ["rabat", "ombre", "page", "papier", "Photo"],
                   "bande": ["rabat", "ombre", "page", "papier", "Photo"]}
        for effet in EFFETS:
            self.setUp()
            statut, _e = lancer(self.image, effet=effet)
            self.assertEqual(statut, Gimp.PDBStatusType.SUCCESS)
            self.assertEqual(self.noms(), attendu.get(effet, ["ombre", "page", "papier", "Photo"]))
            self.assertEqual(faux_gimp.MESSAGES, [])

    def test_original_intact_et_une_seule_annulation(self):
        lancer(self.image, effet="trou")
        self.assertEqual(self.photo.buffer.data, bytearray(self.pixels))
        self.assertIsNone(self.photo.get_mask())
        self.assertFalse(self.photo.get_visible())
        self.assertEqual((self.image.undo_depth, self.image.undo_groups), (0, 1))
        self.assertEqual(faux_gimp.HORS_GROUPE, [])
        page = self.image.layers[1]
        self.assertEqual(page.get_offsets(), (True, 7, 3))
        self.assertEqual(page.buffer.data, self.photo.buffer.data, "la page garde tous ses pixels")
        self.assertFalse(page.edit_mask)
        self.assertEqual(self.image.get_selected_layers(), [page])

    def test_modification_sur_place(self):
        lancer(self.image, effet="tourne")
        rabat, ombre, page = self.image.layers[:3]
        page.buffer.data[0] = 1                 # retouche de l'utilisateur
        for depart in (rabat, ombre, page):     # n'importe quel calque de l'effet convient
            avant = bytes(page.mask.buffer.data)
            lancer(self.image, depart, effet="bande", x=60, taille=30 if depart is rabat else 50)
            self.assertEqual(self.noms(), ["rabat", "ombre", "page", "papier", "Photo"])
            self.assertIs(self.image.layers[0], rabat)
            self.assertIs(self.image.layers[2], page)
            if depart is not page:
                self.assertNotEqual(bytes(page.mask.buffer.data), avant)
        self.assertEqual(page.buffer.data[0], 1)
        lancer(self.image, page, effet="trou")
        self.assertEqual(self.noms(), ["ombre", "page", "papier", "Photo"], "plus de rabat")
        self.assertEqual(greffon.read_parasite(page)["effet"], "trou")

    def test_deux_effets_ne_se_melangent_pas(self):
        lancer(self.image, effet="tourne")
        lancer(self.image, self.photo, effet="trou")
        premier = self.image.layers[0]
        lancer(self.image, premier, effet="tourne", coin="hg")
        self.assertEqual(self.noms(), ["rabat", "ombre", "page", "ombre", "page", "papier", "Photo"])

    def test_page_supprimee(self):
        lancer(self.image, effet="tourne")
        self.image.remove_layer(self.image.layers[2])
        statut, err = lancer(self.image, self.image.layers[0])
        self.assertEqual(statut, Gimp.PDBStatusType.EXECUTION_ERROR)
        self.assertIn("n'existe plus", err.message)

    def test_selection_delimite_la_page(self):
        sel = bytearray(self.image.w * self.image.h)
        for y in range(20, 60):
            for x in range(40, 100):
                sel[y * self.image.w + x] = 255
        self.image.select(bytes(sel))
        lancer(self.image, effet="tourne", coin="hg", taille=50)
        m = self.image.layers[2].mask.buffer.data
        self.assertEqual(m[(20 - 3 + 1) * 120 + 40 - 7 + 1], 0, "le coin de la sélection est soulevé")
        self.assertEqual(m[0], 255, "le coin du calque est intact")
        self.assertFalse(self.image.selection_empty, "la sélection est remise")
        self.assertEqual(bytes(self.image.selection.buffer.data), bytes(sel))

    def test_selection_hors_du_calque(self):
        sel = bytearray(self.image.w * self.image.h)
        sel[0] = 255
        self.image.select(bytes(sel))
        statut, err = lancer(self.image)
        self.assertEqual(statut, Gimp.PDBStatusType.EXECUTION_ERROR)
        self.assertIn("en dehors", err.message)

    def test_masque_existant_applique_a_la_copie(self):
        self.photo.add_mask(faux_gimp.FauxMask(120, 80, bytes(120 * 40) + b"\xff" * (120 * 40)))
        lancer(self.image, effet="tourne")
        page = self.image.layers[2]
        self.assertEqual((page.buffer.data[3], page.buffer.data[-1]), (0, 255))
        self.assertIsNotNone(self.photo.get_mask())

    def test_refus_utiles(self):
        self.photo.groupe = True
        self.assertIn("groupe", lancer(self.image)[1].message)
        self.photo.groupe = False
        self.image.indexee = True
        self.assertIn("RVB", lancer(self.image)[1].message)
        self.assertEqual((self.noms(), self.image.undo_groups), (["Photo"], 0))

    def test_echec_sans_trace(self):
        reel = greffon.write_layer
        greffon.write_layer = lambda *a: (_ for _ in ()).throw(RuntimeError("panne"))
        try:
            statut, err = lancer(self.image)
        finally:
            greffon.write_layer = reel
        self.assertEqual(statut, Gimp.PDBStatusType.EXECUTION_ERROR)
        self.assertIn("panne", err.message)
        self.assertEqual((self.noms(), self.photo.get_visible(), self.image.undo_depth), (["Photo"], True, 0))
        self.assertTrue(os.path.isfile(os.path.join(PROFIL, greffon.LOG_FILE)))

    def test_finition_ratee_garde_les_calques(self):
        reel = greffon.write_parasite
        greffon.write_parasite = lambda *a: (_ for _ in ()).throw(RuntimeError("panne"))
        try:
            statut, _err = lancer(self.image, effet="tourne")
        finally:
            greffon.write_parasite = reel
        self.assertEqual(statut, Gimp.PDBStatusType.SUCCESS)
        self.assertEqual(len(self.image.layers), 4)
        self.assertIn("panne", faux_gimp.MESSAGES[0])

    def test_derniers_reglages_sans_cle_privee(self):
        lancer(self.image, effet="trou", taille=22)
        last = greffon.load_json(greffon.LAST_FILE, None)
        self.assertEqual(set(last), set(core.DEFAULTS))
        self.assertEqual(last["taille"], 22.0)

    def test_dessous(self):
        fond = faux_gimp.FauxLayer(self.image, "Fond", 140, 90, bytes((0, 0, 250, 255)) * (140 * 90))
        self.image.insert_layer(fond, None, 1)
        s = greffon.read_below(self.image, self.photo, [], 120, 80)
        self.assertEqual(octets(s, 5, 5), (250, 0, 0, 255))
        fond.set_visible(False)
        self.assertIsNone(greffon.read_below(self.image, self.photo, [], 120, 80))
        self.assertEqual(self.noms(), ["Photo", "Fond"])


def vider():
    while Gtk.events_pending():
        Gtk.main_iteration()


@unittest.skipIf(greffon is None, RAISON)
@unittest.skipUnless(greffon is not None and Gdk.Display.get_default() is not None,
                     "pas d'écran : lancez les tests avec xvfb-run -a")
class Fenetre(unittest.TestCase):
    def setUp(self):
        profil_neuf()
        self.dlg = greffon.Dialogue(unie(W, H, (1, 0, 0)), None, (0, 0, W, H), {})
        vider()

    def tearDown(self):
        if self.dlg.timer:
            greffon.GLib.source_remove(self.dlg.timer)
        self.dlg.dlg.destroy()
        vider()

    def souris(self, x, y):
        s, x0, y0 = self.dlg._cadre()
        return types.SimpleNamespace(button=1, x=x0 + x * s, y=y0 + y * s)

    def test_chaque_reglage_a_son_widget(self):
        self.assertEqual(set(core.DEFAULTS) - set(core.SOURIS_KEYS), set(self.dlg.widgets))
        self.assertEqual(list(self.dlg.boutons), EFFETS)

    def test_aller_retour_et_recalcul(self):
        self.dlg.widgets["taille"][1].set_value(60)
        self.assertEqual(self.dlg.p["taille"], 60)
        self.assertIsNotNone(self.dlg.timer)

    def test_une_couleur_ne_relance_pas_le_calcul(self):
        avant = self.dlg.prep
        self.dlg._set("couleur", [1.0, 0.0, 0.0, 1.0])
        self.dlg._refresh()
        self.assertIs(self.dlg.prep, avant)
        self.dlg._set("taille", 80.0)
        self.dlg._refresh()
        self.assertIsNot(self.dlg.prep, avant)

    def test_vignettes_et_grises(self):
        for effet, bouton in self.dlg.boutons.items():
            bouton.set_active(True)
            self.assertEqual(self.dlg.p["effet"], effet)
            for cle, effets in core.UTILE.items():
                self.assertEqual(self.dlg.rows[cle][-1].get_sensitive(), effet in effets, (effet, cle))

    def test_geste_sur_un_coin(self):
        self.dlg._on_press(None, self.souris(20, 20))
        self.dlg._on_motion(None, self.souris(120, 80))
        self.dlg._on_release(None, None)
        self.assertEqual(self.dlg.p["coin"], "hg")
        self.assertAlmostEqual(self.dlg.p["taille"], 40.0, delta=1.0)
        self.assertEqual(self.dlg.widgets["coin"][1].get_active_id(), "hg")
        self.assertAlmostEqual(self.dlg.widgets["taille"][1].get_value(), 40.0, delta=1.0)
        avant = dict(self.dlg.p)
        self.dlg._on_motion(None, self.souris(200, 150))
        self.assertEqual(self.dlg.p, avant, "bouton relâché : plus rien ne bouge")

    def test_reinitialisation_garde_l_effet(self):
        self.dlg.boutons["trou"].set_active(True)
        self.dlg.widgets["taille"][1].set_value(70)
        self.dlg._on_reset(None)
        self.assertEqual(self.dlg.p, dict(core.DEFAULTS, effet="trou"))

    def test_autre_dechirure(self):
        g = self.dlg.p["graine"]
        self.dlg._on_tirage(None)
        self.assertNotEqual(self.dlg.p["graine"], g)

    def test_une_erreur_s_affiche_sans_fermer(self):
        reel = core.prepare
        core.prepare = lambda *a: (_ for _ in ()).throw(RuntimeError("panne"))
        try:
            self.dlg._set("taille", 77.0)
            self.dlg._refresh()
        finally:
            core.prepare = reel
        self.assertIn("panne", self.dlg.status.get_text())


if __name__ == "__main__":
    unittest.main()
