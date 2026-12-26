# -*- coding: utf-8 -*-
"""
Doublure de l'API GIMP 3, pour exécuter le greffon hors de GIMP.

Le greffon appelle Gimp.main() dès son chargement : sans cette doublure, il
est impossible de l'importer pour tester quoi que ce soit.

Seuls Gimp, GimpUi et Gegl sont simulés. GTK, GLib et GObject sont les vrais :
la fenêtre du greffon est donc construite pour de bon (il faut PyGObject et
GTK 3, et un écran — réel ou virtuel, par exemple avec xvfb-run).

Reprise de « Chute de neige » et complétée pour « Effets de page » : copie d'un
calque, masque de calque et sa mise à jour, sélection et ses bornes, groupes.
Ces appels ont été exécutés dans GIMP 3.2.2 (voir « État de vérification »
dans le README).

Ce que la doublure garantit : le greffon enchaîne correctement ses étapes et
manipule des tampons de la bonne taille. Ce qu'elle ne garantit pas : que le
vrai GIMP se comporte comme elle. Les appels simulés reprennent ceux de
greffons qui tournent dans GIMP 3 (fontwork, page-effects, grid-checker).
"""
import importlib.util
import os
import sys
import tempfile
import types

import cairo
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import GObject, Gtk  # noqa: E402

RACINE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MESSAGES = []
IMAGES = []             # toutes les images créées (pour retrouver la nouvelle animation)
HORS_GROUPE = []        # modifications faites hors d'un groupe d'annulation ouvert
DUPLICATIONS = []       # images copiées par image.duplicate() (lecture lente dans GIMP)
LECTURES = []           # formats demandés à buffer.get
ECRITURES = []          # formats donnés à buffer.set
PROGRES = []
FICHIERS = {}           # chemin -> fonction qui fabrique l'image (Gimp.file_load)
PROCS_PDB = {}          # nom -> fonction appelée par proc.run(cfg)
_ITEMS = {}
_IDS = [100]
_PROFIL = [None]


def _new_id():
    _IDS[0] += 1
    return _IDS[0]


class _Enum:
    def __init__(self, *noms):
        for i, nom in enumerate(noms):
            setattr(self, nom, i)


# ------------------------------------------------------------------ Gegl
class Rectangle:
    def __init__(self, x, y, w, h):
        self.x, self.y, self.width, self.height = x, y, w, h

    @classmethod
    def new(cls, x, y, w, h):
        return cls(x, y, w, h)


