#!/usr/bin/env python3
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
Effets de page — greffon GIMP 3
Fait tourner, arrache ou déchire la page que forme un calque. Le calque
d'origine n'est pas modifié : il est seulement masqué (œil fermé), et l'effet
est fait de calques séparés, posés juste au-dessus.

Installation : copier le dossier « effets-de-page » (effets-de-page.py +
effets_de_page_core.py) dans le dossier plug-ins de GIMP 3.
Menu : Filtres ▸ Décoration ▸ Effets de page…
"""
import datetime
import json
import os
import sys
import traceback
import uuid

import gi
gi.require_version("Gimp", "3.0")
gi.require_version("GimpUi", "3.0")
gi.require_version("Gegl", "0.4")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gimp, GimpUi, Gegl, GLib, GObject, Gtk, Gdk  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cairo  # noqa: E402  (active aussi le lien pycairo <-> GTK pour le dessin)
import effets_de_page_core as core  # noqa: E402
from effets_de_page_core import _  # noqa: E402  (textes dans la langue de GIMP)

PROC = "plug-in-effets-de-page"           # nom de la procédure : stable, jamais renommé
PARASITE = "effets-de-page-params"        # réglages gardés dans chaque calque produit
LAST_FILE = "effets-de-page-last.json"    # derniers réglages, dans le profil GIMP
LOG_FILE = "effets-de-page-erreurs.log"   # détail des erreurs, dans le profil GIMP
NOM = "Effets de page"
# Calques produits, du bas de la pile vers le haut : (rôle, nom)
ROLES = [("papier", "papier"), ("page", "page"), ("ombre", "ombre"), ("rabat", "rabat")]


# --------------------------------------------------------------------------
# Utilitaires GIMP (appels repris de greffons qui tournent dans GIMP 3)
# --------------------------------------------------------------------------
def _cfg_path(name):
    return os.path.join(Gimp.directory(), name)


def load_json(name, default):
    try:
        with open(_cfg_path(name), encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def save_json(name, data):
    try:
        with open(_cfg_path(name), "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
    except Exception:
        pass


def public(p):
    return {k: v for k, v in p.items() if not k.startswith("_")}


def log_error(where):
    """Écrit le détail de l'erreur dans le journal du profil GIMP."""
    try:
        with open(_cfg_path(LOG_FILE), "a", encoding="utf-8") as f:
            f.write("---- %s — %s\n" % (datetime.datetime.now().isoformat(" ", "seconds"), where))
            f.write(traceback.format_exc())
    except Exception:
        pass


def get_offsets(layer):
    r = layer.get_offsets()
    return (r[1], r[2]) if len(r) == 3 else (r[0], r[1])


def read_parasite(obj):
    try:
        par = obj.get_parasite(PARASITE)
        if par is None:
            return None
        return json.loads(bytes(bytearray(par.get_data())).decode("utf-8"))
    except Exception:
        return None


def write_parasite(obj, p):
    # ASCII pur : certaines versions de GIMP refusent les octets > 127 dans un parasite.
    data = json.dumps(p, ensure_ascii=True).encode("ascii")
    flags = getattr(Gimp, "PARASITE_PERSISTENT", 1) | getattr(Gimp, "PARASITE_UNDOABLE", 2)
    try:
        par = Gimp.Parasite.new(PARASITE, flags, data)
    except TypeError:
        par = Gimp.Parasite.new(PARASITE, flags, list(data))
    obj.attach_parasite(par)


def top_layers(image):
    """Calques du premier niveau, du haut de la pile vers le bas."""
    try:
        return list(image.get_layers())
    except Exception:
        return list(image.list_layers())


def read_surface(drawable):
    """
    Pixels d'un calque dans une surface cairo ARGB32 (prémultipliée).
    Cas courant (aucun pixel transparent) : lecture au format propre de GIMP, puis simple
    réordonnancement des octets en Python — évite une conversion de couleurs dans GIMP.
    """
    w, h = drawable.get_width(), drawable.get_height()
    rect = Gegl.Rectangle.new(0, 0, w, h)
    buf = drawable.get_buffer()
    n = w * h
    try:
        if not drawable.has_alpha():
            raw = bytes(buf.get(rect, 1.0, "R'G'B' u8", Gegl.AbyssPolicy.CLAMP))
            if len(raw) == n * 3:
                data = bytearray(n * 4)
                data[0::4], data[1::4], data[2::4] = raw[2::3], raw[1::3], raw[0::3]
                data[3::4] = b"\xff" * n
                return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, w, h, w * 4)
        else:
            data = bytearray(buf.get(rect, 1.0, "R'G'B'A u8", Gegl.AbyssPolicy.CLAMP))
            if len(data) == n * 4 and data[3::4].count(255) == n:
                data[0::4], data[2::4] = data[2::4], data[0::4]   # RGBA -> BGRA
                return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, w, h, w * 4)
    except Exception:
        pass
    # transparence partielle : GIMP prémultiplie lui-même
    try:
        data = bytearray(buf.get(rect, 1.0, "cairo-ARGB32", Gegl.AbyssPolicy.CLAMP))
    except Exception:
        # repli : RGBA prémultiplié -> BGRA prémultiplié (ordre de cairo, petit-boutiste)
        data = bytearray(buf.get(rect, 1.0, "R'aG'aB'aA u8", Gegl.AbyssPolicy.CLAMP))
        data[0::4], data[2::4] = data[2::4], data[0::4]
    if len(data) != w * h * 4:
        raise ValueError(_("lecture du calque « %s » : %d octets reçus, %d attendus")
                         % (drawable.get_name(), len(data), w * h * 4))
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, w, h, w * 4)


