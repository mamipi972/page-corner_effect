# -*- coding: utf-8 -*-
# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 Miguel
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
"""
Moteur du greffon « Effets de page » pour GIMP 3.

Indépendant de GIMP : n'utilise que la bibliothèque standard et pycairo.

Tout est géométrique, en pixels de la page : `prepare` calcule les contours
(partie visible de l'image, papier, rabat, rouleau), puis les fonctions
`dessine_…` les rendent à n'importe quelle échelle. L'aperçu et le résultat
partent donc des mêmes contours.

Le coin qui tourne : la feuille est plate jusqu'à une ligne de pli, s'enroule
autour d'un cylindre de rayon r, puis se rabat à plat. Un point à la distance d
au-delà du pli se voit à r·sin(d/r) tant que d <= πr, puis à πr − d.

La déchirure : deux contours irréguliers voisins, celui de l'image et celui du
papier. L'écart entre les deux est la frange blanche. Le relief est un bruit
tiré d'une graine : même numéro, même déchirure.

Ligne de commande (pour essayer sans GIMP, image PNG seulement) :
    python3 effets_de_page_core.py photo.png sortie.png [--dessous autre.png]
                                 [--reglages '{"effet": "trou"}']
"""
import json
import math
import os
import random
import sys

import cairo

VERSION = "2.0"


# --------------------------------------------------------------------------
# Langue : français si GIMP (ou le système) est en français, anglais sinon
# --------------------------------------------------------------------------
def detect_language(env=None):
    """
    « fr » ou « en ». GIMP transmet sa langue d'interface aux greffons par la variable
    LANGUAGE ; à défaut on lit les autres variables, puis la langue du système.
    """
    env = os.environ if env is None else env
    for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
        v = (env.get(var) or "").split(":")[0].strip().lower()
        if v and v not in ("c", "posix", "c.utf-8"):
            return "fr" if v.startswith("fr") else "en"
    if env is os.environ:
        try:                                            # Windows : langue de l'interface
            import ctypes
            lid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            return "fr" if (lid & 0x3FF) == 0x0C else "en"
        except Exception:
            pass
        try:
            import locale
            loc = (locale.getlocale()[0] or "").lower()
            if loc:
                return "fr" if loc.startswith("fr") else "en"
        except Exception:
            pass
    return "en"


LANGUE = detect_language()


def _(texte):
    """Texte dans la langue de l'interface (le français est la langue des sources)."""
    if LANGUE == "fr":
        return texte
    return EN.get(texte, texte)


# --------------------------------------------------------------------------
# Réglages : une seule définition, lue par la fenêtre, les tests et la documentation
# --------------------------------------------------------------------------
DEFAULTS = {
    "effet": "tourne",                 # voir EFFETS
    "coin": "bd",                      # voir COINS
    "taille": 35.0,                    # importance de l'effet (%), voir AIDE_TAILLE
    "inclinaison": 0.0,                # degrés, autour de la diagonale (ou rotation du trou)
    "couleur": [0.98, 0.98, 0.965, 1.0],   # papier : dos de la page et frange déchirée
    "ombre": 55.0,                     # force des ombres (%)
    "graine": 7,                       # forme de la déchirure
    "x": 50.0,                         # centre du trou, ou avancée de la bande (% de la largeur)
    "y": 50.0,                         # centre du trou ou de la bande (% de la hauteur)
}

EFFETS = [("tourne", "Coin qui tourne"),
          ("tourne_dechire", "Coin et bords déchirés"),
          ("arrache", "Coin arraché"),
          ("bords", "Bords déchirés"),
          ("trou", "Trou déchiré"),
          ("bande", "Bande arrachée")]
COINS = [("bd", "En bas à droite"), ("bg", "En bas à gauche"),
         ("hd", "En haut à droite"), ("hg", "En haut à gauche"),
         ("tous", "Les quatre coins")]
POSITION_COINS = {"hg": (0, 0), "hd": (1, 0), "bg": (0, 1), "bd": (1, 1)}

# Réglages qui changent les contours ; les autres ne touchent que le dessin.
GEOMETRY_KEYS = ("effet", "coin", "taille", "inclinaison", "graine", "x", "y")
# Réglages donnés à la souris dans l'aperçu : ils n'ont pas de curseur.
SOURIS_KEYS = ("x", "y")

# Effets sur lesquels chaque réglage agit (les autres le grisent)
UTILE = {
    "coin": ("tourne", "tourne_dechire", "arrache"),
    "inclinaison": ("tourne", "tourne_dechire", "arrache", "trou"),
    "graine": ("tourne_dechire", "arrache", "bords", "trou", "bande"),
}

