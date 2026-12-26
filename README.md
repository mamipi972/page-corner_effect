# Effets de page / Page effects — GIMP 3

**[Français](#français)** · **[English](#english)**

![Les six effets, rendus par GIMP / The six effects, rendered by GIMP](captures/effets.png)

---

## Français

Faites tourner le coin d'une photo comme une page, arrachez-le, ou déchirez le
papier. Vous **attrapez le coin à la souris** dans l'aperçu et vous le tirez :
c'est presque tout. Sans IA, sans rien à installer : on copie un dossier.

![La fenêtre du greffon](captures/fenetre-coin.png)

### Installation

1. Téléchargez **[effets-de-page.zip](https://github.com/mamipi972/page-corner_effect/releases/latest/download/effets-de-page.zip)**.
   Il contient le dossier `effets-de-page`, déjà au bon nom.
2. Décompressez-le, puis copiez le dossier **`effets-de-page`** (celui qui contient
   directement les fichiers `.py`) dans le dossier des greffons de GIMP 3 :
   - **Windows** : `%APPDATA%\GIMP\3.0\plug-ins\`
   - **macOS** : `~/Library/Application Support/GIMP/3.0/plug-ins/`
   - **Linux** : `~/.config/GIMP/3.0/plug-ins/`

   Pour GIMP 3.2, remplacez `3.0` par `3.2`. Le chemin exact se lit dans
   **Édition ▸ Préférences ▸ Dossiers ▸ Greffons**.
3. Sous **macOS et Linux**, rendez le script exécutable (chemin à adapter) :

   ```bash
   chmod +x ~/.config/GIMP/3.0/plug-ins/effets-de-page/effets-de-page.py
   ```

4. Redémarrez GIMP. Le greffon est dans **Filtres ▸ Décoration ▸ Effets de page…**

**Le greffon n'apparaît pas ?** Le dossier doit s'appeler exactement
`effets-de-page` et ne pas être rangé dans un second dossier du même nom : le
chemin doit finir par `plug-ins/effets-de-page/effets-de-page.py`.

Avec Git, dans le dossier des greffons :

```bash
git clone https://github.com/mamipi972/page-corner_effect.git effets-de-page
```

Si vous aviez l'ancienne version, supprimez son dossier `page-effects` : son
sous-menu **Filtres ▸ Effets de page** disparaît avec lui.

![Le greffon dans le menu Filtres ▸ Décoration](captures/menu-fr.png)

### Utilisation

1. Placez la photo à découvrir dans un calque **en dessous** (facultatif : sans
   elle, le dessous est transparent).
2. Sélectionnez le calque du dessus, puis **Filtres ▸ Décoration ▸ Effets de page…**
3. Cliquez sur l'une des six vignettes : elles montrent l'effet sur **votre** image.
4. Dans l'aperçu, tirez le coin, ou cliquez pour placer le trou ou la bande.
5. **Appliquer**.

| Réglage | Rôle |
|---|---|
| **Coin** | Le coin concerné, ou les quatre à la fois. |
| **Taille (%)** | Coin : jusqu'où il est tiré. Bords : profondeur des dents. Trou : largeur. Bande : hauteur. |
| **Inclinaison (°)** | Penche le pli, la ligne arrachée ou le trou. |
| **Ombre (%)** | Force des ombres ; 0 pour aucune. |
| **Papier** | Couleur du dos de la page et du bord déchiré. |
| **🎲 Autre déchirure** | Déchire le papier autrement, sans rien changer d'autre. |
| **Réinitialiser** | Revient aux réglages d'origine, en gardant l'effet choisi. |

Un réglage sans effet est grisé. Tirer le coin règle à la fois le coin, la
taille et l'inclinaison.

**Une partie de l'image seulement** : faites une sélection avant de lancer le
greffon. Le rectangle qui l'entoure devient la page.

### Ce que le greffon crée

Des calques séparés, au-dessus de l'original :

- `Effets de page : page` : une copie de la photo, découpée par un masque ;
- `Effets de page : papier` : le bord blanc des déchirures ;
- `Effets de page : ombre` ;
- `Effets de page : rabat` : le dos de la page, ou le rouleau de la bande.

**L'original n'est pas modifié** : son œil est seulement fermé. Tout se défait
en une seule annulation (**Ctrl+Z**).

### Modifier un effet

Sélectionnez l'un de ses calques et relancez le greffon : les réglages
reviennent, et les calques sont mis à jour sur place. Cela marche aussi après
avoir enregistré et rouvert le fichier XCF. Les retouches faites sur l'image du
calque « page » sont gardées ; celles faites sur son masque, sur le papier,
l'ombre ou le rabat sont refaites.

![Modification d'un effet](captures/fenetre-trou-modification.png)

### Langue

En français si GIMP est en français, en anglais sinon.

### Utilisation en script

Dans **Filtres ▸ Développement ▸ Python-Fu ▸ Console** :

```python
image = Gimp.get_images()[0]
proc = Gimp.get_pdb().lookup_procedure("plug-in-effets-de-page")
cfg = proc.create_config()
cfg.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
cfg.set_property("image", image)
cfg.set_core_object_array("drawables", image.get_selected_layers())
cfg.set_property("settings", '{"effet": "tourne", "coin": "hd", "taille": 40}')
proc.run(cfg)
```

- `effet` : `tourne`, `tourne_dechire`, `arrache`, `bords`, `trou`, `bande`
- `coin` : `bd`, `bg`, `hd`, `hg`, `tous`
- `taille`, `inclinaison`, `ombre`, `couleur` (`[r, v, b]` de 0 à 1), `graine`
- `x`, `y` : place du trou ou de la bande, en % de la page

Un réglage absent reprend la dernière valeur utilisée. Les procédures de
l'ancienne version (`plug-in-pe-page-curl`, `plug-in-pe-paper-tear`) n'existent plus.

### Limites

- Une image en couleurs indexées doit d'abord passer en **Image ▸ Mode ▸ RVB**.
- Le greffon traite un calque, pas un groupe.
- La bande s'arrache toujours de gauche à droite.
- L'aperçu ne montre pas les calques situés au-dessus de celui qui est traité.
- Le dos de la page est d'une couleur unie : la photo n'y transparaît pas.
- En cas d'erreur, joignez à votre signalement le fichier
  `effets-de-page-erreurs.log` du dossier de profil de GIMP.

### Tests et état de vérification

```bash
xvfb-run -a python3 -m unittest discover -s tests -t tests
```

Les 45 tests tournent sans GIMP, avec une doublure de son API.

Constat du **2026-12-26**, version 2.0, sur **GIMP 3.2.2 sous Linux** (écran
virtuel, commandé par script) : menu, fenêtre en français et en anglais, geste
à la souris, création, modification et annulation. Les six effets ont été créés
par script, ainsi que des essais avec une sélection, des niveaux de gris, un masque
existant, un groupe, une image en 32 bits flottants et un fichier XCF rouvert.
Durée mesurée par script : 0,5 à 0,7 s sur 2400 × 1600, 1,7 à 3,5 s sur 6000 × 4000.

Essayé aussi par l'auteur sur **GIMP 3.2.8 sous Windows** (Intel N100, 8 Go de
mémoire) : installation, trou déchiré et son ombre.

**Pas encore essayé** : macOS, GIMP 3.0.

### Licence

Copyright © 2026 Miguel. Logiciel libre sous licence GNU GPL, version 3 ou
ultérieure, comme GIMP, et sans aucune garantie. Texte complet : `LICENSE`.

SPDX-License-Identifier: `GPL-3.0-or-later`

---

## English

Turn the corner of a photo like a page, tear it off, or rip the paper. You
**grab the corner with the mouse** in the preview and drag it: that is nearly
all there is to it. No AI, nothing to install: just copy a folder.

![The plug-in window](captures/window-en.png)

### Installation

1. Download **[effets-de-page.zip](https://github.com/mamipi972/page-corner_effect/releases/latest/download/effets-de-page.zip)**.
   It contains the `effets-de-page` folder, already correctly named.
2. Unzip it, then copy the **`effets-de-page`** folder (the one that directly
   contains the `.py` files) into the GIMP 3 plug-ins folder:
   - **Windows**: `%APPDATA%\GIMP\3.0\plug-ins\`
   - **macOS**: `~/Library/Application Support/GIMP/3.0/plug-ins/`
   - **Linux**: `~/.config/GIMP/3.0/plug-ins/`

   For GIMP 3.2, replace `3.0` with `3.2`. The exact path is shown in
   **Edit ▸ Preferences ▸ Folders ▸ Plug-ins**.
3. On **macOS and Linux**, make the script executable (adapt the path):

   ```bash
   chmod +x ~/.config/GIMP/3.0/plug-ins/effets-de-page/effets-de-page.py
   ```

4. Restart GIMP. The plug-in is under **Filters ▸ Decor ▸ Page effects…**

**The plug-in does not show up?** The folder must be named exactly
`effets-de-page` and must not sit inside a second folder of the same name: the
path must end with `plug-ins/effets-de-page/effets-de-page.py`.

With Git, in the plug-ins folder:

```bash
git clone https://github.com/mamipi972/page-corner_effect.git effets-de-page
```

If you had the previous version, delete its `page-effects` folder: its
**Filters ▸ Effets de page** submenu goes away with it.

### Usage

1. Put the photo to reveal in a layer **below** (optional: without it, the area
   under the page is transparent).
2. Select the upper layer, then **Filters ▸ Decor ▸ Page effects…**
3. Click one of the six thumbnails: they show the effect on **your** image.
4. In the preview, drag the corner, or click to place the hole or the strip.
5. **Apply**.

| Setting | Purpose |
|---|---|
| **Corner** | Which corner, or all four at once. |
| **Size (%)** | Corner: how far it is pulled. Edges: depth of the jagged edge. Hole: width. Strip: height. |
| **Tilt (°)** | Tilts the fold, the torn line or the hole. |
| **Shadow (%)** | Strength of the shadows; 0 for none. |
| **Paper** | Color of the back of the page and of the torn edge. |
| **🎲 Another tear** | Tears the paper differently, without changing anything else. |
| **Reset** | Back to the original settings, keeping the chosen effect. |

A setting that has no effect is grayed out. Dragging the corner sets the
corner, the size and the tilt together.

**Only part of the image**: make a selection before running the plug-in. The
rectangle around it becomes the page.

### What the plug-in creates

Separate layers, above the original:

- `Page effects: page`: a copy of the photo, cut out by a mask;
- `Page effects: paper`: the white edge of the tears;
- `Page effects: shadow`;
- `Page effects: flap`: the back of the page, or the roll of the strip.

**The original is not modified**: it is only hidden (its eye is off).
Everything is undone in a single step (**Ctrl+Z**).

### Editing an effect

Select one of its layers and run the plug-in again: the settings come back and
the layers are updated in place. This also works after saving and reopening the
XCF file. Retouching done on the image of the “page” layer is kept; changes to
its mask, to the paper, the shadow or the flap are redone.

### Language

French if GIMP is in French, English otherwise.

### Scripting

In **Filters ▸ Development ▸ Python-Fu ▸ Console**:

```python
image = Gimp.get_images()[0]
proc = Gimp.get_pdb().lookup_procedure("plug-in-effets-de-page")
cfg = proc.create_config()
cfg.set_property("run-mode", Gimp.RunMode.NONINTERACTIVE)
cfg.set_property("image", image)
cfg.set_core_object_array("drawables", image.get_selected_layers())
cfg.set_property("settings", '{"effet": "tourne", "coin": "hd", "taille": 40}')
proc.run(cfg)
```

- `effet` (effect): `tourne` turning corner, `tourne_dechire` corner and torn
  edges, `arrache` torn-off corner, `bords` torn edges, `trou` torn hole,
  `bande` torn strip
- `coin` (corner): `bd` bottom right, `bg` bottom left, `hd` top right,
  `hg` top left, `tous` all four
- `taille` size, `inclinaison` tilt, `ombre` shadow, `couleur` paper color
  (`[r, g, b]` from 0 to 1), `graine` seed of the tear
- `x`, `y`: place of the hole or strip, in % of the page

A missing setting takes the last value used. The procedures of the previous
version (`plug-in-pe-page-curl`, `plug-in-pe-paper-tear`) no longer exist.

### Limits

- An image with indexed colors must first be converted with **Image ▸ Mode ▸ RGB**.
- The plug-in works on a layer, not on a layer group.
- The strip always tears from left to right.
- The preview does not show the layers above the one being processed.
- The back of the page is a plain color: the photo does not show through.
- If an error occurs, attach the file `effets-de-page-erreurs.log` from the GIMP
  profile folder to your report.

### Tests and verification status

```bash
xvfb-run -a python3 -m unittest discover -s tests -t tests
```

The 45 tests run without GIMP, using a stand-in for its API.

As of **2026-12-26**, version 2.0, on **GIMP 3.2.2 on Linux** (virtual screen,
driven by a script): menu, window in French and in English, mouse gesture,
creation, editing and undo. The six effects were created by script, along with
trials using a selection, grayscale, an existing mask, a layer group, a 32-bit
floating point image and a reopened XCF file. Time measured by script: 0.5 to 0.7 s
at 2400 × 1600, 1.7 to 3.5 s at 6000 × 4000.

Also tried by the author on **GIMP 3.2.8 on Windows** (Intel N100, 8 GB of
memory): installation, torn hole and its shadow.

**Not tried yet**: macOS, GIMP 3.0.

### License

Copyright © 2026 Miguel. Free software under the GNU GPL, version 3 or later,
like GIMP, and without any warranty. Full text: `LICENSE`.

SPDX-License-Identifier: `GPL-3.0-or-later`