def on_canvas(surf, x, y, w, h):
    """Pose une surface à ses décalages sur un fond transparent de la taille de l'image."""
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
    c = cairo.Context(out)
    c.set_source_surface(surf, x, y)
    c.paint()
    out.flush()
    return out


def read_below(image, target, jeu, w, h):
    """
    Ce qui se voit sous la page : calques visibles du dessous fusionnés (sur une copie
    jetable), dans le cadre du calque traité. None si rien n'est visible dessous.
    """
    racine = target
    while racine.get_parent() is not None:
        racine = racine.get_parent()
    calques = top_layers(image)
    ids = [c.get_id() for c in calques]
    rangs = [ids.index(racine.get_id())] + [ids.index(c.get_id()) for c in jeu if c.get_id() in ids]
    rang = max(rangs)
    # l'original masqué de ce jeu est déjà invisible : il ne compte pas
    if not any(c.get_visible() for c in calques[rang + 1:]):
        return None
    ox, oy = get_offsets(target)
    dup = image.duplicate()
    try:
        try:
            dup.undo_disable()
        except Exception:
            pass
        for c in top_layers(dup)[:rang + 1]:
            dup.remove_layer(c)
        fusion = dup.merge_visible_layers(Gimp.MergeType.CLIP_TO_IMAGE)
        x, y = get_offsets(fusion)
        return on_canvas(read_surface(fusion), x - ox, y - oy, w, h)
    finally:
        dup.delete()


def page_rect(image, layer):
    """La page, dans le calque : tout le calque, ou le cadre de la sélection s'il y en a une."""
    w, h = layer.get_width(), layer.get_height()
    if Gimp.Selection.is_empty(image):
        return 0, 0, w, h
    r = list(Gimp.Selection.bounds(image))
    if len(r) == 6:                             # (succès, non_vide, x1, y1, x2, y2)
        r = r[1:]
    ox, oy = get_offsets(layer)
    x1, y1 = max(0, r[1] - ox), max(0, r[2] - oy)
    x2, y2 = min(w, r[3] - ox), min(h, r[4] - oy)
    if x2 <= x1 or y2 <= y1:
        raise ValueError(_("la sélection est en dehors du calque : déplacez-la, ou annulez-la "
                           "avec Sélection ▸ Aucune."))
    return x1, y1, x2 - x1, y2 - y1


# ------------------------------------------------------------ écriture
def _fill_buffer(buf, surf):
    w, h = surf.get_width(), surf.get_height()
    surf.flush()
    data = bytes(surf.get_data())
    rect = Gegl.Rectangle.new(0, 0, w, h)
    try:
        buf.set(rect, "cairo-ARGB32", data)
    except Exception:
        # repli : BGRA prémultiplié (petit-boutiste) -> RGBA prémultiplié
        b = bytearray(data)
        b[0::4], b[2::4] = b[2::4], b[0::4]
        buf.set(rect, "R'aG'aB'aA u8", bytes(b))
    buf.flush()


def write_layer(image, surf, x, y, name, parent, position):
    """Crée un calque à partir d'une surface cairo ARGB32."""
    w, h = surf.get_width(), surf.get_height()
    ltype = (Gimp.ImageType.GRAYA_IMAGE if image.get_base_type() == Gimp.ImageBaseType.GRAY
             else Gimp.ImageType.RGBA_IMAGE)
    layer = Gimp.Layer.new(image, name, w, h, ltype, 100.0, Gimp.LayerMode.NORMAL)
    image.insert_layer(layer, parent, position)
    layer.set_offsets(int(x), int(y))
    _fill_buffer(layer.get_buffer(), surf)
    layer.update(0, 0, w, h)
    return layer