TAILLE_MIN, TAILLE_MAX = 3.0, 100.0    # %
INCLINAISON_MAX = 40.0                 # degrés, de part et d'autre
GRAINE_MAX = 99999
COTE_MIN = 16                          # px : en dessous, la page est trop petite
PART_COTE_TOUS = 0.48                  # quatre coins : chacun prend 48 % d'un côté au plus
RAYON_MAX = 0.12                       # rayon du rouleau : 12 % du petit côté au plus
PART_ARRACHEE = 0.5                    # coin arraché : 100 % = la moitié de la diagonale
DENTS_BORDS = 0.12                     # bords à 100 % : dents de 12 % du petit côté
ROTATION_TROU = -20.0                  # degrés : le trou est penché d'origine
FORME_TROU = 0.42                      # hauteur du trou / sa largeur
# Ligne d'état : le geste à faire dans l'aperçu
AIDES = {
    "tourne": "Attrapez un coin dans l'aperçu et tirez-le.",
    "tourne_dechire": "Attrapez un coin dans l'aperçu et tirez-le.",
    "arrache": "Attrapez un coin dans l'aperçu et tirez-le.",
    "bords": "Réglez la profondeur des dents avec la Taille.",
    "trou": "Cliquez dans l'aperçu pour placer le trou.",
    "bande": "Cliquez dans l'aperçu : la bande s'arrache jusqu'à la souris.",
}
# Longueurs de la déchirure, en millièmes du petit côté : même aspect à toute définition
DENTS = 14.0                           # relief d'une déchirure de coin, de trou ou de bande
FRANGE = 11.0                          # largeur de la frange de papier
OCTAVES = [(185.0, 0.50), (63.0, 0.28), (22.0, 0.14), (7.0, 0.09)]   # (longueur d'onde, poids)
PAS_CONTOUR = 3.0                      # écart entre deux points du contour
OMBRE_DECHIRURE = (8.0, 13.0, 13.0)     # décalage x, y et flou de l'ombre du papier
LUMIERE = (-0.42, -0.55, 0.72)         # direction de la lumière (normalisée à 0,1 % près)
FLOU_REDUIT = 3.0                      # px : flou appliqué sur une copie réduite


EN = {
    "Effets de page": "Page effects",
    "_Effets de page…": "Page _effects…",
    "Coin de page qui tourne, papier arraché ou déchiré":
        "Turning page corner, torn-off or ripped paper",
    "Fait tourner, arrache ou déchire la page que forme le calque, dans des "
    "calques séparés. L'original n'est pas modifié. Relancer le greffon sur un "
    "calque créé permet d'en changer les réglages.":
        "Turns, tears off or rips the page formed by the layer, in separate layers. "
        "The original is not modified. Run the plug-in again on a created layer to "
        "change its settings.",
    "_Réglages": "_Settings",
    "Réglages au format JSON (vide : derniers réglages utilisés)":
        "Settings in JSON format (empty: last settings used)",
    " : ": ": ",
    "papier": "paper",
    "page": "page",
    "ombre": "shadow",
    "rabat": "flap",
    "Coin qui tourne": "Turning corner",
    "Coin et bords déchirés": "Corner and torn edges",
    "Coin arraché": "Torn-off corner",
    "Bords déchirés": "Torn edges",
    "Trou déchiré": "Torn hole",
    "Bande arrachée": "Torn strip",
    "En bas à droite": "Bottom right",
    "En bas à gauche": "Bottom left",
    "En haut à droite": "Top right",
    "En haut à gauche": "Top left",
    "Les quatre coins": "All four corners",
    "Attrapez un coin dans l'aperçu et tirez-le.": "Grab a corner in the preview and drag it.",
    "Réglez la profondeur des dents avec la Taille.":
        "Set the depth of the jagged edge with Size.",
    "Cliquez dans l'aperçu pour placer le trou.": "Click in the preview to place the hole.",
    "Cliquez dans l'aperçu : la bande s'arrache jusqu'à la souris.":
        "Click in the preview: the strip tears up to the mouse.",
    "Taille limitée pour que les quatre coins ne se touchent pas.":
        "Size limited so that the four corners do not touch.",
    "Sous la page : transparent. Pour y voir une autre photo, placez-la dans un "
    "calque en dessous.":
        "Under the page: transparent. To see another photo there, put it in a layer "
        "below.",
    "la page est trop petite : il faut au moins %d pixels de côté.":
        "the page is too small: each side must be at least %d pixels.",
    "lecture du calque « %s » : %d octets reçus, %d attendus":
        "reading layer “%s”: %d bytes received, %d expected",
    "la sélection est en dehors du calque : déplacez-la, ou annulez-la avec "
    "Sélection ▸ Aucune.":
        "the selection is outside the layer: move it, or clear it with Select ▸ None.",
    "_Annuler": "_Cancel",
    "_Mettre à jour": "_Update",
    "_Appliquer": "_Apply",
    "<b>Modification de l'effet</b> — ses calques seront mis à jour.":
        "<b>Editing the effect</b> — its layers will be updated.",
    "Coin": "Corner",
    "Vous pouvez aussi attraper directement un coin dans l'aperçu.":
        "You can also grab a corner directly in the preview.",
    "Taille (%)": "Size (%)",
    "Coin : jusqu'où il est tiré. Bords : profondeur des dents. Trou : largeur. "
    "Bande : hauteur.":
        "Corner: how far it is pulled. Edges: depth of the jagged edge. Hole: width. "
        "Strip: height.",
    "Inclinaison (°)": "Tilt (°)",
    "Penche le pli, la ligne arrachée ou le trou.":
        "Tilts the fold, the torn line or the hole.",
    "Ombre (%)": "Shadow (%)",
    "Force des ombres. 0 : aucune ombre.": "Strength of the shadows. 0: no shadow.",
    "Papier": "Paper",
    "Couleur du dos de la page et du bord déchiré":
        "Color of the back of the page and of the torn edge",
    "🎲 Autre déchirure": "🎲 Another tear",
    "Déchire le papier autrement, sans rien changer d'autre":
        "Tears the paper differently, without changing anything else",
    "Réinitialiser": "Reset",
    "Revenir aux réglages d'origine du greffon": "Back to the plug-in's original settings",
    "Erreur : %s: %s": "Error: %s: %s",
    "sélectionnez un seul calque.": "select a single layer.",
    "sélectionnez un calque, pas un canal.": "select a layer, not a channel.",
    "sélectionnez un calque, pas un groupe de calques.": "select a layer, not a layer group.",
    "l'image est en couleurs indexées. Convertissez-la avec Image ▸ Mode ▸ RVB, "
    "puis relancez.":
        "the image uses indexed colors. Convert it with Image ▸ Mode ▸ RGB, then run "
        "again.",
    "le calque « page » de cet effet n'existe plus. Supprimez ses autres calques, "
    "puis relancez sur le calque d'origine.":
        "the “page” layer of this effect no longer exists. Delete its other layers, "
        "then run again on the original layer.",
    "réglages illisibles (%s).": "unreadable settings (%s).",
    "enregistrement des réglages (effet modifiable)": "saving the settings (editable effect)",
    "masquage du calque d'origine": "hiding the original layer",
    "sélection du calque": "selecting the layer",
    " — effet créé, mais :": " — effect created, but:",
    "Détails : %s dans le dossier de profil GIMP.": "Details: %s in the GIMP profile folder.",
}


