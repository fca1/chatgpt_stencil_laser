# Gerber Kapton UV Flask

Application Python locale pour transformer un fichier Gerber de pate a braser en fichier DXF utilisable dans LightBurn ou un logiciel de decoupe/ablation laser UV.

L'objectif est de fabriquer un pochoir Kapton a partir des ouvertures de pate a braser d'un PCB. L'application lit les pastilles du Gerber, applique un offset en millimetres, verifie les contours, affiche une previsualisation, puis exporte un DXF.

## Ce que fait l'application

- Charge un fichier Gerber de solder paste, par exemple exporte depuis Fusion 360 ou Eagle.
- Detecte les ouvertures de pate a braser: apertures circulaires, rectangulaires, oblongues et polygonales simples.
- Applique un offset positif ou negatif aux contours.
- Genere une previsualisation SVG dans l'interface web.
- Verifie que les contours produits sont fermes.
- Exporte un fichier DXF ASCII en millimetres.
- Sauvegarde les parametres dans un fichier XML pour pouvoir relancer le meme traitement plus tard.
- Peut fonctionner avec une interface web Flask ou en ligne de commande sans interface.

## Prerequis

- Python 3.10 ou plus recent.
- Un environnement virtuel Python recommande.
- Les dependances listees dans `requirements.txt`:
  - Flask
  - Shapely

## Installation

Depuis un terminal PowerShell:

```powershell
cd C:\Users\frant\Downloads\gerber_kapton_uv_flask
python -m venv .venv
.\.venv\Scripts\activate
python -m pip install -r requirements.txt
```

## Lancer l'application web

### Methode simple sous Windows

Double-cliquer sur:

```text
startStencil.bat
```

Le script cree l'environnement virtuel si besoin, verifie les dependances, choisit un port libre, lance le serveur local et ouvre automatiquement le navigateur sur la bonne adresse.

### Methode manuelle

```powershell
cd C:\Users\frant\Downloads\gerber_kapton_uv_flask
.\.venv\Scripts\activate
python app.py
```

Ouvrir ensuite le navigateur a l'adresse:

```text
http://127.0.0.1:8080
```

Il est aussi possible de choisir un autre port:

```powershell
python app.py --port 5000
```

## Utilisation dans le navigateur

1. Charger un fichier Gerber de pate a braser, souvent nomme `solderpaste_top.gbr`, `solderpaste_bottom.gbr` ou similaire.
2. Verifier la previsualisation des ouvertures.
3. Regler l'offset:
   - offset negatif: reduit les ouvertures;
   - offset positif: agrandit les ouvertures;
   - `-0.1 mm` est un point de depart courant pour reduire legerement les ouvertures.
4. Appliquer le traitement pour mettre a jour la previsualisation.
5. Exporter le DXF.
6. Ouvrir le DXF dans LightBurn ou dans l'outil de preparation laser.

### Option ecStencil

Dans les parametres d'usinage, cocher `Compatible ecStencil`, puis fournir:

- le Gerber du contour mecanique du PCB (`.gbr`, `.gko`, `.gm1`, etc.);
- le fichier de percage PCB au format Gerber ou Excellon (`.drl`, `.xln`).

L'application verifie les recommandations du plan ecStencil: PCB de 50 a 350 mm de large et de 50 a 250 mm de haut, deux trous PCB de Ø3,00 a Ø3,10 mm inclus, alignes verticalement et situes a 2,5–10 mm du bord gauche. Leur position verticale est libre. Si elles sont respectees, le DXF recoit le contour du stencil (marges gauche 49 mm, droite 48,5 mm, haut et bas 20 mm) et deux trous Ø5 mm, aux memes ordonnees que les trous PCB et dont le centre se trouve a 30 mm a gauche du PCB. Sinon, une popup explique chaque contrainte non respectee et l'ancien DXF est supprime pour eviter un export obsolete.