def _sans_selection(image, func):
    """Exécute func() sans la sélection (elle limiterait l'écriture), puis la remet."""
    if Gimp.Selection.is_empty(image):
        return func()
    saved = Gimp.Selection.save(image)
    Gimp.Selection.none(image)
    try:
        return func()
    finally:
        image.select_item(Gimp.ChannelOps.REPLACE, saved)
        image.remove_channel(saved)


def update_layer_in_place(layer, surf, x, y):
    """Remplace le contenu d'un calque : masque, opacité, mode, filtres et place conservés."""
    w, h = surf.get_width(), surf.get_height()
    ax, ay = get_offsets(layer)
    layer.resize(w, h, ax - int(x), ay - int(y))
    layer.set_offsets(int(x), int(y))
    _fill_buffer(layer.get_shadow_buffer(), surf)
    layer.merge_shadow(True)
    layer.update(0, 0, w, h)


def mask_bytes(masque, rect, w, h):
    """Masque de tout le calque : blanc, sauf dans la page où il suit la découpe."""
    x, y, pw, ph = rect
    masque.flush()
    brut, pas = bytes(masque.get_data()), masque.get_stride()
    if (x, y, pw, ph) == (0, 0, w, h) and pas == w:
        return brut
    out = bytearray(b"\xff" * (w * h))
    for j in range(ph):
        d = (y + j) * w + x
        out[d:d + pw] = brut[j * pas:j * pas + pw]
    return bytes(out)


def write_mask(layer, data):
    """Écrit le masque du calque (créé au besoin), de façon annulable."""
    w, h = layer.get_width(), layer.get_height()
    mask = layer.get_mask()
    if mask is None:
        mask = layer.create_mask(Gimp.AddMaskType.WHITE)
        layer.add_mask(mask)
    buf = mask.get_shadow_buffer()
    buf.set(Gegl.Rectangle.new(0, 0, w, h), "Y u8", data)
    buf.flush()
    mask.merge_shadow(True)
    mask.update(0, 0, w, h)


def copy_page(image, target, name, position):
    """Copie du calque d'origine, à découper ; un masque existant y est appliqué."""
    page = target.copy()
    image.insert_layer(page, target.get_parent(), position)
    page.set_name(name)
    if page.get_mask() is not None:
        page.remove_mask(Gimp.MaskApplyMode.APPLY)
    return page


def all_layers(image):
    """Tous les calques de l'image, y compris dans les groupes."""
    out, pile = [], top_layers(image)
    while pile:
        c = pile.pop(0)
        out.append(c)
        if c.is_group():
            pile = list(c.get_children()) + pile
    return out


def find_set(image, params):
    """Calques d'un même effet : {rôle: calque}."""
    out = {}
    for c in all_layers(image):
        q = read_parasite(c)
        if q and q.get("_jeu") == params.get("_jeu") and q.get("_role") not in out:
            out[q.get("_role")] = c
    return out


def geometry_key(p):
    return json.dumps([p[k] for k in core.GEOMETRY_KEYS])


def rgba_to_gdk(c):
    g = Gdk.RGBA()
    g.red, g.green, g.blue, g.alpha = c
    return g


def scaled(surf, w, h):
    out = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, int(w)), max(1, int(h)))
    c = cairo.Context(out)
    c.scale(out.get_width() / float(surf.get_width()), out.get_height() / float(surf.get_height()))
    c.set_source_surface(surf, 0, 0)
    c.get_source().set_filter(cairo.FILTER_GOOD)
    c.paint()
    out.flush()
    return out