def summary(scene, p, dessous):
    """Ligne d'état : ce qui sera créé, et ce qui apparaîtra sous la page."""
    if scene["info"]["message"]:
        return "⚠ " + scene["info"]["message"]
    txt = _(AIDES[p["effet"]])
    if scene["info"]["limite"]:
        txt += "\n" + _("Taille limitée pour que les quatre coins ne se touchent pas.")
    if not dessous:
        txt += "\n" + _("Sous la page : transparent. Pour y voir une autre photo, placez-la dans "
                        "un calque en dessous.")
    return txt


def _borne(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def normalize(p):
    """Réglages complets et bornés ; une valeur illisible est remplacée par celle d'origine."""
    out = json.loads(json.dumps(DEFAULTS))
    bornes = {"taille": (TAILLE_MIN, TAILLE_MAX), "ombre": (0.0, 100.0),
              "inclinaison": (-INCLINAISON_MAX, INCLINAISON_MAX),
              "x": (0.0, 100.0), "y": (0.0, 100.0), "graine": (0, GRAINE_MAX)}
    listes = {"effet": dict(EFFETS), "coin": dict(COINS)}
    for k, v in (p or {}).items():
        if k.startswith("_"):
            out[k] = v                                  # clé privée du greffon
        elif k in listes:
            if isinstance(v, str) and v in listes[k]:
                out[k] = v
        elif k == "couleur":
            try:
                c = [_borne(float(x), 0.0, 1.0) for x in v]
                if len(c) in (3, 4) and all(math.isfinite(x) for x in c):
                    out[k] = (c + [1.0])[:4]
            except (TypeError, ValueError):
                pass
        elif k in bornes:
            try:
                f = float(v)
            except (TypeError, ValueError):
                continue
            if math.isfinite(f):
                f = _borne(f, *bornes[k])
                out[k] = int(f) if k == "graine" else f
    return out


# --------------------------------------------------------------------------
# Géométrie de base
# --------------------------------------------------------------------------
def coupe(poly, u, k):
    """Partie du polygone où u·p <= k (Sutherland-Hodgman)."""
    out = []
    for i, (ax, ay) in enumerate(poly):
        bx, by = poly[(i + 1) % len(poly)]
        da = u[0] * ax + u[1] * ay - k
        db = u[0] * bx + u[1] * by - k
        if da <= 0:
            out.append((ax, ay))
        if (da <= 0) != (db <= 0):
            t = da / (da - db)
            out.append((ax + (bx - ax) * t, ay + (by - ay) * t))
    return out


def densifie(poly, pas):
    out = []
    for i, (ax, ay) in enumerate(poly):
        bx, by = poly[(i + 1) % len(poly)]
        m = max(1, int(math.ceil(math.hypot(bx - ax, by - ay) / pas)))
        out += [(ax + (bx - ax) * j / m, ay + (by - ay) * j / m) for j in range(m)]
    return out


def boite(polys, marge=0.0):
    pts = [q for poly in polys for q in poly]
    xs, ys = [q[0] for q in pts], [q[1] for q in pts]
    return min(xs) - marge, min(ys) - marge, max(xs) + marge, max(ys) + marge


# --------------------------------------------------------------------------
# Bruit de la déchirure
# --------------------------------------------------------------------------
class Dechirure:
    """Fonctions de relief tirées d'une graine ; `u` vaut un millième du petit côté."""

    def __init__(self, graine, u):
        self.rand = random.Random(graine)
        self.u = u

    def relief(self, tour=None):
        """f(s) dans [-1, 1] environ ; `tour` : longueur au bout de laquelle f se répète."""
        fns = []
        for onde, poids in OCTAVES:
            onde *= self.u
            n = max(3, int(round(tour / onde))) if tour else 1024
            treillis = [self.rand.random() * 2 - 1 for _i in range(n)]
            fns.append((treillis, n, (n / tour) if tour else 1.0 / onde, poids))

        def f(s):
            v = 0.0
            for treillis, n, freq, poids in fns:
                x = s * freq
                i = math.floor(x)
                t = x - i
                t = t * t * (3 - 2 * t)
                a = treillis[int(i) % n]
                v += (a + (treillis[int(i + 1) % n] - a) * t) * poids
            return v * 1.6
        return f

    def frange(self, tour=None):
        """Largeur de la frange de papier le long du bord, toujours positive."""
        f = self.relief(tour)
        return lambda s: FRANGE * self.u * (0.3 + 0.7 * _borne(f(s) * 0.5 + 0.5, 0.0, 1.0))


def _feuille_dechiree(d, w, h, dents):
    """(contour de l'image, contour du papier) d'une feuille aux quatre bords déchirés."""
    pas = PAS_CONTOUR * d.u
    image, papier = [], []
    # (longueur du côté, point à la position s et à la distance e du bord)
    cotes = [(w, lambda s, e: (s, e)), (h, lambda s, e: (w - e, s)),
             (w, lambda s, e: (w - s, h - e)), (h, lambda s, e: (e, h - s))]
    for longueur, point in cotes:
        rel, fra = d.relief(), d.frange()
        n = max(2, int(math.ceil(longueur / pas)))
        coin = 1.5 * dents + FRANGE * d.u           # les coins sont faits par les côtés voisins
        for i in range(n + 1):
            s = longueur * i / n
            if s < coin or s > longueur - coin:
                continue
            bord = dents * (1 + rel(s))
            papier.append(point(s, max(0.0, bord)))
            image.append(point(s, max(0.0, bord) + fra(s)))
    return image, papier


# --------------------------------------------------------------------------
# Coin qui tourne
# --------------------------------------------------------------------------
def _axe(w, h, coin, inclinaison):
    """Direction unitaire, de l'intérieur de la page vers le coin."""
    cx, cy = POSITION_COINS[coin]
    a = math.atan2((1 if cy else -1) * h, (1 if cx else -1) * w) + math.radians(inclinaison)
    return math.cos(a), math.sin(a)


def _pli(dist, r):
    """Distance du pli au coin pour que le coin se voie déplacé de `dist`."""
    if dist >= math.pi * r:
        return (dist + math.pi * r) / 2.0
    lo, hi = 0.0, math.pi * r
    for _i in range(40):
        m = (lo + hi) / 2.0
        lo, hi = (m, hi) if m - r * math.sin(m / r) < dist else (lo, m)
    return (lo + hi) / 2.0


def _limite_tous(scene, p, u):
    """Distance maximale du pli au coin pour que quatre coins ne se touchent pas."""
    if p["coin"] != "tous":
        return float("inf")
    return PART_COTE_TOUS * min(scene["w"] * abs(u[0]), scene["h"] * abs(u[1]))


def _enroule(poly, u, k, r, pas):
    """Projette un morceau de feuille situé au-delà du pli."""
    out = []
    for x, y in densifie(poly, pas):
        d = u[0] * x + u[1] * y - k
        f = r * math.sin(d / r) if d <= math.pi * r else math.pi * r - d
        out.append((x + (f - d) * u[0], y + (f - d) * u[1]))
    return out


def _tourne(scene, image, papier, p, coin):
    """Soulève un coin. Renvoie les contours (image, papier) qui restent à plat."""
    w, h = scene["w"], scene["h"]
    u = _axe(w, h, coin, p["inclinaison"])
    cx, cy = POSITION_COINS[coin]
    dist = p["taille"] / 100.0 * math.hypot(w, h)
    r = max(1.0, min(RAYON_MAX * min(w, h), dist * 0.2))
    limite = _limite_tous(scene, p, u)
    while _pli(dist, r) > limite and dist > 1.0:
        dist *= 0.97
        r = max(1.0, min(RAYON_MAX * min(w, h), dist * 0.2))
        scene["info"]["limite"] = True
    k = cx * w * u[0] + cy * h * u[1] - _pli(dist, r)
    pas = max(1.0, r / 12.0)
    demi = math.pi * r / 2
    moins_u = (-u[0], -u[1])

    def bande(poly):                        # face avant, de d = 0 au sommet du cylindre
        return coupe(coupe(poly, moins_u, -k), u, k + demi)

    dos = coupe(papier, moins_u, -(k + demi))
    if len(dos) >= 3:
        rabat = _enroule(dos, u, k, r, pas)
        fin = min(u[0] * x + u[1] * y - k for x, y in rabat)
        scene["rabats"].append({"dos": rabat, "u": u, "k": k, "r": r, "fin": min(fin, -1e-3),
                                "avant": _enroule(bande(papier), u, k, r, pas)})
        scene["porte_ombre"].append((rabat, -0.35 * r * u[0], -0.35 * r * u[1], 1.0))
        scene["porte_ombre"].append((rabat, 0.45 * r * u[0], 0.45 * r * u[1], 0.6))
        scene["flou"] = max(scene["flou"], 0.5 * r)
    bout = bande(image)
    if len(bout) >= 3:
        scene["image"]["plus"].append(_enroule(bout, u, k, r, pas))
        scene["papier"]["plus"].append(_enroule(bande(papier), u, k, r, pas))
    # un soupçon au-delà du pli, sous le rabat : aucun filet clair à la jonction
    return coupe(image, u, k + 0.03 * r), coupe(papier, u, k + 0.03 * r)


# --------------------------------------------------------------------------
# Préparation : tous les contours
# --------------------------------------------------------------------------
def prepare(p, w, h):
    """
    Contours de l'effet pour une page de w × h pixels.
    image, papier : {"plus": polygones conservés, "moins": polygones retirés}.
    """
    scene = {"w": w, "h": h, "rabats": [], "rouleau": None, "porte_ombre": [], "flou": 0.0,
             "image": {"plus": [], "moins": []}, "papier": {"plus": [], "moins": []},
             "dechire": p["effet"] != "tourne", "info": {"message": "", "limite": False}}
    if min(w, h) < COTE_MIN:
        scene["info"]["message"] = _("la page est trop petite : il faut au moins %d pixels "
                                     "de côté.") % COTE_MIN
        return scene
    u = min(w, h) / 1000.0
    d = Dechirure(p["graine"], u)
    page = [(0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))]
    image, papier = page, page
    coins = list(POSITION_COINS) if p["coin"] == "tous" else [p["coin"]]
    effet = p["effet"]

    if effet == "bords":
        image, papier = _feuille_dechiree(d, w, h, p["taille"] / 100.0 * DENTS_BORDS * min(w, h) / 2)
    elif effet in ("tourne", "tourne_dechire"):
        if effet == "tourne_dechire":
            image, papier = _feuille_dechiree(d, w, h, DENTS * u)
        for coin in coins:
            image, papier = _tourne(scene, image, papier, p, coin)
    elif effet == "arrache":
        for coin in coins:
            _arrache(scene, d, p, coin)
    elif effet == "trou":
        _trou(scene, d, p)
    elif effet == "bande":
        _bande(scene, d, p)

    scene["image"]["plus"].insert(0, image)
    scene["papier"]["plus"].insert(0, papier)
    return scene