Si plusieurs paires sont possibles, les diametres les plus proches de 3,00 mm sont prioritaires, puis la paire dont les trous sont les plus eloignes est retenue. L'application recherche aussi une paire horizontale a 2,5–10 mm du bord superieur. Si cette paire est mieux classee, le PCB et les ouvertures sont tournes de 90 degres dans le sens trigonometrique avant d'appliquer la geometrie ecStencil standard.

En mode ecStencil, le traitement produit aussi un Gerber RS-274X en millimetres, equivalent au DXF: contour du stencil trace, ouvertures de pate en regions remplies et trous Ø5 sous forme de flashes circulaires natifs. Ce fichier peut etre transmis avec le dossier de fabrication pour commander le stencil.

## ODB++

Le GUI accepte une archive ODB++ directe (`.zip`, `.tgz`, `.tar.gz`) ou un paquet CAM ZIP contenant une unique archive ODB++ imbriquee. Les couches declarees `TYPE=SOLDER_PASTE` dans `matrix/matrix` sont lues, l'offset est applique aux ouvertures top et bottom, puis leurs fichiers `features` sont remplaces dans une nouvelle archive ODB++. Toutes les autres entites sont conservees. En mode ecStencil, le profil et les perçages sont lus directement dans l'ODB++; le contour du stencil et les deux pads circulaires Ø5 sont ajoutes aux deux couches de pate si les contraintes sont respectees.

## Utilisation en ligne de commande

L'application peut etre lancee sans interface graphique a partir d'un fichier XML de job.

Creer un XML de traitement:

```powershell
python app.py --create-xml mon_job.xml --input-gerber solderpaste_top.gbr --output-dxf kapton_stencil_offset.dxf --offset -0.1
```

Executer le traitement:

```powershell
python app.py --xml mon_job.xml
```

Le fichier XML est mis a jour avec le rapport de validation, les avertissements et une previsualisation SVG.

## Format XML

Exemple minimal:

```xml
<GerberKaptonJob version="2">
  <InputOutput>
    <InputGerber>solderpaste_top.gbr</InputGerber>
    <OutputDxf>kapton_stencil_offset.dxf</OutputDxf>
    <SourceName>solderpaste_top.gbr</SourceName>
  </InputOutput>
  <Parameters>
    <OffsetMm>-0.1</OffsetMm>
    <StepMm>0.1</StepMm>
    <Units>mm</Units>
  </Parameters>
</GerberKaptonJob>
```

## Structure du projet

- `app.py`: point d'entree principal, interface Flask et commandes CLI.
- `gerber_core.py`: parsing Gerber, conversion en geometries, offset, validation et previsualisation SVG.
- `dxf_export.py`: export DXF ASCII en millimetres.
- `xml_job.py`: lecture/ecriture du fichier XML de job.
- `processor.py`: execution batch d'un job XML sans interface web.
- `templates/`: pages HTML Flask.
- `static/`: CSS et JavaScript de l'interface.
- `tests/`: fichiers Gerber d'exemple et tests automatises.
- `workspace/`: espace de travail local genere par l'application.

## Lancer les tests

Installer d'abord `pytest` si necessaire:

```powershell
.\.venv\Scripts\activate
python -m pip install pytest
```

Puis lancer:

```powershell
python -m pytest
```

## Limites connues

Le parseur est volontairement cible sur les Gerber de pate a braser. Il prend en charge les flashes `D03` avec apertures simples `C`, `R`, `O` et `P`, ainsi que certaines traces circulaires.

Les macros Gerber complexes `AM` et les polarites clear `LPC` sont signalees par des avertissements, mais ne sont pas completement interpretees comme des soustractions geometriques. Si un export CAO utilise des apertures tres specifiques, il faudra probablement ajouter un cas de conversion dans `gerber_core.py`.

## Notes pratiques

- Toujours verifier la previsualisation avant d'envoyer le DXF au laser.
- Faire un test sur une petite zone avant de traiter un pochoir complet.
- L'offset depend du laser, du Kapton, de la focale et du resultat souhaite.
- Les fichiers generes localement ne doivent pas remplacer le Gerber source: garder l'export original comme reference.
