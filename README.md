# Gerber Paste → Kapton UV DXF

Application web locale Python pour convertir un fichier Gerber de pâte à braser Fusion 360/Eagle en contours DXF utilisables dans LightBurn pour découpe/ablation UV de Kapton.

## Fonctions

- Upload local d'un fichier `.gbr`, `.gtp`, `.ger`.
- Prévisualisation SVG des ouvertures.
- Offset en mm par pas de `0,1 mm` :
  - offset négatif : réduit les ouvertures,
  - offset positif : agrandit les ouvertures.
- Contrôle des contours fermés et des géométries invalides.
- Export DXF ASCII en unités millimètres, calque `CUT`, polylignes fermées.

## Installation

```bash
cd gerber_kapton_uv
python -m venv .venv
# Windows
.venv\Scripts\activate
# Linux/macOS
# source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

Puis ouvrir :

```text
http://127.0.0.1:8080
```

## Utilisation

1. Charger le fichier `solderpaste_top.gbr` ou `solerpast_top.gbr`.
2. Vérifier visuellement les ouvertures.
3. Mettre un offset, par exemple `-0.1` pour réduire toutes les ouvertures de 0,1 mm sur le contour.
4. Contrôler que le rapport indique `OK : contours fermés et valides`.
5. Exporter le DXF puis l'ouvrir dans LightBurn.

## Limites connues

Le parseur est volontairement ciblé sur les fichiers de pâte à braser : flashes `D03` avec apertures `C`, `R`, `O`, `P`. Les macros Gerber complexes `AM` et les polarités `LPC` sont signalées mais pas complètement interprétées. Si ton fichier Fusion 360 utilise des macros d'aperture particulières, il faudra ajouter un cas de conversion.

## Test rapide

Un Gerber minimal est fourni dans `tests/sample_solderpaste_top.gbr`.