def _arrache(scene, d, p, coin):
    w, h = scene["w"], scene["h"]
    a = _axe(w, h, coin, p["inclinaison"])
    cx, cy = POSITION_COINS[coin]
    diag = math.hypot(w, h)
    dist = p["taille"] / 100.0 * PART_ARRACHEE * diag
    limite = _limite_tous(scene, p, a)
    if dist > limite:
        dist = limite
        scene["info"]["limite"] = True
    rel, fra = d.relief(), d.frange()
    n = int(math.ceil(2 * diag / (PAS_CONTOUR * d.u)))
    mx, my = cx * w - dist * a[0], cy * h - dist * a[1]     # la ligne passe par ce point

    def point(t, s):
        return mx + a[0] * s - a[1] * t, my + a[1] * s + a[0] * t

    trou_i, trou_p = [], []
    for i in range(n + 1):
        t = -diag + 2 * diag * i / n
        s = 1.6 * DENTS * d.u * rel(t + diag)
        trou_p.append(point(t, s))
        trou_i.append(point(t, s - fra(t + diag)))
    loin = [point(diag, 3 * diag), point(-diag, 3 * diag)]
    scene["image"]["moins"].append(trou_i + loin)
    scene["papier"]["moins"].append(trou_p + loin)


def _trou(scene, d, p):
    w, h = scene["w"], scene["h"]
    cx, cy = p["x"] / 100.0 * w, p["y"] / 100.0 * h
    a = max(4.0, p["taille"] / 100.0 * w / 2)
    b = max(4.0, a * FORME_TROU)
    ang = math.radians(ROTATION_TROU + p["inclinaison"])
    ca, sa = math.cos(ang), math.sin(ang)
    tour = math.pi * (3 * (a + b) - math.sqrt((3 * a + b) * (a + 3 * b)))
    rel, fra = d.relief(tour), d.frange(tour)
    n = max(48, int(tour / (PAS_CONTOUR * d.u)))
    trou_i, trou_p = [], []
    for i in range(n):
        t = 2 * math.pi * i / n
        s = tour * i / n
        ex, ey = a * math.cos(t), b * math.sin(t)
        long = math.hypot(ex, ey)
        rp = max(2.0, long + min(1.6 * DENTS * d.u, 0.4 * b) * rel(s))
        for liste, rayon in ((trou_p, rp), (trou_i, rp + fra(s))):
            px, py = ex / long * rayon, ey / long * rayon
            liste.append((cx + px * ca - py * sa, cy + px * sa + py * ca))
    scene["image"]["moins"].append(trou_i)
    scene["papier"]["moins"].append(trou_p)