def checkerboard(cr, w, h):
    cr.set_source_rgb(0.62, 0.62, 0.62)
    cr.rectangle(0, 0, w, h)
    cr.fill()
    cr.set_source_rgb(0.78, 0.78, 0.78)
    for yy in range(0, int(h), 16):
        for xx in range((yy // 16) % 2 * 16, int(w), 32):
            cr.rectangle(xx, yy, 16, 16)
    cr.fill()


# --------------------------------------------------------------------------
# Boîte de dialogue : aperçu à saisir à la souris, vignettes, quelques réglages
# --------------------------------------------------------------------------
class Dialogue:
    PREVIEW_W, PREVIEW_H = 520, 400
    VIGNETTE_W, VIGNETTE_H = 104, 74
    DELAI_MS = 120                  # attente après le dernier réglage avant de recalculer
    MARGE = 12                      # px autour de l'image dans l'aperçu

    def __init__(self, photo, dessous, rect, params, modification=False):
        self.photo = photo          # calque traité (surface cairo à la taille réelle)
        self.dessous = dessous      # ce qui se voit dessous, même taille, ou None
        self.rect = rect            # la page dans le calque (x, y, largeur, hauteur)
        self.size = (photo.get_width(), photo.get_height())
        self.p = core.normalize(params)
        self.modification = modification
        self.widgets = {}
        self.rows = {}
        self.loading = False
        self.prep = None
        self.prep_key = None
        self.timer = None
        self.timer_immediat = False
        self.coin_tenu = None       # coin attrapé à la souris
        self.tenu = False
        self.petits = {}            # photo et dessous réduits, par taille d'aperçu

        GimpUi.init(PROC)
        self.dlg = GimpUi.Dialog(title=_(NOM), role=PROC)
        self.dlg.add_button(_("_Annuler"), Gtk.ResponseType.CANCEL)
        self.dlg.add_button(_("_Mettre à jour") if modification else _("_Appliquer"),
                            Gtk.ResponseType.OK)
        self.dlg.set_default_response(Gtk.ResponseType.OK)
        self._build()

    # ------------------------------------------------------------ fenêtre
    def _build(self):
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12, margin=10)
        self.dlg.get_content_area().pack_start(box, True, True, 0)
        left = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.pack_start(left, True, True, 0)
        if self.modification:
            lab = Gtk.Label(xalign=0)
            lab.set_markup(_("<b>Modification de l'effet</b> — ses calques seront mis à jour."))
            left.pack_start(lab, False, False, 0)

        frame = Gtk.Frame()
        self.area = Gtk.DrawingArea()
        self.area.set_size_request(self.PREVIEW_W, self.PREVIEW_H)
        self.area.add_events(Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                             Gdk.EventMask.BUTTON1_MOTION_MASK)
        self.area.connect("draw", self._on_draw)
        self.area.connect("button-press-event", self._on_press)
        self.area.connect("motion-notify-event", self._on_motion)
        self.area.connect("button-release-event", self._on_release)
        frame.add(self.area)
        left.pack_start(frame, True, True, 0)

        self.status = Gtk.Label(xalign=0, yalign=0)
        self.status.set_line_wrap(True)
        self.status.set_max_width_chars(62)
        self.status.set_lines(3)
        left.pack_start(self.status, False, False, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.pack_start(right, False, False, 0)
        right.pack_start(self._vignettes(), False, False, 0)

        g = Gtk.Grid(column_spacing=8, row_spacing=8)
        g.row = 0
        right.pack_start(g, False, False, 0)
        self._combo(g, _("Coin"), "coin", core.COINS,
                    _("Vous pouvez aussi attraper directement un coin dans l'aperçu."))
        self._slider(g, _("Taille (%)"), "taille", core.TAILLE_MIN, core.TAILLE_MAX, 1, 0,
                     _("Coin : jusqu'où il est tiré. Bords : profondeur des dents. "
                       "Trou : largeur. Bande : hauteur."))
        self._slider(g, _("Inclinaison (°)"), "inclinaison", -core.INCLINAISON_MAX,
                     core.INCLINAISON_MAX, 1, 0,
                     _("Penche le pli, la ligne arrachée ou le trou."))
        self._slider(g, _("Ombre (%)"), "ombre", 0, 100, 1, 0,
                     _("Force des ombres. 0 : aucune ombre."))
        self._color(g, _("Papier"), "couleur",
                    _("Couleur du dos de la page et du bord déchiré"))

        hb = Gtk.Box(spacing=6)
        tirage = Gtk.Button(label=_("🎲 Autre déchirure"))
        tirage.set_tooltip_text(_("Déchire le papier autrement, sans rien changer d'autre"))
        tirage.connect("clicked", self._on_tirage)
        self.widgets["graine"] = ("bouton", tirage)
        self.rows["graine"] = (tirage,)
        hb.pack_start(tirage, True, True, 0)
        rbtn = Gtk.Button(label=_("Réinitialiser"))
        rbtn.set_tooltip_text(_("Revenir aux réglages d'origine du greffon"))
        rbtn.connect("clicked", self._on_reset)
        hb.pack_start(rbtn, True, True, 0)
        right.pack_start(hb, False, False, 0)

        self._update_sensitivity()
        self.dlg.show_all()
        self._refresh()

    def _vignettes(self):
        """Un bouton par effet, montrant cet effet sur la photo de l'utilisateur."""
        grille = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True)
        self.boutons = {}
        x, y, pw, ph = self.rect
        s = min(self.VIGNETTE_W / float(pw), self.VIGNETTE_H / float(ph))
        # la page seule, découpée une fois pour toutes les vignettes
        photo, dessous = [None if im is None else self._vignette_fond(im, x, y, pw, ph, s)
                          for im in (self.photo, self.dessous)]
        premier = None
        for i, (cle, nom) in enumerate(core.EFFETS):
            b = Gtk.RadioButton.new_from_widget(premier)
            premier = premier or b
            b.set_mode(False)                           # un vrai bouton, pas une pastille
            v = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            try:
                p = core.normalize({"effet": cle, "x": 70.0 if cle == "bande" else 50.0})
                img = core.compose(core.prepare(p, pw, ph), p, photo, dessous, (0, 0), s)
                v.pack_start(Gtk.Image.new_from_surface(img), False, False, 0)
            except Exception:
                log_error("vignette " + cle)
            v.pack_start(Gtk.Label(label=_(nom)), False, False, 0)
            b.add(v)
            b.set_active(cle == self.p["effet"])
            b.connect("toggled", lambda w, k=cle: w.get_active() and self._set("effet", k))
            self.boutons[cle] = b
            grille.attach(b, i % 2, i // 2, 1, 1)
        self.widgets["effet"] = ("vignettes", self.boutons)
        return grille

    @staticmethod
    def _vignette_fond(im, x, y, pw, ph, s):
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, max(1, int(pw * s)), max(1, int(ph * s)))
        c = cairo.Context(out)
        c.scale(s, s)
        c.set_source_surface(im, -x, -y)
        c.get_source().set_filter(cairo.FILTER_GOOD)
        c.paint()
        out.flush()
        return out

    # ------------------------------------------------------ constructeurs
    def _row(self, g, label, widget, key=None):
        lab = Gtk.Label(label=label, xalign=0)
        g.attach(lab, 0, g.row, 1, 1)
        g.attach(widget, 1, g.row, 1, 1)
        if key:
            self.rows[key] = (lab, widget)
        g.row += 1

    def _slider(self, g, label, key, lo, hi, step, digits=0, tip=None):
        adj = Gtk.Adjustment(value=self.p[key], lower=lo, upper=hi,
                             step_increment=step, page_increment=step * 10)
        hb = Gtk.Box(spacing=4)
        sc = Gtk.Scale(orientation=Gtk.Orientation.HORIZONTAL, adjustment=adj,
                       digits=digits, draw_value=False, hexpand=True)
        sc.set_size_request(160, -1)
        sp = Gtk.SpinButton(adjustment=adj, digits=digits, width_chars=6)
        hb.pack_start(sc, True, True, 0)
        hb.pack_start(sp, False, False, 0)
        if tip:
            hb.set_tooltip_text(tip)
        integer = isinstance(core.DEFAULTS[key], int) and not isinstance(core.DEFAULTS[key], bool)
        adj.connect("value-changed", lambda a: self._set(
            key, int(round(a.get_value())) if integer else round(a.get_value(), 2)))
        self.widgets[key] = ("adj", adj)
        self._row(g, label, hb, key)

    def _combo(self, g, label, key, choices, tip=None):
        cb = Gtk.ComboBoxText()
        for k, lab in choices:
            cb.append(k, _(lab))
        cb.set_active_id(self.p[key])
        if tip:
            cb.set_tooltip_text(tip)
        cb.connect("changed", lambda w: w.get_active_id() and self._set(key, w.get_active_id()))
        self.widgets[key] = ("combo", cb)
        self._row(g, label, cb, key)

    def _color(self, g, label, key, tip):
        b = Gtk.ColorButton.new_with_rgba(rgba_to_gdk(self.p[key]))
        b.set_tooltip_text(tip)
        b.connect("color-set", lambda w: self._set(
            key, [w.get_rgba().red, w.get_rgba().green, w.get_rgba().blue, 1.0]))
        self.widgets[key] = ("color", b)
        self._row(g, label, b, key)

    # ------------------------------------------------------------ réglages
    def _set(self, key, value):
        if self.loading:
            return
        self.p[key] = value
        self._update_sensitivity()
        self._changed()

    def _update_sensitivity(self):
        """Un réglage sans effet est grisé, pas caché."""
        for key, effets in core.UTILE.items():
            for w in self.rows.get(key, ()):
                w.set_sensitive(self.p["effet"] in effets)

    def _sync_widgets(self):
        self.loading = True
        try:
            for key, (kind, w) in self.widgets.items():
                if kind == "adj":
                    w.set_value(self.p[key])
                elif kind == "combo":
                    w.set_active_id(self.p[key])
                elif kind == "color":
                    w.set_rgba(rgba_to_gdk(self.p[key]))
                elif kind == "vignettes":
                    w[self.p[key]].set_active(True)
        finally:
            self.loading = False
        self._update_sensitivity()

    def _on_reset(self, _btn):
        self.p = core.normalize({"effet": self.p["effet"]})     # l'effet choisi est gardé
        self._sync_widgets()
        self._changed()

    def _on_tirage(self, _btn):
        self._set("graine", (self.p["graine"] * 7919 + 104729) % core.GRAINE_MAX)

    # ------------------------------------------------------------- souris
    def _cadre(self):
        """Échelle et position de l'image dans l'aperçu."""
        aw, ah = self.area.get_allocated_width(), self.area.get_allocated_height()
        w, h = self.size
        s = max(1e-6, min((aw - 2 * self.MARGE) / float(w), (ah - 2 * self.MARGE) / float(h)))
        return s, (aw - int(w * s)) // 2, (ah - int(h * s)) // 2

    def _point(self, ev):
        """Position de la souris, en pixels de la page."""
        s, x0, y0 = self._cadre()
        return (ev.x - x0) / s - self.rect[0], (ev.y - y0) / s - self.rect[1]

    def _on_press(self, _w, ev):
        if ev.button != 1 or self.p["effet"] == "bords":
            return False
        x, y = self._point(ev)
        self.tenu = True
        self.coin_tenu = core.coin_proche(x, y, self.rect[2], self.rect[3])
        if self.p["effet"] in ("trou", "bande"):
            self._tire(x, y)
        elif self.p["coin"] not in ("tous", self.coin_tenu):
            self.p["coin"] = self.coin_tenu             # le coin suit dès qu'on le déplace
            self._sync_widgets()
            self._changed()
        return True

    def _on_motion(self, _w, ev):
        if self.tenu:
            self._tire(*self._point(ev))
        return self.tenu

    def _on_release(self, _w, _ev):
        self.tenu, self.coin_tenu = False, None
        return False

    def _tire(self, x, y):
        self.p = core.saisit(self.p, x, y, self.rect[2], self.rect[3], self.coin_tenu)
        self._sync_widgets()
        self._changed(immediat=True)

    # ------------------------------------------------------------- aperçu
    def _changed(self, immediat=False):
        """Recalcul différé ; pendant un geste à la souris, dès que GTK est libre."""
        if self.timer:
            if immediat and self.timer_immediat:
                return                                  # un recalcul est déjà prévu
            GLib.source_remove(self.timer)
        self.timer_immediat = immediat
        self.timer = (GLib.idle_add(self._refresh) if immediat
                      else GLib.timeout_add(self.DELAI_MS, self._refresh))

    def prepare(self):
        key = geometry_key(self.p)
        if key != self.prep_key:
            self.prep = core.prepare(self.p, self.rect[2], self.rect[3])
            self.prep_key = key
        return self.prep

    def _refresh(self):
        self.timer = None
        try:
            self.status.set_text(core.summary(self.prepare(), self.p, self.dessous is not None))
        except Exception as e:
            log_error("aperçu")
            self.prep = self.prep_key = None
            self.status.set_text(_("Erreur : %s: %s") % (type(e).__name__, e))
        self.area.queue_draw()
        return False

    def _reduit(self, nom, surf, w, h):
        cle = (nom, w, h)
        if surf is not None and cle not in self.petits:
            self.petits = {k: v for k, v in self.petits.items() if k[1:] == (w, h)}
            self.petits[cle] = scaled(surf, w, h)
        return self.petits.get(cle)

    def _on_draw(self, area, cr):
        aw, ah = area.get_allocated_width(), area.get_allocated_height()
        s, x0, y0 = self._cadre()
        pw, ph = max(1, int(self.size[0] * s)), max(1, int(self.size[1] * s))
        cr.set_source_rgb(0.45, 0.45, 0.45)
        cr.rectangle(0, 0, aw, ah)
        cr.fill()
        cr.translate(x0, y0)
        cr.rectangle(0, 0, pw, ph)
        cr.clip()
        checkerboard(cr, pw, ph)
        if self.prep is None:
            return
        try:
            photo = self._reduit("photo", self.photo, pw, ph)
            if self.prep["info"]["message"]:
                surf = photo                            # rien à dessiner : la photo seule
            else:
                surf = core.compose(self.prep, self.p, photo,
                                    self._reduit("dessous", self.dessous, pw, ph),
                                    self.rect[:2], s)
        except Exception as e:
            log_error("dessin de l'aperçu")
            self.status.set_text(_("Erreur : %s: %s") % (type(e).__name__, e))
            return
        cr.set_source_surface(surf, 0, 0)
        cr.paint()

    def run(self):
        resp = self.dlg.run()
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        self.dlg.destroy()
        return resp == Gtk.ResponseType.OK


# --------------------------------------------------------------------------
# Construction des calques
# --------------------------------------------------------------------------
def build(image, target, jeu, scene, p, rect):
    """
    Crée les calques de l'effet au-dessus de `target`, ou met à jour ceux de `jeu`
    ({rôle: calque}). Renvoie {rôle: calque}. Tout est calculé avant de toucher à l'image ;
    en cas d'erreur, ce qui a été ajouté est retiré.
    """
    w, h = target.get_width(), target.get_height()
    ox, oy = get_offsets(target)
    masque = mask_bytes(core.dessine_masque(scene), rect, w, h)
    dessins = {"papier": core.dessine_papier(scene, p), "ombre": core.dessine_ombre(scene, p),
               "rabat": core.dessine_rabat(scene, p)}
    noms = {role: _(NOM) + _(" : ") + _(nom) for role, nom in ROLES}
    calques, neufs = dict(jeu), []

    def ajoute(role, dessin):
        surf, x, y = dessin
        x, y = ox + rect[0] + x, oy + rect[1] + y
        if role in calques:
            update_layer_in_place(calques[role], surf, x, y)
            return
        page = calques["page"]
        # « position » compte depuis le haut de la pile
        position = image.get_item_position(page)
        if role == "papier":
            position += 1
        elif role == "rabat" and "ombre" in calques:
            position = min(position, image.get_item_position(calques["ombre"]))
        calque = write_layer(image, surf, x, y, noms[role], page.get_parent(), position)
        neufs.append(calque)
        calques[role] = calque

    def tout():
        if "page" not in calques:
            calques["page"] = copy_page(image, target, noms["page"], image.get_item_position(target))
            neufs.append(calques["page"])
        write_mask(calques["page"], masque)
        for role in ("papier", "ombre", "rabat"):
            if dessins[role] is not None:
                ajoute(role, dessins[role])
        for role in ("papier", "ombre", "rabat"):       # l'effet choisi n'en a plus besoin
            if dessins[role] is None and role in calques:
                image.remove_layer(calques.pop(role))

    try:
        _sans_selection(image, tout)
    except Exception:
        for calque in neufs:
            try:
                image.remove_layer(calque)
            except Exception:
                pass
        raise
    return calques


# --------------------------------------------------------------------------
# Greffon
# --------------------------------------------------------------------------
class EffetsDePage(Gimp.PlugIn):
    def do_query_procedures(self):
        return [PROC]

    def do_set_i18n(self, name):
        return False

    def do_create_procedure(self, name):
        proc = Gimp.ImageProcedure.new(self, name, Gimp.PDBProcType.PLUGIN, self.run, None)
        proc.set_image_types("RGB*, GRAY*, INDEXED*")
        proc.set_sensitivity_mask(Gimp.ProcedureSensitivityMask.DRAWABLE)
        proc.set_menu_label(_("_Effets de page…"))
        proc.add_menu_path("<Image>/Filters/Decor/")
        proc.set_documentation(
            _("Coin de page qui tourne, papier arraché ou déchiré"),
            _("Fait tourner, arrache ou déchire la page que forme le calque, dans des calques "
              "séparés. L'original n'est pas modifié. Relancer le greffon sur un calque créé "
              "permet d'en changer les réglages."),
            name)
        proc.set_attribution("Miguel", "Miguel", "2026")
        proc.add_string_argument("settings", _("_Réglages"),
                                 _("Réglages au format JSON (vide : derniers réglages utilisés)"),
                                 "", GObject.ParamFlags.READWRITE)
        return proc

    def run(self, procedure, run_mode, image, drawables, config, run_data):
        def fail(msg):
            return procedure.new_return_values(Gimp.PDBStatusType.EXECUTION_ERROR,
                                               GLib.Error(_(NOM) + _(" : ") + msg))

        interactive = run_mode == Gimp.RunMode.INTERACTIVE
        # en script, le calque est celui passé en argument ; dans GIMP, c'est le même
        sel = list(drawables or [])
        if len(sel) != 1:
            return fail(_("sélectionnez un seul calque."))
        target = sel[0]
        if not isinstance(target, Gimp.Layer):          # le masque du calque était sélectionné
            try:
                target = Gimp.Layer.from_mask(target)
            except Exception:
                target = None
            if target is None:
                return fail(_("sélectionnez un calque, pas un canal."))
        if image.get_base_type() == Gimp.ImageBaseType.INDEXED:
            return fail(_("l'image est en couleurs indexées. Convertissez-la avec "
                          "Image ▸ Mode ▸ RVB, puis relancez."))
        if target.is_group():
            return fail(_("sélectionnez un calque, pas un groupe de calques."))

        # ---- calque déjà produit par le greffon -> mode modification
        jeu, params = {}, read_parasite(target)
        try:
            if params is not None:
                jeu = find_set(image, params)
                if "page" not in jeu:
                    return fail(_("le calque « page » de cet effet n'existe plus. Supprimez ses "
                                  "autres calques, puis relancez sur le calque d'origine."))
                target = jeu["page"]
                w, h = target.get_width(), target.get_height()
                fx, fy, fw, fh = params.get("_page") or (0, 0, 1, 1)
                rect = (int(round(fx * w)), int(round(fy * h)),
                        max(1, int(round(fw * w))), max(1, int(round(fh * h))))
            else:
                params = load_json(LAST_FILE, {})
                if not isinstance(params, dict):
                    params = {}
                w, h = target.get_width(), target.get_height()
                rect = page_rect(image, target)
        except ValueError as e:
            return fail(str(e))

        if not interactive:
            try:
                extra = config.get_property("settings")
                if extra:
                    params.update(json.loads(extra))
            except Exception as e:
                log_error("lecture des arguments")
                return fail(_("réglages illisibles (%s).") % e)

        # ---- réglages : fenêtre ou arguments
        p = core.normalize(public(params))
        scene = None
        try:
            if interactive:
                photo = read_surface(target)
                if not jeu and target.get_mask() is not None:
                    photo = self._masque_applique(target, photo)
                dessous = read_below(image, target, jeu.values(), w, h)
                dlg = Dialogue(photo, dessous, rect, p, bool(jeu))
                if not dlg.run():
                    return procedure.new_return_values(Gimp.PDBStatusType.CANCEL, GLib.Error())
                p = core.normalize(dlg.p)
                if dlg.prep is not None and dlg.prep_key == geometry_key(p):
                    scene = dlg.prep            # la validation reprend le calcul de l'aperçu
            if scene is None:
                scene = core.prepare(p, rect[2], rect[3])
        except Exception as e:
            log_error("préparation")
            return fail("%s: %s" % (type(e).__name__, e))
        if scene["info"]["message"]:
            return fail(scene["info"]["message"])
        save_json(LAST_FILE, p)

        image.undo_group_start()                # tout se défait en une seule étape
        try:
            calques = build(image, target, jeu, scene, p, rect)
        except Exception as e:
            log_error("création des calques")
            image.undo_group_end()
            Gimp.displays_flush()
            return fail("%s: %s" % (type(e).__name__, e))

        # ---- finition : une erreur n'annule pas les calques déjà créés
        warnings = []

        def step(label, func):
            try:
                func()
            except Exception as e:
                log_error(label)
                warnings.append("%s : %s: %s" % (label, type(e).__name__, e))

        garde = dict(p)
        garde["_jeu"] = params.get("_jeu") or uuid.uuid4().hex
        garde["_page"] = [rect[0] / float(w), rect[1] / float(h),
                          rect[2] / float(w), rect[3] / float(h)]
        garde["_date"] = datetime.datetime.now().strftime("%d/%m/%Y %H:%M")

        def enregistre():
            for role, calque in calques.items():
                write_parasite(calque, dict(garde, _role=role))
        step(_("enregistrement des réglages (effet modifiable)"), enregistre)
        if not jeu:
            step(_("masquage du calque d'origine"), lambda: target.set_visible(False))

        def selectionne():
            image.set_selected_layers([calques["page"]])
            calques["page"].set_edit_mask(False)        # peindre touche l'image, pas le masque
        step(_("sélection du calque"), selectionne)
        image.undo_group_end()
        Gimp.displays_flush()
        if warnings:
            Gimp.message(_(NOM) + _(" — effet créé, mais :") + "\n• " + "\n• ".join(warnings) +
                         "\n\n" + _("Détails : %s dans le dossier de profil GIMP.") % LOG_FILE)
        return procedure.new_return_values(Gimp.PDBStatusType.SUCCESS, GLib.Error())

    @staticmethod
    def _masque_applique(layer, photo):
        """La photo telle que son masque existant la montre (pour l'aperçu)."""
        w, h = photo.get_width(), photo.get_height()
        brut = bytes(layer.get_mask().get_buffer().get(
            Gegl.Rectangle.new(0, 0, w, h), 1.0, "Y u8", Gegl.AbyssPolicy.NONE))
        pas = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, w)
        data = bytearray(pas * h)
        for y in range(h):
            data[y * pas:y * pas + w] = brut[y * w:(y + 1) * w]
        masque = cairo.ImageSurface.create_for_data(data, cairo.FORMAT_A8, w, h, pas)
        out = cairo.ImageSurface(cairo.FORMAT_ARGB32, w, h)
        c = cairo.Context(out)
        c.set_source_surface(photo, 0, 0)
        c.mask_surface(masque, 0, 0)
        out.flush()
        return out


Gimp.main(EffetsDePage.__gtype__, sys.argv)