class FauxBuffer:
    """Tampon de pixels. `fmt` rappelle le format du dernier dépôt."""

    def __init__(self, w, h, channels=4, data=None):
        self.w, self.h, self.channels = w, h, channels
        self.data = bytearray(data) if data is not None else bytearray(w * h * channels)
        self.fmt = {4: "R'G'B'A u8", 3: "R'G'B' u8"}.get(channels, "Y u8")

    def get(self, rect, scale, fmt, abyss):
        assert scale == 1.0, "le greffon lit toujours à l'échelle 1"
        LECTURES.append(fmt)
        if fmt == "cairo-ARGB32" and self.fmt == "R'G'B'A u8":
            # conversion de babl : RGBA droit -> BGRA prémultiplié
            brut = self._get_raw(rect)
            out = bytearray(len(brut))
            for k in range(0, len(brut), 4):
                r, g, b, a = brut[k:k + 4]
                out[k:k + 4] = bytes(((b * a + 127) // 255, (g * a + 127) // 255,
                                      (r * a + 127) // 255, a))
            return bytes(out)
        assert fmt == self.fmt, "format demandé %r, tampon en %r" % (fmt, self.fmt)
        return self._get_raw(rect)

    def _get_raw(self, rect):
        c = self.channels
        out = bytearray()
        for y in range(rect.y, rect.y + rect.height):
            for x0, x1 in ((rect.x, rect.x + rect.width),):
                if 0 <= y < self.h and x0 >= 0 and x1 <= self.w:
                    out += self.data[(y * self.w + x0) * c:(y * self.w + x1) * c]
                else:                       # hors du tampon : zéro (AbyssPolicy.NONE)
                    for x in range(x0, x1):
                        if 0 <= y < self.h and 0 <= x < self.w:
                            out += self.data[(y * self.w + x) * c:(y * self.w + x + 1) * c]
                        else:
                            out += bytes(c)
        return bytes(out)

    def set(self, rect, fmt, data):
        assert fmt in ("cairo-ARGB32", "R'aG'aB'aA u8", "R'G'B' u8", "Y u8"), fmt
        assert (fmt == "Y u8") == (self.channels == 1), "format %r pour %d canaux" % (fmt, self.channels)
        assert (rect.width, rect.height) == (self.w, self.h)
        c = {"R'G'B' u8": 3, "Y u8": 1}.get(fmt, 4)
        assert len(data) == self.w * self.h * c, "taille du tampon : %d octets attendus, %d reçus" % (
            self.w * self.h * c, len(data))
        ECRITURES.append(fmt)
        self.data = bytearray(data)
        self.channels = c
        self.fmt = fmt

    def bgra(self):
        """Pixels en BGRA (ordre de cairo), quel que soit le format du dépôt."""
        if self.fmt == "R'G'B' u8":
            out = bytearray(self.w * self.h * 4)
            out[0::4], out[1::4], out[2::4] = self.data[2::3], self.data[1::3], self.data[0::3]
            out[3::4] = b"\xff" * (self.w * self.h)
            return bytes(out)
        return bytes(self.data)

    def flush(self):
        pass

    def alpha(self):
        """Canal alpha (un octet par pixel), quel que soit le format déposé."""
        return bytes(self.data[3::4])


# ------------------------------------------------------------------ Gimp
class FauxParasite:
    def __init__(self, name, flags, data):
        self.name, self.flags, self._data = name, flags, bytes(data)

    @classmethod
    def new(cls, name, flags, data):
        return cls(name, flags, data)

    def get_data(self):
        return list(self._data)


class FauxItem:
    def __init__(self, image, name):
        self.image, self.name = image, name
        self.id = _new_id()
        self.valid = True
        self.visible = True
        self.parasites = {}
        _ITEMS[self.id] = self

    def get_id(self):
        return self.id

    def is_valid(self):
        return self.valid

    def get_image(self):
        return self.image

    def get_name(self):
        return self.name

    def set_name(self, name):
        self.name = name

    def get_visible(self):
        return self.visible

    def set_visible(self, v):
        self.visible = bool(v)

    def get_parent(self):
        return getattr(self, "parent", None)

    def get_parasite(self, name):
        return self.parasites.get(name)

    def attach_parasite(self, par):
        self.parasites[par.name] = par


class FauxLayer(FauxItem):
    def __init__(self, image, name, w, h, data=None):
        FauxItem.__init__(self, image, name)
        self.w, self.h = w, h
        self.ox = self.oy = 0
        self.buffer = FauxBuffer(w, h, 4, data)
        self.shadow = None
        self.updates = 0

    @classmethod
    def new(cls, image, name, w, h, ltype, opacity, mode):
        layer = cls(image, name, w, h)
        layer.type = ltype
        return layer

    def get_width(self):
        return self.w

    def get_height(self):
        return self.h

    def get_visible(self):
        return self.visible

    def get_opacity(self):
        return getattr(self, "opacity", 100.0)

    def get_mode(self):
        return getattr(self, "mode", 0)

    def get_mask(self):
        return getattr(self, "mask", None)

    def is_group(self):
        return getattr(self, "groupe", False)

    def get_children(self):
        return list(self.enfants)

    def copy(self):
        c = FauxLayer(self.image, self.name + " copie", self.w, self.h, self.buffer.data)
        c.buffer.fmt, c.buffer.channels = self.buffer.fmt, self.buffer.channels
        c.ox, c.oy, c.visible, c.parasites = self.ox, self.oy, self.visible, dict(self.parasites)
        if self.get_mask() is not None:
            c.mask = FauxMask(self.w, self.h, self.get_mask().buffer.data)
        return c

    def create_mask(self, kind):
        return FauxMask(self.w, self.h, b"\xff" * (self.w * self.h))

    def add_mask(self, mask):
        assert self in self.image.layers, "le calque doit être dans l'image"
        self.mask, self.edit_mask = mask, True

    def remove_mask(self, mode):
        assert mode == MaskApplyMode.APPLY
        d = self.buffer.data
        for i, m in enumerate(self.mask.buffer.data):
            d[i * 4 + 3] = (d[i * 4 + 3] * m + 127) // 255
        self.mask = None

    def set_edit_mask(self, v):
        self.edit_mask = v

    def has_alpha(self):
        return self.buffer.channels == 4

    def get_offsets(self):
        return (True, self.ox, self.oy)

    def set_offsets(self, x, y):
        self.ox, self.oy = x, y

    def get_buffer(self):
        return self.buffer

    def get_shadow_buffer(self):
        self.shadow = FauxBuffer(self.w, self.h, 4)
        return self.shadow

    def merge_shadow(self, undo):
        assert undo is True, "la modification doit être annulable"
        assert self.image.selection_empty, "une sélection limiterait l'écriture"
        self.buffer, self.shadow = self.shadow, None

    def resize(self, w, h, ox, oy):
        if (w, h) != (self.w, self.h):
            self.w, self.h = w, h
            self.buffer = FauxBuffer(w, h, 4)

    def update(self, x, y, w, h):
        self.updates += 1


class FauxMask:
    """Masque de calque : un octet par pixel."""

    def __init__(self, w, h, data):
        self.w, self.h = w, h
        self.buffer, self.shadow = FauxBuffer(w, h, 1, data), None

    def get_buffer(self):
        return self.buffer

    def get_shadow_buffer(self):
        self.shadow = FauxBuffer(self.w, self.h, 1)
        return self.shadow

    def merge_shadow(self, undo):
        assert undo is True
        self.buffer, self.shadow = self.shadow, None

    def update(self, x, y, w, h):
        pass


class FauxTextLayer(FauxLayer):
    INTERLIGNE = 1.25

    def __init__(self, image, text, font, size, unit):
        self.text, self.font, self.size = text, font, size
        n = len(text.split("\n"))
        FauxLayer.__init__(self, image, text[:20], 10, int(round(n * size * self.INTERLIGNE)))

    @classmethod
    def new(cls, image, text, font, size, unit):
        return cls(image, text, font, size, unit)

    def set_justification(self, j):
        pass


class FauxPath(FauxItem):
    def __init__(self, image, name):
        FauxItem.__init__(self, image, name)
        self.strokes = []

    @classmethod
    def new(cls, image, name):
        return cls(image, name)

    @classmethod
    def new_from_text_layer(cls, image, tl):
        """Contours du texte au format des tracés GIMP (poignée, ancre, poignée)."""
        path = cls(image, "texte")
        surf = cairo.RecordingSurface(cairo.CONTENT_COLOR_ALPHA, None)
        ctx = cairo.Context(surf)
        ctx.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
        ctx.set_font_size(tl.size)
        lh = tl.size * FauxTextLayer.INTERLIGNE
        for i, line in enumerate(tl.text.split("\n")):
            ctx.move_to(0, i * lh + tl.size)
            ctx.text_path(line)
        cur = None
        for kind, pts in ctx.copy_path():
            if kind == cairo.PATH_MOVE_TO:
                cur = [[pts[0], pts[1]] * 3]
            elif kind == cairo.PATH_LINE_TO and cur:
                cur.append([pts[0], pts[1]] * 3)
            elif kind == cairo.PATH_CURVE_TO and cur:
                cur[-1][4:6] = [pts[0], pts[1]]
                cur.append([pts[2], pts[3], pts[4], pts[5], pts[4], pts[5]])
            elif kind == cairo.PATH_CLOSE_PATH and cur:
                if len(cur) > 2 and cur[-1][2:4] == cur[0][2:4]:
                    cur[0][0:2] = cur[-1][0:2]
                    cur.pop()
                path.strokes.append(([v for a in cur for v in a], True))
                cur = None
        return path

    def get_strokes(self):
        return list(range(len(self.strokes)))

    def stroke_get_points(self, sid):
        pts, closed = self.strokes[sid]
        return (0, pts, closed)

    def stroke_new_from_points(self, kind, pts, closed):
        self.strokes.append((list(pts), closed))
        return len(self.strokes) - 1


class FauxChannel(FauxItem):
    def __init__(self, image, data=None):
        FauxItem.__init__(self, image, "Sélection")
        self.buffer = FauxBuffer(image.w, image.h, 1, data)

    def get_buffer(self):
        return self.buffer


class FauxImage:
    def __init__(self, w, h, gray=False):
        self.w, self.h, self.gray = w, h, gray
        self.id = _new_id()
        self.layers = []            # du haut de la pile vers le bas
        self.paths = []
        self.selected = []
        self.selection = FauxChannel(self)
        self.selection_empty = True
        self.undo_depth = 0
        self.undo_groups = 0
        self.undo_enabled = True
        self.deleted = False
        self.parasites = {}
        self.file = None
        self.displayed = 0
        IMAGES.append(self)

    @classmethod
    def new(cls, w, h, base_type):
        return cls(w, h)

    @staticmethod
    def get_by_id(image_id):
        for im in IMAGES:
            if im.id == image_id:
                return im
        return None

    def get_id(self):
        return self.id

    def get_width(self):
        return self.w

    def get_height(self):
        return self.h

    def get_base_type(self):
        if getattr(self, "indexee", False):
            return ImageBaseType.INDEXED
        return ImageBaseType.GRAY if self.gray else ImageBaseType.RGB

    def is_valid(self):
        return not self.deleted

    def get_layers(self):
        return list(self.layers)

    def get_file(self):
        return self.file

    def get_parasite(self, name):
        return self.parasites.get(name)

    def attach_parasite(self, par):
        self.parasites[par.name] = par

    def duplicate(self):
        DUPLICATIONS.append(self)
        d = FauxImage(self.w, self.h, self.gray)
        for l in self.layers:
            c = FauxLayer(d, l.name, l.w, l.h, l.buffer.data)
            c.ox, c.oy, c.visible = l.ox, l.oy, l.visible
            c.buffer.fmt = l.buffer.fmt
            d.layers.append(c)
        return d

    def merge_visible_layers(self, merge_type):
        """Fusion des calques visibles, à la taille de l'image (RGBA droit, opérateur « over »)."""
        vis = [l for l in self.layers if l.visible]
        if not vis:
            return None
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, self.w, self.h)
        ctx = cairo.Context(surf)
        for l in reversed(vis):                 # du bas vers le haut
            ls = cairo.ImageSurface.create_for_data(
                bytearray(l.buffer.get(Rectangle(0, 0, l.w, l.h), 1.0, "cairo-ARGB32", 0)),
                cairo.FORMAT_ARGB32, l.w, l.h, l.w * 4)
            ctx.set_source_surface(ls, l.ox, l.oy)
            ctx.paint()
        surf.flush()
        m = FauxLayer(self, "fusion", self.w, self.h, bytes(surf.get_data()))
        m.buffer.fmt = "cairo-ARGB32"
        for l in vis:
            self.layers.remove(l)
        self.layers.insert(0, m)
        return m

    def undo_enable(self):
        self.undo_enabled = True

    def get_selected_layers(self):
        return list(self.selected)

    def set_selected_layers(self, layers):
        self.selected = list(layers)

    def insert_layer(self, layer, parent, position):
        assert parent is None, "la doublure ne gère que le premier niveau"
        self.layers.insert(position, layer)
        if self.undo_depth <= 0 and self.undo_enabled and self.undo_groups:
            HORS_GROUPE.append(("insert_layer", layer.name))

    def remove_layer(self, layer):
        self.layers.remove(layer)
        layer.valid = False
        if self.undo_depth <= 0 and self.undo_enabled and self.undo_groups:
            HORS_GROUPE.append(("remove_layer", layer.name))

    def get_item_position(self, layer):
        return self.layers.index(layer)

    def insert_path(self, path, parent, position):
        self.paths.insert(position, path)

    def get_selection(self):
        return self.selection

    def select(self, data):
        """Pour les tests : pose une sélection (un octet par pixel de l'image)."""
        self.selection = FauxChannel(self, data)
        self.selection_empty = not any(data)

    def select_item(self, op, item):
        self.selection, self.selection_empty = item, not any(item.buffer.data)

    def remove_channel(self, ch):
        pass

    def undo_group_start(self):
        self.undo_depth += 1
        self.undo_groups += 1

    def undo_group_end(self):
        self.undo_depth -= 1

    def undo_disable(self):
        self.undo_enabled = False

    def delete(self):
        self.deleted = True


class _Selection:
    @staticmethod
    def is_empty(image):
        return image.selection_empty

    @staticmethod
    def save(image):
        return FauxChannel(image, image.selection.buffer.data)

    @staticmethod
    def bounds(image):
        d, w = image.selection.buffer.data, image.w
        px = [(i % w, i // w) for i, v in enumerate(d) if v]
        if image.selection_empty or not px:
            return (True, False, 0, 0, image.w, image.h)
        xs, ys = [q[0] for q in px], [q[1] for q in px]
        return (True, True, min(xs), min(ys), max(xs) + 1, max(ys) + 1)

    @staticmethod
    def none(image):
        image.selection_empty = True


class FauxFont:
    def __init__(self, name):
        self.name = name

    def get_name(self):
        return self.name

    @classmethod
    def get_by_name(cls, name):
        return cls(name)


class _Display:
    @staticmethod
    def new(image):
        image.displayed += 1
        return image


def _file_load(run_mode, gfile):
    fabrique = FICHIERS.get(gfile.get_path())
    if fabrique is None:
        raise RuntimeError("fichier introuvable")
    return fabrique()


class _ProcPDB:
    def __init__(self, name):
        self.name = name

    def create_config(self):
        return types.SimpleNamespace(values={}, set_property=lambda k, v: None,
                                     set_core_object_array=lambda k, v: None)

    def run(self, cfg):
        return PROCS_PDB[self.name](cfg)


class _PDB:
    def lookup_procedure(self, name):
        return _ProcPDB(name) if name in PROCS_PDB else None


class _ItemNS:
    @staticmethod
    def get_by_id(item_id):
        return _ITEMS.get(item_id)


class _Unit:
    @staticmethod
    def pixel():
        return "px"


class FauxProcedure:
    def __init__(self, plugin, name, kind, run, data):
        self.plugin, self.name, self.run_func = plugin, name, run
        self.menu_label = self.image_types = self.sensitivity = None
        self.menu_paths = []
        self.documentation = self.attribution = None
        self.arguments = {}

    @classmethod
    def new(cls, plugin, name, kind, run, data):
        return cls(plugin, name, kind, run, data)

    def set_image_types(self, t):
        self.image_types = t

    def set_sensitivity_mask(self, m):
        self.sensitivity = m

    def set_menu_label(self, label):
        self.menu_label = label

    def add_menu_path(self, path):
        self.menu_paths.append(path)

    def set_documentation(self, blurb, help_text, help_id):
        self.documentation = (blurb, help_text, help_id)

    def set_attribution(self, authors, copyright_, date):
        self.attribution = (authors, copyright_, date)

    def add_string_argument(self, name, nick, blurb, value, flags):
        self.arguments[name] = value

    def new_return_values(self, status, error):
        return (status, error)


class FauxConfig:
    def __init__(self, **values):
        self.values = values

    def get_property(self, name):
        return self.values.get(name, "")


class PlugIn(object):
    # GObject expose __gtype__ sur toute classe enregistrée ; le greffon le
    # passe à Gimp.main() dès son chargement.
    __gtype__ = "FauxGType"


ImageBaseType = _Enum("RGB", "GRAY", "INDEXED")
PDBStatusType = _Enum("EXECUTION_ERROR", "CALLING_ERROR", "PASS_THROUGH", "SUCCESS", "CANCEL")
MaskApplyMode = _Enum("APPLY", "DISCARD")
RunMode = _Enum("INTERACTIVE", "NONINTERACTIVE", "WITH_LAST_VALS")


def _gimp_module():
    m = types.ModuleType("Gimp")
    m.PlugIn = PlugIn
    m.Image = FauxImage
    m.Layer = FauxLayer
    m.TextLayer = FauxTextLayer
    m.Path = FauxPath
    m.Font = FauxFont
    m.Parasite = FauxParasite
    m.Selection = _Selection
    m.Item = _ItemNS
    m.Unit = _Unit
    m.ImageProcedure = FauxProcedure
    m.ImageBaseType = ImageBaseType
    m.PDBStatusType = PDBStatusType
    m.RunMode = RunMode
    m.MaskApplyMode = MaskApplyMode
    m.AddMaskType = _Enum("WHITE", "BLACK")
    m.ImageType = _Enum("RGB_IMAGE", "RGBA_IMAGE", "GRAY_IMAGE", "GRAYA_IMAGE")
    m.LayerMode = _Enum("NORMAL", "NORMAL_LEGACY", "MULTIPLY")
    m.TextJustification = _Enum("LEFT", "RIGHT", "CENTER", "FILL")
    m.ChannelOps = _Enum("ADD", "SUBTRACT", "REPLACE", "INTERSECT")
    m.PathStrokeType = _Enum("BEZIER")
    m.PDBProcType = _Enum("INTERNAL", "PLUGIN")
    m.ProcedureSensitivityMask = types.SimpleNamespace(DRAWABLE=4, DRAWABLES=8, NO_DRAWABLES=16)
    m.PARASITE_PERSISTENT, m.PARASITE_UNDOABLE = 1, 2
    m.directory = lambda: _PROFIL[0]
    m.context_get_font = lambda: FauxFont("Sans-serif Bold")
    m.message = MESSAGES.append
    m.MergeType = _Enum("EXPAND_AS_NECESSARY", "CLIP_TO_IMAGE", "CLIP_TO_BOTTOM_LAYER",
                        "FLATTEN_IMAGE")
    m.Display = _Display
    m.progress_init = lambda text: PROGRES.append(("init", text))
    m.progress_update = lambda f: PROGRES.append(("update", f))
    m.file_load = _file_load
    m.get_pdb = lambda: _PDB()
    m.displays_flush = lambda: None
    m.main = lambda gtype, argv: None
    return m


def _gegl_module():
    m = types.ModuleType("Gegl")
    m.Rectangle = Rectangle
    m.AbyssPolicy = _Enum("NONE", "CLAMP", "LOOP", "BLACK", "WHITE")
    return m


class _FauxDialog(Gtk.Dialog):
    def __init__(self, title="", role=""):
        Gtk.Dialog.__init__(self, title=title)


class _FauxFontChooser(Gtk.Button):
    __gsignals__ = {"resource-set": (GObject.SignalFlags.RUN_FIRST, None, (object, bool))}

    def __init__(self, label, font):
        Gtk.Button.__init__(self, label=font.get_name())
        self.font = font

    @classmethod
    def new(cls, label, something, font):
        return cls(label, font)

    def get_resource(self):
        return self.font


def _gimpui_module():
    m = types.ModuleType("GimpUi")
    m.init = lambda name: None
    m.Dialog = _FauxDialog
    m.FontChooser = _FauxFontChooser
    return m


def charger(script="mon-greffon.py", profil=None):
    """Installe la doublure et charge le greffon `script`. Renvoie (module du greffon, Gimp)."""
    import gi.repository as depot

    _PROFIL[0] = profil or tempfile.mkdtemp(prefix="faux-profil-gimp-")
    reel = gi.require_version

    def require_version(espace, version):
        if espace not in ("Gimp", "GimpUi", "Gegl"):
            reel(espace, version)

    gi.require_version = require_version
    modules = {"Gimp": _gimp_module(), "GimpUi": _gimpui_module(), "Gegl": _gegl_module()}
    for nom, module in modules.items():
        sys.modules["gi.repository." + nom] = module
        setattr(depot, nom, module)
    try:
        spec = importlib.util.spec_from_file_location(
            "greffon_sous_test", os.path.join(RACINE, script))
        greffon = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(greffon)
    finally:
        gi.require_version = reel
    return greffon, modules["Gimp"]


def image_avec_calque(rgba, w, h, gray=False):
    """Image factice contenant un seul calque « Photo », sélectionné."""
    image = FauxImage(w, h, gray)
    calque = FauxLayer(image, "Photo", w, h, rgba)
    image.insert_layer(calque, None, 0)
    image.set_selected_layers([calque])
    return image, calque