def _bande(scene, d, p):
    w, h, u = scene["w"], scene["h"], d.u
    x1 = max(0.04, p["x"] / 100.0) * w                  # la bande est arrachée jusqu'ici
    y = p["y"] / 100.0 * h
    demi = p["taille"] / 100.0 * h / 2
    dents = min(DENTS * u, demi * 0.6)
    rels, fras = (d.relief(), d.relief()), (d.frange(), d.frange())
    n = max(2, int(math.ceil(x1 / (PAS_CONTOUR * u))))
    xs = [-2.0 + (x1 + 2.0) * i / n for i in range(n + 1)]

    def bord(i, x, frange):
        sens = -1 if i == 0 else 1
        return y + sens * (demi + dents * rels[i](x + 2) + (fras[i](x + 2) if frange else 0))

    for cle, frange in (("image", True), ("papier", False)):
        scene[cle]["moins"].append([(x, bord(0, x, frange)) for x in xs] +
                                   [(x, bord(1, x, frange)) for x in reversed(xs)])
    if x1 >= w:
        return                                          # bande arrachée jusqu'au bout
    r = min(0.5 * demi + 4 * u, math.sqrt((9 * u) ** 2 + x1 * 6 * u / math.pi))
    haut, bas = bord(0, x1, True) - 0.2 * r, bord(1, x1, True) + 0.2 * r
    eff = d.relief()
    m = 24
    dessus, dessous = [], []
    for i in range(m + 1):
        f = i / float(m)
        rond = 0.22 * r * (abs(2 * f - 1) ** 3)          # bouts légèrement arrondis
        px = x1 - r + 2 * r * f
        dessus.append((px, haut + rond + 5 * u * eff(f * 60 * u)))
        dessous.append((px, bas - rond + 5 * u * eff((3 + f) * 60 * u)))
    contour = dessus + dessous[::-1]
    scene["rouleau"] = {"contour": contour, "x0": x1 - r, "x1": x1 + r}
    scene["porte_ombre"].append((contour, 0.45 * r, 0.3 * r, 1.0))
    scene["flou"] = 0.45 * r


# --------------------------------------------------------------------------
# Dessin
# --------------------------------------------------------------------------
def _trace(ctx, poly):
    ctx.new_path()
    for i, (x, y) in enumerate(poly):
        (ctx.move_to if i == 0 else ctx.line_to)(x, y)
    ctx.close_path()


def _region(ctx, scene, region):
    """Remplit « plus » moins « moins » sur le contexte (déjà à l'échelle), dans la page."""
    ctx.save()
    ctx.rectangle(0, 0, scene["w"], scene["h"])
    ctx.clip()
    for poly in region["plus"]:
        if len(poly) >= 3:
            _trace(ctx, poly)
            ctx.fill()
    ctx.set_operator(cairo.OPERATOR_DEST_OUT)
    for poly in region["moins"]:
        _trace(ctx, poly)
        ctx.fill()
    ctx.restore()


def _toile(rect, s, fmt=cairo.FORMAT_ARGB32):
    """Surface couvrant `rect` (x0, y0, x1, y1 en px de page) à l'échelle s. (surface, ctx, x, y)"""
    x, y = int(math.floor(rect[0] * s)), int(math.floor(rect[1] * s))
    w = max(1, int(math.ceil(rect[2] * s)) - x)
    h = max(1, int(math.ceil(rect[3] * s)) - y)
    surf = cairo.ImageSurface(fmt, w, h)
    ctx = cairo.Context(surf)
    ctx.translate(-x, -y)
    ctx.scale(s, s)
    return surf, ctx, x, y


def dessine_masque(scene, s=1.0):
    """Partie visible de l'image : surface A8 de la taille de la page."""
    surf, ctx, _x, _y = _toile((0, 0, scene["w"], scene["h"]), s, cairo.FORMAT_A8)
    _region(ctx, scene, scene["image"])
    surf.flush()
    return surf


def dessine_papier(scene, p, s=1.0):
    """Frange de papier le long des déchirures : (surface, x, y), ou None."""
    if not scene["dechire"]:
        return None
    page = (0, 0, scene["w"], scene["h"])
    surf, ctx, x, y = _toile(page, s)
    ctx.set_source_rgb(*p["couleur"][:3])
    _region(ctx, scene, scene["papier"])
    # sous l'image, le papier ne garde qu'un liseré : une image transparente le reste
    ctx.set_operator(cairo.OPERATOR_DEST_OUT)
    creux, c2, _x, _y = _toile(page, s, cairo.FORMAT_A8)
    _region(c2, scene, scene["image"])
    c2.set_operator(cairo.OPERATOR_DEST_OUT)
    c2.set_line_width(3.0 / s)
    for poly in scene["image"]["plus"] + scene["image"]["moins"]:
        if len(poly) >= 3:
            _trace(c2, poly)
            c2.stroke()
    creux.flush()
    ctx.identity_matrix()
    ctx.mask_surface(creux, 0, 0)
    surf.flush()
    return surf, x, y


def _flou(surf, sigma):
    """Flou gaussien d'une surface A8, en deux passes de copies décalées."""
    n = int(math.ceil(2.5 * sigma))
    poids = [math.exp(-0.5 * (i / sigma) ** 2) for i in range(-n, n + 1)]
    total = sum(poids)
    for dx, dy in ((1, 0), (0, 1)):
        out = cairo.ImageSurface(cairo.FORMAT_A8, surf.get_width(), surf.get_height())
        ctx = cairo.Context(out)
        ctx.set_operator(cairo.OPERATOR_ADD)
        for i, v in zip(range(-n, n + 1), poids):
            ctx.set_source_surface(surf, i * dx, i * dy)
            ctx.paint_with_alpha(v / total)
        out.flush()
        surf = out
    return surf


def _pose_ombre(ctx, rect, sigma, s, dessin, force):
    """Dessine une ombre floue : `dessin(ctx)` donne sa forme, `rect` son étendue."""
    reduit = min(s, FLOU_REDUIT / max(sigma, 1e-6))
    surf, c, x, y = _toile(rect, reduit, cairo.FORMAT_A8)
    dessin(c)
    surf.flush()
    surf = _flou(surf, max(0.5, sigma * reduit))
    ctx.save()
    ctx.scale(1.0 / reduit, 1.0 / reduit)
    motif = cairo.SurfacePattern(surf)
    motif.set_filter(cairo.FILTER_BILINEAR)
    motif.set_matrix(cairo.Matrix(x0=-x, y0=-y))
    ctx.push_group()
    ctx.set_source_rgb(0, 0, 0)
    ctx.mask(motif)
    ctx.pop_group_to_source()
    ctx.paint_with_alpha(force)
    ctx.restore()


def dessine_ombre(scene, p, s=1.0):
    """Ombres du papier, du rabat et du rouleau : (surface, x, y), ou None."""
    if p["ombre"] <= 0:
        return None
    w, h = scene["w"], scene["h"]
    u = min(w, h) / 1000.0
    dx, dy, sig = (v * u for v in OMBRE_DECHIRURE)
    rects = []
    if scene["dechire"]:
        rects.append((0, 0, w, h))                     # jamais hors de la page
    formes = scene["porte_ombre"]
    if formes:
        marge = 3 * scene["flou"]
        r2 = boite([[(x + ox, y + oy) for x, y in poly] for poly, ox, oy, _f in formes], marge)
        rects.append(r2)
    if not rects:
        return None
    rect = (min(r[0] for r in rects), min(r[1] for r in rects),
            max(r[2] for r in rects), max(r[3] for r in rects))
    surf, ctx, x, y = _toile(rect, s)
    if scene["dechire"]:
        def feuille(c):
            c.translate(dx, dy)
            _region(c, scene, scene["papier"])
        marge = 3 * sig
        ctx.save()
        ctx.rectangle(0, 0, w, h)
        ctx.clip()
        _pose_ombre(ctx, (-marge, -marge, w + marge, h + marge), sig, s, feuille, 1.0)
        # rien sur le papier lui-même : sa forme est dessinée à part, puis retirée d'un coup
        # (la retirer morceau par morceau effacerait aussi l'ombre au fond des trous)
        forme, c2, _x, _y = _toile((0, 0, w, h), s, cairo.FORMAT_A8)
        _region(c2, scene, scene["papier"])
        forme.flush()
        ctx.identity_matrix()
        ctx.set_operator(cairo.OPERATOR_DEST_OUT)
        ctx.mask_surface(forme, -x, -y)
        ctx.restore()
    if formes:
        def portees(c):
            for poly, ox, oy, force in formes:
                c.save()
                c.translate(ox, oy)
                c.set_source_rgba(0, 0, 0, force)
                _trace(c, poly)
                c.fill()
                c.restore()
        _pose_ombre(ctx, r2, scene["flou"], s, portees, 1.0)
    # force générale, appliquée une seule fois
    ctx.identity_matrix()
    ctx.set_operator(cairo.OPERATOR_DEST_IN)
    ctx.set_source_rgba(0, 0, 0, p["ombre"] / 100.0)
    ctx.paint()
    surf.flush()
    return surf, x, y


def _teinte(rgb, clarte, reflet=0.0):
    return [min(1.0, v * clarte) + (1.0 - min(1.0, v * clarte)) * reflet for v in rgb]


def _degrade_rabat(rabat, rgb):
    """Dégradé du dos de la page, du sommet du rouleau (s = r) au bord libre (s = fin)."""
    u, k, r, fin = rabat["u"], rabat["k"], rabat["r"], rabat["fin"]
    x0, y0 = u[0] * (k + r), u[1] * (k + r)
    x1, y1 = u[0] * (k + fin), u[1] * (k + fin)
    g = cairo.LinearGradient(x0, y0, x1, y1)
    lu = LUMIERE[0] * u[0] + LUMIERE[1] * u[1]
    lz = LUMIERE[2]
    course = r - fin

    def eclaire(th):
        diff = max(0.0, math.sin(th) * lu - math.cos(th) * lz)
        return 0.62 + 0.44 * diff, diff ** 16 * 0.5
    for i in range(17):
        th = math.pi / 2 * (1 + i / 16.0)
        g.add_color_stop_rgb((r - r * math.sin(th)) / course, *_teinte(rgb, *eclaire(th)))
    plat, reflet = eclaire(math.pi)
    for f, c in ((0.35, 0.98), (0.7, 1.05), (1.0, 1.08)):
        g.add_color_stop_rgb((r - fin * f) / course, *_teinte(rgb, plat * c, reflet))
    return g


def dessine_rabat(scene, p, s=1.0):
    """Dos de la page soulevée ou rouleau de papier : (surface, x, y), ou None."""
    rouleau = scene["rouleau"]
    polys = [poly for rb in scene["rabats"] for poly in (rb["dos"], rb["avant"])
             if len(poly) >= 3]
    if rouleau:
        polys.append(rouleau["contour"])
    if not polys:
        return None
    surf, ctx, x, y = _toile(boite(polys, 1.0), s)
    rgb = p["couleur"][:3]
    for rb in scene["rabats"]:
        u, k, r = rb["u"], rb["k"], rb["r"]
        if len(rb["avant"]) >= 3:                       # face avant : l'image, qui s'assombrit
            g = cairo.LinearGradient(u[0] * k, u[1] * k, u[0] * (k + r), u[1] * (k + r))
            for i in range(9):
                f = i / 8.0
                g.add_color_stop_rgba(f, 0, 0, 0, 0.5 * (1 - math.sqrt(1 - f * f)))
            ctx.set_source(g)
            _trace(ctx, rb["avant"])
            ctx.fill()
        ctx.set_source(_degrade_rabat(rb, rgb))
        _trace(ctx, rb["dos"])
        ctx.fill()
    if rouleau:
        g = cairo.LinearGradient(rouleau["x0"], 0, rouleau["x1"], 0)
        for f, clarte, reflet in ((0, 0.66, 0), (0.18, 0.88, 0), (0.4, 1.0, 0.5), (0.6, 0.97, 0),
                                  (0.86, 0.78, 0), (1, 0.62, 0)):
            g.add_color_stop_rgb(f, *_teinte(rgb, clarte, reflet))
        ctx.set_source(g)
        _trace(ctx, rouleau["contour"])
        ctx.fill()
    surf.flush()
    return surf, x, y


def compose(scene, p, image, dessous=None, origine=(0, 0), s=1.0):
    """
    Assemble tout, comme GIMP empilera les calques : dessous, papier, image, ombre, rabat.
    image, dessous : surfaces de même taille, déjà à l'échelle s.
    origine : coin de la page dans l'image, en pixels de la page.
    """
    W, H = image.get_width(), image.get_height()
    ox, oy = int(round(origine[0] * s)), int(round(origine[1] * s))
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    ctx = cairo.Context(out)
    if dessous is not None:
        ctx.set_source_surface(dessous, 0, 0)
        ctx.paint()

    def pose(calque):
        if calque is not None:
            ctx.set_source_surface(calque[0], ox + calque[1], oy + calque[2])
            ctx.paint()

    pose(dessine_papier(scene, p, s))
    masque = dessine_masque(scene, s)
    ctx.set_source_surface(image, 0, 0)
    ctx.mask_surface(masque, ox, oy)
    if (ox, oy, masque.get_width(), masque.get_height()) != (0, 0, W, H):
        ctx.save()                                      # hors de la sélection : l'image entière
        ctx.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
        ctx.rectangle(0, 0, W, H)
        ctx.rectangle(ox, oy, masque.get_width(), masque.get_height())
        ctx.fill()
        ctx.restore()
    pose(dessine_ombre(scene, p, s))
    pose(dessine_rabat(scene, p, s))
    out.flush()
    return out


# --------------------------------------------------------------------------
# Souris : un point de la page -> des réglages
# --------------------------------------------------------------------------
def coin_proche(x, y, w, h):
    return ("b" if y > h / 2.0 else "h") + ("d" if x > w / 2.0 else "g")


def saisit(p, x, y, w, h, coin=None):
    """
    Réglages quand la souris tient le point (x, y) de la page.
    coin : coin attrapé au début du geste ; None pour les effets sans coin.
    """
    out = dict(p)
    if p["effet"] in ("trou", "bande"):
        out["x"] = _borne(100.0 * x / w, 0.0, 100.0)
        out["y"] = _borne(100.0 * y / h, 0.0, 100.0)
    elif p["effet"] in UTILE["coin"] and coin:
        cx, cy = POSITION_COINS[coin]
        vx, vy = cx * w - x, cy * h - y                 # de la souris vers le coin
        diag = math.hypot(w, h)
        part = PART_ARRACHEE if p["effet"] == "arrache" else 1.0
        out["taille"] = _borne(100.0 * math.hypot(vx, vy) / diag / part, TAILLE_MIN, TAILLE_MAX)
        ref = math.atan2((1 if cy else -1) * h, (1 if cx else -1) * w)
        ecart = math.degrees(math.atan2(vy, vx) - ref)
        ecart = (ecart + 180.0) % 360.0 - 180.0
        out["inclinaison"] = _borne(ecart, -INCLINAISON_MAX, INCLINAISON_MAX)
        if p["coin"] != "tous":
            out["coin"] = coin
    return out


# --------------------------------------------------------------------------
# Ligne de commande
# --------------------------------------------------------------------------
def main(argv):
    import argparse
    ap = argparse.ArgumentParser(description="Effets de page, sans GIMP (PNG seulement).")
    ap.add_argument("photo")
    ap.add_argument("sortie")
    ap.add_argument("--dessous", help="image PNG qui apparaît sous la page")
    ap.add_argument("--reglages", default="{}", help="réglages au format JSON")
    a = ap.parse_args(argv)
    p = normalize(json.loads(a.reglages))
    photo = cairo.ImageSurface.create_from_png(a.photo)
    dessous = cairo.ImageSurface.create_from_png(a.dessous) if a.dessous else None
    scene = prepare(p, photo.get_width(), photo.get_height())
    if scene["info"]["message"]:
        sys.exit(scene["info"]["message"])
    compose(scene, p, photo, dessous).write_to_png(a.sortie)


if __name__ == "__main__":
    main(sys.argv[1:])
